#!/usr/bin/env python3
"""
eptran — scripts/health_check.py

HAFTALIK SAĞLIK KONTROLÜ: üç reponun (eptran, eptran-library, eptran-web) birbiriyle tutarlı
olup olmadığını denetler ve bir rapor yazar. Hiçbir şeyi DEĞİŞTİRMEZ; yalnızca bulur.

Denetlenenler:
  library   index.json ↔ klasörler (bölüm sayısı, boşluksuz 001..N, boş dosya, kapak),
            catalog.json güncel mi, İngilizce kalmış başlık, düz tırnak (tipografi),
            ciltler arası bağlam dosyaları (ozet.json / hafiza.json)
  release   her yayımlı cildin yayımlanmış Release'i ve epub'ı var mı, öksüz/bayat Release
  dallar    öksüz staging/oneri/yeniden dalları, ilerlemeyen kitap dalları
  eptran    output/ altında kalmış artık
  başlıklar kaynak epub'la bölüm sayısı ve eksik alt başlık (input/.originals varsa)
  site      eptran-web'deki kitaplar library ile aynı mı (eksik/fazla kitap, bölüm sayısı)

Rapor: Markdown (GITHUB_STEP_SUMMARY'ye ve --out dosyasına). "hata" ya da "uyarı" varsa
bildirim gönderilir (lib/notify.py). Çıkış kodu her zaman 0'dır (--strict hariç).

Ortam: GH_TOKEN (okuma yeter), LIBRARY_TOKEN (library'ye yetkili token: draft Release'leri görmek
için; isteğe bağlı), WEB_URL (site kökü; isteğe bağlı), NTFY_TOPIC (isteğe bağlı).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib.library_catalog import CATALOG_FILE, build_catalog  # noqa: E402
from lib.library_publish import DEFAULT_LIBRARY_REPO, _run  # noqa: E402

HATA, UYARI, BILGI = "hata", "uyarı", "bilgi"
LEVEL_ICON = {HATA: "🔴", UYARI: "🟡", BILGI: "⚪"}
NNN = re.compile(r"^(\d{3})\.txt$")
STALE_BOOK_DAYS = 3
STALE_DRAFT_DAYS = 7
KEEP_RELEASE_TAGS = {"koreader"}
DEFAULT_EPTRAN_REPO = "dpentx/eptran"
DEFAULT_WEB_URL = "https://eptran-web-virid.vercel.app"


class Report:
    def __init__(self):
        self.items = []

    def add(self, level: str, area: str, message: str):
        self.items.append((level, area, message))

    def count(self, level: str) -> int:
        return sum(1 for lv, _, _ in self.items if lv == level)

    def markdown(self, title: str = "eptran sağlık raporu") -> str:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        lines = [f"## {title}", "",
                 f"{now} · {self.count(HATA)} hata · {self.count(UYARI)} uyarı · {self.count(BILGI)} bilgi", ""]
        if not self.items:
            lines.append("Her şey yolunda. ✅")
        order = {HATA: 0, UYARI: 1, BILGI: 2}
        for level, area, message in sorted(self.items, key=lambda i: (order[i[0]], i[1])):
            lines.append(f"- {LEVEL_ICON[level]} **{area}**: {message}")
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# library
# ---------------------------------------------------------------------------
def _english_title(line: str) -> bool:
    try:
        from pr_check import _english_looking_title
    except Exception:
        return False
    return _english_looking_title(line)


def library_volumes(work: str) -> dict:
    """{slug: (seri_klasörü, index_girdisi)} — yalnızca index.json'larda yayımlı ciltler."""
    out = {}
    for name in sorted(os.listdir(work)):
        path = os.path.join(work, name, "index.json")
        if name.startswith(".") or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        for entry in data.get("ciltler") or []:
            if isinstance(entry, dict) and entry.get("slug"):
                out[entry["slug"]] = (name, entry)
    return out


