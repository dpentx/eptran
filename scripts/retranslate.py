#!/usr/bin/env python3
"""
eptran — scripts/retranslate.py

KISMİ YENİDEN ÇEVİRİ: yayımlanmış bir cildin YALNIZCA seçilen bölümlerini kaynaktan yeniden
çevirir ve library'ye bir PR olarak önerir. Bütün cildi baştan çevirmekten çok daha ucuzdur
(Groq kotası yalnızca seçilen bölümlere harcanır).

Akış:
  1. Kaynak: eptran main'deki input/.originals/<slug>.epub (translate.extract_epub; bölüm i ->
     library NNN = i+1). Kaynaktaki bölüm sayısı library'dekiyle aynı değilse DURUR: eşleme
     güvenilmez.
  2. Bağlam: cildin kendi çeviri hafızası (library <seri>/<slug>/hafiza.json) + seri dosyası
     (series/<seri>.json: karakter/terim/not/hitap) — kitabın ilk çevirisindeki kurallarla aynı.
  3. Her bölüm, ana hattaki parçalarla aynı şekilde çevrilir: translate_chapter + refine_translation,
     başlık şablonu (chapter_titles), İngilizce kalıntı düzeltmesi (review_fix). Başarısız parça
     paragraf sınırından ikiye bölünüp yeniden denenir.
  4. Library'de `yeniden/<slug>-<damga>` dalına yayın biçiminde yazılır, PR açılır. PR birleşmeden
     hiçbir şey değişmez; birleşince apply-suggestions.yml (6 saatte bir) siteyi yeniden okutur,
     Release'teki epub'ta o bölümleri yerinde günceller ve dalı siler.

Bölüm seçimi:
  --chapters "3,5,12-14"     library numaraları (001.txt = 1)
  --chapters "oneriler:3"    en çok okuyucu önerisi alan 3 bölüm (WEB_INGEST_URL/SECRET gerekir)

Repo kökünden çalıştırılır. Ortam: GROQ_API_KEY_1..4, GH_TOKEN (library'ye yazma), LIBRARY_REPO,
WEB_INGEST_URL / WEB_INGEST_SECRET (yalnızca "oneriler:N" için).
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import chapter_titles, groq_client as gc, memory as mem, ner, series as series_lib  # noqa: E402
from lib.chapter_format import to_published  # noqa: E402
from lib.library_publish import DEFAULT_LIBRARY_REPO, _clone_url, _gh, _run, _slug  # noqa: E402

BRANCH_PREFIX = "yeniden/"
MAX_CHAPTERS = 6
TIME_BUDGET_SECONDS = 50 * 60
MAX_LOCK_WAIT = 120


def parse_spec(spec: str, total: int) -> list:
    """"3,5,12-14" -> [3, 5, 12, 13, 14] (1 tabanlı, sıralı, tekil, 1..total içinde)."""
    out = set()
    for part in (spec or "").replace(" ", "").split(","):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ValueError(f"geçersiz bölüm: {part!r}")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if a > b:
            a, b = b, a
        out.update(range(a, b + 1))
    bad = [n for n in out if not 1 <= n <= total]
    if bad:
        raise ValueError(f"cilt {total} bölüm; geçersiz numara: {sorted(bad)}")
    return sorted(out)


def most_suggested(slug: str, n: int, web) -> list:
    """Okuyucu önerisi en çok olan n bölüm (1 tabanlı). Reddedilenler sayılmaz."""
    counts = Counter()
    for status in ("pending", "pr_open", "merged"):
        for s in web.list(status) or []:
            if s.get("sourceKey") == slug and isinstance(s.get("chapterIndex"), int):
                counts[s["chapterIndex"] + 1] += 1
    return sorted(no for no, _ in counts.most_common(n))


def _split_half(text: str):
    paras = [p for p in text.split("\n\n") if p.strip()]
    if len(paras) < 2:
        return None
    mid = len(paras) // 2
    return "\n\n".join(paras[:mid]), "\n\n".join(paras[mid:])


class Translator:
    """Ana hattın (queue_worker) parça çevirisi + gözden geçirme adımlarının tek-iş sürümü."""

    def __init__(self, clients, key_index, deadline: float):
        self.clients, self.key_index, self.deadline = clients, key_index, deadline
        from translate import refine_mode, refine_translation, review_model, translate_chapter
        self._translate, self._refine = translate_chapter, refine_translation
        self._refine_mode, self._review_model = refine_mode(), review_model()
        self._refine_on = self._refine_mode != "off"
        self._review_clients = None

    def _call(self, fn, *args, **kw):
        while True:
            try:
                return fn(*args, **kw)
            except gc.AllKeysLockedError as e:
                if time.time() + min(e.wait_seconds, MAX_LOCK_WAIT) > self.deadline:
                    raise TimeoutError("zaman bütçesi doldu (Groq anahtarları kilitli)")
                print(f"    Anahtarlar kilitli, {min(e.wait_seconds, MAX_LOCK_WAIT)} sn bekleniyor...")
                time.sleep(min(e.wait_seconds, MAX_LOCK_WAIT))

    def chunk(self, title, text, memory_ctx, protected, idx, total, prev_tail, depth=0, review_ctx=None):
        if time.time() > self.deadline:
            raise TimeoutError("zaman bütçesi doldu")
        out = self._call(self._translate, {"title": title, "text": text}, self.clients, self.key_index,
                         memory_ctx, protected, idx, total, prev_tail=prev_tail)
        if out is None:
            halves = _split_half(text) if depth < 2 else None
            if not halves:
                raise RuntimeError("parça çevrilemedi (model boş/kesik yanıt verdi)")
            print(f"    Parça çevrilemedi, ikiye bölünüp yeniden deneniyor (derinlik {depth + 1}).")
            a = self.chunk(title, halves[0], memory_ctx, protected, idx, total, prev_tail, depth + 1, review_ctx)
            b = self.chunk(title, halves[1], memory_ctx, protected, idx, total, a[-600:], depth + 1, review_ctx)
            return a + "\n\n" + b
        if not self._refine_on:
            return out
        try:
            clients, key_index = self.clients, self.key_index
            if self._review_model != gc.MODEL:  # ayrı model: ayrı pay ve kilit durumu
                if self._review_clients is None:
                    self._review_clients = (gc.get_clients(quiet=True), [0])
                clients, key_index = self._review_clients
            out = self._refine(text, out, clients, key_index, title,
                               memory_ctx=review_ctx if review_ctx is not None else memory_ctx,
                               protected_str=protected, model=self._review_model,
                               dry_run=self._refine_mode == "dry")
        except Exception as e:  # gözden geçirme opsiyonel: çeviri kaybolmasın
            print(f"    Uyarı: gözden geçirme atlandı ({e}).")
        return out

    def chapter(self, title: str, source: str, memory: dict, known: dict = None) -> str:
        """Çalışma biçiminde bölüm metni: '# <kaynak başlık>\\n\\n<çeviri>'.

        known: çok parçalı bölümlerin yayımlanmış Türkçe başlıkları (chapter_titles.known_subtitles);
        verilirse yeniden çevrilen parçanın başlığı öteki parçalarla aynı kalır."""
        from translate import _chunk
        memory, entities = self._call(mem.learn_new_names, memory, source, self.clients, self.key_index,
                                      source_title=title)
        parts, prev_tail = [], ""
        chunks = _chunk(source)
        for i, piece in enumerate(chunks):
            print(f"    parça {i + 1}/{len(chunks)}")
            # Bağlam parça başına süzülür (bkz. queue_worker.py): yalnızca bu parçada geçenler.
            protected = ner.build_protected_str(memory, entities, source_text=piece)
            memory_ctx = mem.build_context(memory, source_text=piece)
            review_ctx = mem.build_context(memory, source_text=piece, include_story=False,
                                           include_notes=False)
            out = self.chunk(title, piece, memory_ctx, protected, i, len(chunks), prev_tail,
                             review_ctx=review_ctx)
            parts.append(out)
            prev_tail = out.strip()[-600:]
        full = "\n\n".join(parts)
        try:
            from queue_worker import _translate_subtitle
            full, warn = chapter_titles.enforce_title_line(
                title, full, translate_fn=lambda sub: _translate_subtitle(self.clients, self.key_index, sub),
                known=known)
            if warn:
                print(f"    Başlık: {warn}")
        except Exception as e:
            print(f"    Uyarı: başlık şablonu uygulanamadı ({e}).")
        return f"# {title}\n\n{full}\n"

    def review(self, working: str, memory: dict) -> str:
        """İngilizce kalıntı / terim tutarlılığı düzeltmesi (review.py ile aynı fix_text)."""
        from lib import boilerplate, dictionary, review_fix
        # Ana hatta öğrenilen kelimeler kitap dalına commit'lenir; burada main'e yazılmasın diye
        # yalnızca diske yazılır (iş bitince atılır).
        review_fix._flush_and_commit = lambda idx: dictionary.flush()
        header, _, rest = working.partition("\n\n")
        body = boilerplate.clean(rest.strip())
        if len(body) < 100:
            raise ValueError("temizlikten sonra içerik kalmadı (ön/arka madde bölümü olabilir)")
        fixed, done = review_fix.fix_text(body, self.clients, self.key_index, memory,
                                          deadline=self.deadline)
        return f"{header}\n\n{fixed if done and fixed else body}\n"


def _first_line(path: str) -> str:
    """Yayımlanmış bölüm dosyasının ilk dolu satırı (Türkçe başlık); okunamazsa ""."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    return line.strip()
    except OSError:
        pass
    return ""