def check_library(work: str, repo: str, report: Report) -> dict:
    vols = library_volumes(work)
    # index.json'lar okunabiliyor mu
    for name in sorted(os.listdir(work)):
        path = os.path.join(work, name, "index.json")
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    json.load(f)
            except (OSError, ValueError) as e:
                report.add(HATA, "library", f"`{name}/index.json` okunamıyor ({e}).")

    # catalog.json güncel mi
    cat_path = os.path.join(work, CATALOG_FILE)
    if not os.path.isfile(cat_path):
        report.add(HATA, "library", "`catalog.json` yok (KOReader eklentisi ve site serileri göremez).")
    else:
        try:
            with open(cat_path, encoding="utf-8") as f:
                current = json.load(f)
            if current != build_catalog(work, repo):
                report.add(UYARI, "library", "`catalog.json` index.json'larla uyuşmuyor (bayat); "
                                             "bir sonraki yayın/backfill onu yeniden yazar.")
        except (OSError, ValueError):
            report.add(HATA, "library", "`catalog.json` bozuk.")

    for slug, (series, entry) in sorted(vols.items()):
        book = os.path.join(work, series, slug)
        where = f"{series}/{slug}"
        if not os.path.isdir(book):
            report.add(HATA, "library", f"`{where}`: index.json'da var ama klasör yok.")
            continue
        nums = sorted(int(m.group(1)) for f in os.listdir(book) if (m := NNN.match(f)))
        if not nums:
            report.add(HATA, "library", f"`{where}`: hiç bölüm dosyası yok.")
            continue
        if nums != list(range(1, len(nums) + 1)):
            missing = sorted(set(range(1, nums[-1] + 1)) - set(nums))
            report.add(HATA, "library", f"`{where}`: bölüm numaralarında boşluk var "
                                        f"(eksik: {', '.join(f'{n:03d}' for n in missing[:10])}).")
        declared = entry.get("bolum_sayisi")
        if isinstance(declared, int) and declared != len(nums):
            report.add(HATA, "library", f"`{where}`: index.json {declared} bölüm diyor, klasörde {len(nums)} var.")
        straight, english = 0, []
        for n in nums:
            with open(os.path.join(book, f"{n:03d}.txt"), encoding="utf-8") as f:
                text = f.read()
            first = text.split("\n", 1)[0].strip()
            if not text.strip():
                report.add(HATA, "library", f"`{where}/{n:03d}.txt` boş.")
                continue
            if not first:
                report.add(HATA, "library", f"`{where}/{n:03d}.txt`: ilk satır (başlık) boş.")
            elif _english_title(first):
                english.append(f"{n:03d}")
            straight += text.count('"')
        if english:
            report.add(UYARI, "library", f"`{where}`: İngilizce kalmış başlık(lar): {', '.join(english[:8])}.")
        if straight:
            report.add(BILGI, "library", f"`{where}`: {straight} düz tırnak (\") var; Türkçe tipografiye "
                                         "çevrilmemiş (site ve epub bunları okurken zaten düzeltir).")
        if not any(os.path.isfile(os.path.join(book, c)) for c in ("cover.jpg", "cover.png")):
            report.add(UYARI, "library", f"`{where}`: kapak yok.")
        absent = [f for f in ("ozet.json", "hafiza.json") if not os.path.isfile(os.path.join(book, f))]
        if absent:
            report.add(BILGI, "library", f"`{where}`: {' ve '.join(absent)} yok (sonraki cildin bağlamı "
                                         "için volume-context.yml ile üretilebilir).")

    # index'te olmayan cilt klasörleri
    listed = {(series, slug) for slug, (series, _) in vols.items()}
    for name in sorted(os.listdir(work)):
        sdir = os.path.join(work, name)
        if name.startswith(".") or not os.path.isfile(os.path.join(sdir, "index.json")):
            continue
        for sub in sorted(os.listdir(sdir)):
            p = os.path.join(sdir, sub)
            if os.path.isdir(p) and (name, sub) not in listed and any(NNN.match(f) for f in os.listdir(p)):
                report.add(UYARI, "library", f"`{name}/{sub}`: bölümleri var ama index.json'da listelenmiyor.")
    return vols


# ---------------------------------------------------------------------------
# GitHub (Release'ler, dallar) — gh üzerinden; testlerde sahte nesne verilir
# ---------------------------------------------------------------------------
class Gh:
    """Gerekli GitHub okumaları. Sayfalı uçlarda her sayfa jq ile tek satırlık JSON'a çevrilir
    (gh --paginate dizileri art arda bastığı için doğrudan json.loads edilemez).

    Draft Release'ler yalnızca yazma yetkisi olan token'a görünür; library için LIBRARY_TOKEN
    (uygulama token'ı) verilirse o kullanılır, diğer her şey GH_TOKEN ile okunur."""

    def __init__(self, tokens: dict | None = None):
        self.tokens = {k: v for k, v in (tokens or {}).items() if v}

    def _gh(self, args: list, repo: str) -> str:
        env = dict(os.environ)
        if repo in self.tokens:
            env["GH_TOKEN"] = self.tokens[repo]
        proc = subprocess.run(["gh", *args], capture_output=True, text=True, env=env)
        if proc.returncode != 0:
            raise RuntimeError(f"gh {' '.join(args[:2])}: {(proc.stderr or '').strip()[:200]}")
        return proc.stdout.strip()

    def _list(self, path: str, item_jq: str) -> list:
        repo = "/".join(path.split("/")[1:3])
        out = self._gh(["api", "--paginate", path, "--jq", f"[.[] | {item_jq}] | tojson"], repo)
        rows = []
        for line in out.splitlines():
            if line.strip():
                rows.extend(json.loads(line))
        return rows

    def releases(self, repo: str) -> list:
        return self._list(f"repos/{repo}/releases?per_page=100",
                          "{tag: .tag_name, draft: .draft, created: .created_at, assets: [.assets[].name]}")

    def branches(self, repo: str) -> list:
        """[(ad, sha)]"""
        return [(b["name"], b["sha"]) for b in
                self._list(f"repos/{repo}/branches?per_page=100", "{name: .name, sha: .commit.sha}")]

    def ahead_by(self, repo: str, base: str, head: str) -> int:
        """head, base'in kaç commit önünde (kuyruk dalına gerçekten dosya yüklenmiş mi)."""
        return int(self._gh(["api", f"repos/{repo}/compare/{base}...{head}", "--jq", ".ahead_by"], repo) or 0)

    def commit_date(self, repo: str, sha: str) -> str:
        return self._gh(["api", f"repos/{repo}/commits/{sha}", "--jq", ".commit.committer.date"], repo)

    def open_pr_heads(self, repo: str) -> set:
        out = self._gh(["pr", "list", "--repo", repo, "--state", "open", "--limit", "200",
                        "--json", "headRefName"], repo)
        return {p.get("headRefName") for p in json.loads(out or "[]")}


def _age_days(iso: str, now: datetime) -> float:
    try:
        then = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    return (now - then).total_seconds() / 86400


def check_releases(gh, repo: str, vols: dict, report: Report, now: datetime) -> None:
    rels = gh.releases(repo)
    by_tag = {}
    for r in rels:
        by_tag.setdefault(r["tag"], []).append(r)
    for slug in sorted(vols):
        rs = by_tag.get(slug) or []
        published = [r for r in rs if not r["draft"]]
        if not published:
            what = "yalnızca draft" if rs else "hiç"
            report.add(HATA, "release", f"`{slug}`: yayımlanmış Release yok ({what} Release var); "
                                        "okuyucular epub indiremez.")
        elif f"{slug}_tr.epub" not in published[0]["assets"]:
            report.add(HATA, "release", f"`{slug}`: Release'te `{slug}_tr.epub` yok.")
    for tag, rs in sorted(by_tag.items()):
        if tag in vols or tag in KEEP_RELEASE_TAGS:
            continue
        for r in rs:
            age = _age_days(r["created"], now)
            if r["draft"]:
                if age > STALE_DRAFT_DAYS:
                    report.add(UYARI, "release", f"`{tag}`: {int(age)} gündür bekleyen draft Release "
                                                 "(kitap PR'ı birleşmedi ya da unutuldu).")
            else:
                report.add(UYARI, "release", f"`{tag}`: library'de karşılığı olmayan yayımlanmış Release "
                                             "(test ya da kaldırılmış bir cilt olabilir; silinebilir).")