def _load_memory(book_dir: str, series_slug: str, status: dict | None = None) -> dict:
    """Cildin kendi çeviri hafızası (library hafiza.json) + seri dosyası (her zaman kazanır).

    hafiza.json yoksa (volume-context.yml henüz çalışmamış) yalnızca seri dosyası kullanılır.
    Önceki cildin özeti (status aynasındaki onceki_cilt) varsa yalnızca bağlam olarak eklenir."""
    memory = {"characters": {}, "terms": {}, "style_notes": "", "summaries": []}
    path = os.path.join(book_dir, "hafiza.json")
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            memory["characters"].update(saved.get("characters") or {})
            memory["terms"].update(saved.get("terms") or {})
            memory["style_notes"] = saved.get("style_notes") or ""
        except (OSError, ValueError):
            pass
    else:
        print("Uyarı: cildin hafiza.json'u yok; yalnızca seri dosyası kullanılacak "
              "(önce volume-context.yml'yi çalıştırmak tutarlılığı artırır).")
    previous = (status or {}).get("onceki_cilt") or {}
    if previous.get("ozet"):
        memory["onceki_cilt"] = {"slug": previous.get("slug", ""), "ozet": previous["ozet"]}
    series_data = series_lib.load(series_slug) if series_slug else {}
    return series_lib.apply_overlay(memory, series_data)