def check_branches(gh, lib_repo: str, eptran_repo: str, vols: dict, report: Report, now: datetime) -> None:
    lib_branches = [name for name, _ in gh.branches(lib_repo)]
    ep_branches = dict(gh.branches(eptran_repo))
    books_in_progress = {b.split("/", 1)[1] for b in ep_branches if b.startswith("book/")}
    open_heads = gh.open_pr_heads(lib_repo)
    for b in sorted(lib_branches):
        if b.startswith("staging/"):
            slug = b.split("/", 1)[1]
            if slug in vols and slug not in books_in_progress:
                report.add(UYARI, "dallar", f"library `{b}`: cilt zaten yayımlı ama staging dalı kalmış "
                                            "(promote sonrası silinmemiş).")
            elif slug not in vols and slug not in books_in_progress:
                report.add(UYARI, "dallar", f"library `{b}`: eptran'da `book/{slug}` dalı yok; öksüz staging dalı.")
        elif b.startswith(("oneri/", "yeniden/")) and b not in open_heads:
            report.add(UYARI, "dallar", f"library `{b}`: açık PR'ı olmayan dal (apply-suggestions temizler; "
                                        "kalıyorsa elle silinebilir).")
    for b in sorted(ep_branches):
        if b.startswith("book/"):
            age = _age_days(gh.commit_date(eptran_repo, ep_branches[b]), now)
            if age > STALE_BOOK_DAYS:
                report.add(UYARI, "dallar", f"eptran `{b}`: {int(age)} gündür ilerlemiyor "
                                            "(kota bekliyor olabilir; Actions loguna bak).")
        elif b.startswith("queue/"):
            slug = b.split("/", 1)[1]
            try:
                ahead = gh.ahead_by(eptran_repo, "main", b)
            except Exception:
                ahead = None  # karşılaştırılamadı: eski davranış (bilgi) korunur
            if ahead == 0:
                # start_next_queue.py yalnızca main'in ÖNÜNDEKİ kuyruk dallarını başlatır; bu dal hiç başlamaz.
                report.add(UYARI, "dallar", f"eptran `{b}`: main'de olmayan commit'i yok (yükleme yarım kalmış "
                                            "ya da yetim dal); kuyruk bu dalı atlıyor, silinebilir.")
            elif slug in vols:
                report.add(UYARI, "dallar", f"eptran `{b}`: bu cilt library'de zaten yayımlı; sırası gelince "
                                            "baştan çevrilir (bilerek değilse dal silinmeli).")
            else:
                report.add(BILGI, "dallar", f"eptran `{b}`: sırada bekleyen kitap.")


# ---------------------------------------------------------------------------
# eptran output/ ve site
# ---------------------------------------------------------------------------
def check_output(root: str, report: Report) -> None:
    out = os.path.join(root, "output")
    if not os.path.isdir(out):
        return
    leftovers = sorted(n for n in os.listdir(out) if n != ".gitkeep")
    if leftovers:
        report.add(UYARI, "eptran", f"main'de `output/` altında artık var: {', '.join(leftovers[:10])}"
                                    + (" …" if len(leftovers) > 10 else "") +
                                    " (bitmiş kitaplar library'de; bunlar silinebilir).")


def fetch_site(url: str, timeout: int = 20):
    req = urllib.request.Request(url.rstrip("/") + "/api/novels", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8")).get("novels") or []


def check_site(novels, vols: dict, report: Report) -> None:
    site = {n.get("sourceKey"): n for n in novels if n.get("sourceKey")}
    for slug, (series, entry) in sorted(vols.items()):
        n = site.get(slug)
        if not n:
            report.add(HATA, "site", f"`{slug}` library'de yayımlı ama sitede yok (web-reingest.yml ile okut).")
            continue
        declared = entry.get("bolum_sayisi")
        if isinstance(declared, int) and n.get("chapters") != declared:
            report.add(HATA, "site", f"`{slug}`: sitede {n.get('chapters')} bölüm, library'de {declared} "
                                     "(web-reingest.yml ile yeniden okut).")
        if n.get("status") != "completed":
            report.add(UYARI, "site", f"`{slug}`: sitede \"devam ediyor\" görünüyor ama cilt yayımlı.")
    for key in sorted(set(site) - set(vols)):
        report.add(UYARI, "site", f"`{key}` sitede var ama library'de yok (kaldırılmışsa web-purge.yml ile sil).")


def _extract_titles(path: str) -> list:
    from translate import extract_epub
    chapters, _, _ = extract_epub(path)
    return [c["title"] for c in chapters]


def check_titles(work: str, vols: dict, report: Report, originals_dir: str, extract=_extract_titles) -> None:
    """Kaynak epub'la karşılaştırma (eptran main'de input/.originals/<slug>.epub varsa):
    bölüm sayısı tutuyor mu (kısmi yeniden çeviri bu eşlemeye dayanır) ve kaynakta alt başlığı
    olduğu halde çeviride yalnızca "Bölüm N" kalan bölüm var mı."""
    from lib import chapter_titles as ct
    for slug, (series, _) in sorted(vols.items()):
        book = os.path.join(work, series, slug)
        if not os.path.isdir(book):
            continue
        from lib import source_store   # yerelde yoksa private eptran-source'tan
        original = source_store.find(slug, originals_dir, exts=(".epub",))
        if not original:
            continue
        try:
            titles = extract(original)
        except Exception as e:
            report.add(BILGI, "başlıklar", f"`{slug}`: kaynak okunamadı ({type(e).__name__}).")
            continue
        files = sorted(f for f in os.listdir(book) if NNN.match(f))
        if len(titles) != len(files):
            report.add(UYARI, "başlıklar", f"`{series}/{slug}`: kaynakta {len(titles)}, library'de {len(files)} "
                                           "bölüm; kısmi yeniden çeviri bu ciltte çalışmaz.")
            continue
        missing = []
        for i, src in enumerate(titles):
            with open(os.path.join(book, files[i]), encoding="utf-8") as f:
                first = f.readline().strip()
            tp, sp = ct.parse(first), ct.parse(src or "")
            if tp and sp and not tp[2] and sp[2]:
                missing.append(files[i][:3])
        if missing:
            report.add(UYARI, "başlıklar", f"`{series}/{slug}`: kaynakta alt başlığı olan ama çeviride yalnızca "
                                           f"\"Bölüm N\" kalan bölüm(ler): {', '.join(missing)}.")


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Ciltler arası sözlük kayması
# ---------------------------------------------------------------------------
def _norm_term(value: str) -> str:
    """Yalnızca biçim farkı olan karşılıklar aynı sayılır: büyük/küçük harf, kesme işaretinin biçimi
    ve açıklama notu ("Jofu (Ördek)" = "Jofu")."""
    value = re.sub(r"\s*\([^)]*\)", "", value or "").replace("'", "’")
    return re.sub(r"\s+", " ", value.replace("İ", "i").replace("I", "ı").lower()).strip()


def _norm_key(key: str) -> str:
    return (key or "").replace("'", "’").lower().strip()


def glossary_drift(work: str, folder: str, slugs: list, series_dir: str) -> dict:
    """{terim: {normal_karşılık: (karşılık, [ciltler])}} — ciltlerin hafiza.json'larında farklı
    çevrilmiş ve series/<seri>.json'da sabitlenmemiş terimler. Sonraki cilt önceki cildin
    karşılıklarını devraldığı için (lib/previous_volume.py) sabitlenmeyen bir kayma seride sürer."""
    pinned = set()
    path = os.path.join(series_dir, f"{folder}.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        pinned = {_norm_key(k) for sec in ("characters", "terms") for k in (data.get(sec) or {})}
    seen = {}
    for slug in sorted(slugs):
        try:
            with open(os.path.join(work, folder, slug, "hafiza.json"), encoding="utf-8") as f:
                memory = json.load(f)
        except (OSError, ValueError):
            continue
        for sec in ("characters", "terms"):
            for key, value in (memory.get(sec) or {}).items():
                if not isinstance(value, str) or _norm_key(key) in pinned:
                    continue
                entry = seen.setdefault(_norm_key(key), {}).setdefault(_norm_term(value), (value, []))
                entry[1].append(slug)
    return {k: m for k, m in seen.items() if len(m) > 1}


def check_glossary_drift(work: str, vols: dict, series_dir: str, report: Report, examples: int = 6) -> None:
    by_series = {}
    for slug, (folder, _entry) in vols.items():
        by_series.setdefault(folder, []).append(slug)
    for folder, slugs in sorted(by_series.items()):
        if len(slugs) < 2:
            continue
        drift = glossary_drift(work, folder, slugs, series_dir)
        if not drift:
            continue
        shown = "; ".join(
            f"`{key}`: " + " / ".join(f"{value} ({', '.join(where)})" for value, where in variants.values())
            for key, variants in sorted(drift.items())[:examples])
        more = f" … ve {len(drift) - examples} terim daha" if len(drift) > examples else ""
        report.add(UYARI, "sözlük", f"`{folder}`: {len(drift)} terim ciltler arasında farklı çevrilmiş ve "
                                    f"seri dosyasında sabit değil — {shown}{more}. Yayımlanan metinde "
                                    f"kullanılanı `series/{folder}.json`'a ekle.")


def run(work: str, report: Report, lib_repo: str, eptran_repo: str, eptran_root: str,
        gh=None, site_novels=None, now: datetime = None) -> Report:
    now = now or datetime.now(timezone.utc)
    vols = check_library(work, lib_repo, report)
    if gh is not None:
        for name, fn in (("release", lambda: check_releases(gh, lib_repo, vols, report, now)),
                         ("dallar", lambda: check_branches(gh, lib_repo, eptran_repo, vols, report, now))):
            try:
                fn()
            except Exception as e:
                report.add(UYARI, name, f"denetlenemedi ({str(e)[:200]}).")
    if eptran_root:
        check_output(eptran_root, report)
        try:
            check_titles(work, vols, report, os.path.join(eptran_root, "input", ".originals"))
        except Exception as e:
            report.add(UYARI, "başlıklar", f"denetlenemedi ({str(e)[:200]}).")
        try:
            check_glossary_drift(work, vols, os.path.join(eptran_root, "series"), report)
        except Exception as e:
            report.add(UYARI, "sözlük", f"denetlenemedi ({str(e)[:200]}).")
    if site_novels is not None:
        check_site(site_novels, vols, report)
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--library-repo", default=os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO)
    ap.add_argument("--eptran-repo", default=os.environ.get("GITHUB_REPOSITORY") or DEFAULT_EPTRAN_REPO)
    ap.add_argument("--library-dir", default=None, help="klonlamak yerine bu library kopyasını kullan")
    ap.add_argument("--web-url", default=os.environ.get("WEB_URL") or DEFAULT_WEB_URL)
    ap.add_argument("--no-github", action="store_true", help="Release/dal denetimini atla")
    ap.add_argument("--no-site", action="store_true")
    ap.add_argument("--out", default=None, help="raporu bu dosyaya da yaz")
    ap.add_argument("--strict", action="store_true", help="hata varsa 1 ile çık")
    args = ap.parse_args(argv)

    report = Report()
    tmp = tempfile.mkdtemp(prefix="eptran-health-")
    try:
        work = args.library_dir
        if not work:
            work = os.path.join(tmp, "lib")
            url = os.environ.get("LIBRARY_CLONE_URL") or f"https://github.com/{args.library_repo}.git"
            _run(["git", "clone", "--quiet", "--depth", "1", url, work])
        site = None
        if not args.no_site:
            try:
                site = fetch_site(args.web_url)
            except Exception as e:
                report.add(UYARI, "site", f"`{args.web_url}/api/novels` okunamadı ({type(e).__name__}); "
                                          "site karşılaştırması yapılmadı.")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        run(work, report, args.library_repo, args.eptran_repo, root,
            gh=None if args.no_github else Gh({args.library_repo: os.environ.get("LIBRARY_TOKEN")}),
            site_novels=site)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    md = report.markdown()
    print(md)
    for path in filter(None, (args.out, os.environ.get("GITHUB_STEP_SUMMARY"))):
        with open(path, "a", encoding="utf-8") as f:
            f.write(md)
    problems = report.count(HATA) + report.count(UYARI)
    if problems:
        from lib import notify
        server, repo_, run_id = (os.environ.get(k) for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY",
                                                              "GITHUB_RUN_ID"))
        url = f"{server}/{repo_}/actions/runs/{run_id}" if server and repo_ and run_id else None
        first = next(m for lv, a, m in report.items if lv in (HATA, UYARI))
        notify.send("Haftalık sağlık raporu",
                    f"{report.count(HATA)} hata, {report.count(UYARI)} uyarı. İlki: {first}",
                    url=url, tags=["stethoscope"], priority=4 if report.count(HATA) else 3)
    return 1 if args.strict and report.count(HATA) else 0


if __name__ == "__main__":
    sys.exit(main())