def pr_body(slug: str, done: list, skipped: list, reason: str, old_new: dict) -> str:
    lines = [f"**{slug}**: {len(done)} bölüm kaynaktan yeniden çevrildi (kısmi yeniden çeviri).", ""]
    if reason:
        lines += [f"Sebep: {reason}", ""]
    for no in done:
        old, new = old_new[no]
        ratio = new / old if old else 1.0
        flag = " ⚠️ uzunluk çok değişti, dikkatle incele" if not 0.6 <= ratio <= 1.6 else ""
        lines.append(f"- {no:03d}: {old} → {new} karakter{flag}")
    if skipped:
        lines += ["", f"Zaman bütçesi yetmediği için yapılamayan: {', '.join(f'{n:03d}' for n in skipped)} "
                      "(workflow'u bunlarla yeniden çalıştır)."]
    lines += ["", "Birleştirmeden önce farkı incele. Birleşince site bu bölümleri yeniden okur ve "
                  "Release'teki epub yerinde güncellenir (apply-suggestions.yml, 6 saatte bir)."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--chapters", required=True)
    ap.add_argument("--reason", default="")
    ap.add_argument("--repo", default=os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO)
    ap.add_argument("--dry-run", action="store_true", help="PR açma; sonuçları --out-dir'e yaz")
    ap.add_argument("--out-dir", default=None)
    args = ap.parse_args(argv)
    slug = _slug(args.slug)
    deadline = time.time() + TIME_BUDGET_SECONDS

    from lib import source_store   # yerelde yoksa private eptran-source'tan
    original = source_store.find(slug, exts=(".epub",))
    if not original:
        print(f"HATA: input/.originals/{slug}.epub yok (yalnızca epub kaynaklı, merge edilmiş kitaplar).")
        return 1

    tmp = tempfile.mkdtemp(prefix="eptran-retranslate-")
    try:
        work = os.path.join(tmp, "lib")
        _run(["git", "clone", "--quiet", _clone_url(args.repo), work])
        from lib.suggestions import find_series
        series = find_series(work, slug)
        if not series:
            print(f"HATA: {slug} library'de yok.")
            return 1
        book_dir = os.path.join(work, series, slug)
        lib_files = sorted(f for f in os.listdir(book_dir) if re.fullmatch(r"\d{3}\.txt", f))

        from translate import extract_epub
        source_chapters, _, _ = extract_epub(original)
        if len(source_chapters) != len(lib_files):
            print(f"HATA: kaynakta {len(source_chapters)}, library'de {len(lib_files)} bölüm var; "
                  "eşleme güvenilmez, durduruldu.")
            return 1
        # "(Part N)" bölümlerinin yayımlanmış Türkçe başlıkları: yeniden çevrilen parça aynı adı alır.
        known = chapter_titles.known_subtitles(
            (ch["title"], _first_line(os.path.join(book_dir, name)))
            for ch, name in zip(source_chapters, lib_files))

        if args.chapters.startswith("oneriler:"):
            from lib.suggestions import WebClient
            web = WebClient(os.environ["WEB_INGEST_URL"], os.environ["WEB_INGEST_SECRET"])
            chosen = most_suggested(slug, int(args.chapters.split(":", 1)[1]), web)
            if not chosen:
                print("Bu cilt için okuyucu önerisi yok; yapılacak bir şey yok.")
                return 0
        else:
            chosen = parse_spec(args.chapters, len(lib_files))
        if len(chosen) > MAX_CHAPTERS:
            print(f"HATA: bir çalıştırmada en fazla {MAX_CHAPTERS} bölüm ({len(chosen)} verildi).")
            return 1
        print(f"{slug} ({series}): yeniden çevrilecek bölümler {chosen}")

        status = {}
        status_path = os.path.join(book_dir, "status.json")
        if os.path.isfile(status_path):
            try:
                with open(status_path, encoding="utf-8") as f:
                    status = json.load(f)
            except (OSError, ValueError):
                status = {}
        memory = _load_memory(book_dir, status.get("series") or series, status)
        print(f"Hafıza: {len(memory['characters'])} karakter, {len(memory['terms'])} terim, "
              f"{len(memory.get('hitap') or [])} hitap satırı")

        clients = gc.get_clients()
        if not clients:
            print("HATA: Groq anahtarı yok.")
            return 1
        tr = Translator(clients, [0], deadline)
        results, old_new, skipped = {}, {}, []
        for no in chosen:
            ch = source_chapters[no - 1]
            print(f"[{no:03d}] {ch['title']}")
            try:
                working = tr.chapter(ch["title"], ch["text"], memory, known=known)
                working = tr.review(working, memory)
            except TimeoutError as e:
                print(f"  {e}; kalan bölümler sonraki çalıştırmaya.")
                skipped = [n for n in chosen if n >= no]
                break
            except Exception as e:
                print(f"  HATA ({no:03d}): {e}")
                skipped.append(no)
                continue
            published = to_published(f"{no:03d}.txt", working)
            with open(os.path.join(book_dir, f"{no:03d}.txt"), encoding="utf-8") as f:
                old = f.read()
            results[no] = published
            old_new[no] = (len(old), len(published))
        if not results:
            print("Hiçbir bölüm çevrilemedi.")
            return 1

        if args.out_dir:
            os.makedirs(args.out_dir, exist_ok=True)
            for no, text in results.items():
                with open(os.path.join(args.out_dir, f"{no:03d}.txt"), "w", encoding="utf-8") as f:
                    f.write(text)
        done = sorted(results)
        title = f"{slug}: {len(done)} bölüm yeniden çevrildi ({', '.join(f'{n:03d}' for n in done)})"
        body = pr_body(slug, done, skipped, args.reason, old_new)
        if args.dry_run:
            print(f"[dry-run] PR açılacaktı: {title}\n{body}")
            return 0

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        branch = f"{BRANCH_PREFIX}{slug}-{stamp}"
        _run(["git", "checkout", "--quiet", "-B", branch], cwd=work)
        for no, text in results.items():
            with open(os.path.join(book_dir, f"{no:03d}.txt"), "w", encoding="utf-8") as f:
                f.write(text)
        from lib.suggestions import _identity
        name, mail = _identity()
        _run(["git", "add", "-A"], cwd=work)
        _run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "--quiet",
              "-m", title], cwd=work)
        _run(["git", "push", "--quiet", "origin", f"{branch}:{branch}"], cwd=work)
        url = _gh(["pr", "create", "--repo", args.repo, "--base", "main", "--head", branch,
                   "--title", title, "--body", body]).strip().splitlines()[-1]
        print(f"PR açıldı: {url}")
        try:
            from lib import notify
            notify.send(f"{slug}: yeniden çeviri PR'ı", f"{len(done)} bölüm hazır, incelemeni bekliyor.",
                        url=url, tags="pencil2")
        except Exception:
            pass
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
