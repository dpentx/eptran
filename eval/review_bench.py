#!/usr/bin/env python3
"""
eval/review_bench.py — gözden geçirme adımını (translate.refine_translation) düşünme düzeylerine göre ölçer.

Soru (Ocak 2027): gözden geçirmede düşünmeyi açmak (reasoning_effort low/medium) daha çok gerçek hata
yakalatır mı, kaça mal olur? Eczacı serisinde ölçmek adil değil: seri sözlüğü, tuzak listesi ve hitap
tablosu o ciltlerin düzeltilmiş hâlinden çıktı. Bu yüzden ölçüm, bu iş için yazılmış küçük, özgün bir
kitapla yapılır (eval/review/<ad>/, CC0).

İki aşama:

  translate  Kitabın İngilizcesini hattın kendi translate_chapter'ıyla çevirir (düşünmesiz, üretimdeki gibi
             parça parça). Çıktı eval/results/ altına yazılır; incelenip eval/review/<ad>/tr_ham/ olarak
             eklenir. Aynı çevirinin bir kopyasına bilinen hatalar konur (tr_tohumlu/, anahtarı tohum.json).
  review     Her çeviri kümesi (ham, tohumlu), her bölüm ve her düşünme düzeyi için gözden geçirme
             istemini (translate.review_messages, üretimdekiyle aynı) gönderir. Kaydedilen: yanıt,
             önerilen ESKİ/YENİ çiftleri, kaçının çeviride yeri bulundu, istem/yanıt/düşünme/boşa giden
             token, süre, 413/429 sayısı. Tohumlu kümede her tohum için "önerinin ESKİ'si bozuk cümleye
             dokundu mu" otomatik işaretlenir; düzeltmenin DOĞRU olup olmadığına insan bakar.

Kitap klasörü:
  kitap.json        {"baslik": ..., "hafiza": {"characters": {...}, "terms": {...}}}  (Gemini ön
                    tanımasının vereceği türden hafıza; hitap tablosu yok, yeni seri gibi)
  en/NNN.txt        İngilizce bölümler; ilk satır başlık, sonrası gövde
  tr_<küme>/NNN.txt Türkçe gövdeler (başlıksız)
  tohum.json        [{"bolum": "001", "tur": "olumsuzlama", "bozuk": "...", "dogru": "..."}]

Groq kotası çeviriyle ortak: review-bench.yml aktif kitap varken çalışmaz (force hariç).
"""
import argparse
import contextlib
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import translate  # noqa: E402
from lib import groq_client as gc, memory as mem, ner  # noqa: E402

# Dakikada 10 istek ve OTPM 1000 (AGENTS.md): istekler arası bekleme. Düşünme açık yanıtlar uzun.
SLEEP_BETWEEN = 7.0
MAX_WAIT = 900  # tüm anahtarlar kilitliyse bir istek için toplam bekleme (sn)


def load_book(book_dir: str) -> dict:
    with open(os.path.join(book_dir, "kitap.json"), encoding="utf-8") as f:
        meta = json.load(f)
    chapters = []
    en_dir = os.path.join(book_dir, "en")
    for name in sorted(os.listdir(en_dir)):
        if not re.fullmatch(r"\d{3}\.txt", name):
            continue
        with open(os.path.join(en_dir, name), encoding="utf-8") as f:
            text = f.read().strip()
        title, _, body = text.partition("\n")
        chapters.append({"no": name[:3], "title": title.strip(), "text": body.strip()})
    return {"meta": meta, "chapters": chapters, "dir": book_dir}


def load_variant(book_dir: str, variant: str) -> dict:
    d = os.path.join(book_dir, f"tr_{variant}")
    out = {}
    for name in sorted(os.listdir(d)):
        if re.fullmatch(r"\d{3}\.txt", name):
            with open(os.path.join(d, name), encoding="utf-8") as f:
                out[name[:3]] = f.read().strip()
    return out


def load_seeds(book_dir: str) -> list:
    path = os.path.join(book_dir, "tohum.json")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class Tee(io.TextIOBase):
    """Çağrının logunu hem ekrana yazar hem de sayım için biriktirir."""

    def __init__(self, stream):
        self.stream, self.buf = stream, []

    def write(self, s):
        self.stream.write(s)
        self.buf.append(s)
        return len(s)

    def flush(self):
        self.stream.flush()

    def text(self):
        return "".join(self.buf)


def _usage_snapshot(model: str) -> dict:
    return dict(gc.USAGE.get(model, {}))


def _delta(before: dict, after: dict) -> dict:
    keys = ("istek", "istem", "yanit", "akil", "bosa")
    return {k: after.get(k, 0) - before.get(k, 0) for k in keys}


def _call_with_wait(fn):
    """AllKeysLockedError'da kilit açılana kadar (toplam MAX_WAIT) bekleyip yeniden dener."""
    waited = 0
    while True:
        try:
            return fn(), waited
        except gc.AllKeysLockedError as e:
            wait = int(e.wait_seconds or 60) + 5
            if waited + wait > MAX_WAIT:
                raise
            waited += wait
            print(f"  Tüm anahtarlar kilitli, {wait}s bekleniyor (toplam {waited}/{MAX_WAIT}s).", flush=True)
            time.sleep(wait)


def _contexts(memory: dict, chunk: str):
    protected = ner.build_protected_str(memory, set((memory.get("characters") or {}).keys()), source_text=chunk)
    return (mem.build_context(memory, source_text=chunk),
            mem.build_context(memory, source_text=chunk, include_story=False, include_notes=False),
            protected)


# ── translate ────────────────────────────────────────────────────────────────

def stage_translate(book: dict, out_dir: str) -> int:
    memory = book["meta"].get("hafiza") or {}
    clients, key_index = gc.get_clients(), [0]
    os.makedirs(os.path.join(out_dir, "tr_ham"), exist_ok=True)
    failed = 0
    for ch in book["chapters"]:
        parts = translate._chunk(ch["text"])
        done, prev_tail = [], ""
        for i, chunk in enumerate(parts):
            memory_ctx, _, protected = _contexts(memory, chunk)
            print(f"[{ch['no']}] {ch['title']} — parça {i + 1}/{len(parts)}", flush=True)
            out, _ = _call_with_wait(lambda: translate.translate_chapter(
                {"title": ch["title"], "text": chunk}, clients, key_index, memory_ctx, protected,
                i, len(parts), prev_tail=prev_tail))
            if not out:
                failed += 1
                print(f"  Hata: {ch['no']} parça {i + 1} çevrilemedi.", flush=True)
                break
            done.append(out.strip())
            prev_tail = out.strip()[-600:]
            time.sleep(SLEEP_BETWEEN)
        if len(done) == len(parts):
            with open(os.path.join(out_dir, "tr_ham", f"{ch['no']}.txt"), "w", encoding="utf-8") as f:
                f.write("\n\n".join(done) + "\n")
    print(gc.usage_summary())
    return 1 if failed else 0


# ── review ───────────────────────────────────────────────────────────────────

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("’", "'").replace("“", '"').replace("”", '"')).strip().lower()


def seed_hits(seeds: list, chapter: str, pairs: list) -> list:
    """Her tohum için önerilerden biri bozuk cümleye dokunuyor mu (ESKİ'si onunla örtüşüyor mu)."""
    out = []
    for s in seeds:
        if s["bolum"] != chapter:
            continue
        bad = _norm(s["bozuk"])
        touched = None
        for old, new in pairs:
            o = _norm(old)
            if o and (o in bad or bad in o or _overlap(o, bad) >= 0.6):
                touched = {"eski": old.strip(), "yeni": new.strip()}
                break
        out.append({"tur": s["tur"], "bozuk": s["bozuk"], "dogru": s.get("dogru", ""), "oneri": touched})
    return out


def _overlap(a: str, b: str) -> float:
    wa, wb = set(re.findall(r"\w+", a)), set(re.findall(r"\w+", b))
    return len(wa & wb) / max(1, min(len(wa), len(wb)))


def stage_review(book: dict, out_dir: str, efforts: list, variants: list, model: str) -> int:
    memory = book["meta"].get("hafiza") or {}
    seeds = load_seeds(book["dir"])
    clients, key_index = gc.get_clients(), [0]
    os.makedirs(out_dir, exist_ok=True)
    rows = []
    sets = {v: load_variant(book["dir"], v) for v in variants}
    for ch in book["chapters"]:
        for variant in variants:
            tr = sets[variant].get(ch["no"])
            if not tr:
                continue
            _, review_ctx, protected = _contexts(memory, ch["text"])
            system_msg, user_msg = translate.review_messages(ch["text"], tr, ch["title"],
                                                             memory_ctx=review_ctx, protected_str=protected)
            for effort in efforts:
                max_out = translate.review_max_out(effort, model)
                before = _usage_snapshot(model)
                tee = Tee(sys.stdout)
                t0 = time.time()
                error = None
                with contextlib.redirect_stdout(tee):
                    print(f"[{ch['no']}] {variant} / {effort} (pay {max_out})", flush=True)
                    try:
                        reply, waited = _call_with_wait(lambda: gc.call(
                            clients, key_index, system_msg, user_msg, temperature=0.1,
                            reasoning_effort=effort, max_out=max_out, retries=0, model=model))
                    except gc.AllKeysLockedError as e:
                        reply, waited, error = None, MAX_WAIT, f"kilitli ({e.wait_seconds}s)"
                seconds = round(time.time() - t0 - waited, 1)
                log = tee.text()
                pairs = [(o.strip(), n.strip()) for o, n in translate._FIX_RE.findall((reply or "").strip())]
                _, applied, missed, problem = translate.apply_review(tr, reply or "")
                row = {
                    "bolum": ch["no"], "kume": variant, "duzey": effort, "pay": max_out,
                    "yanit_var": reply is not None, "tamam": bool(reply) and not pairs
                    and bool(re.match(r"^\W*TAMAM\b", reply.strip(), re.IGNORECASE)),
                    "cift": pairs, "uygulanan": applied, "bulunamayan": missed, "sorun": problem,
                    "token": _delta(before, _usage_snapshot(model)), "sure_sn": seconds, "bekleme_sn": waited,
                    "413": log.count("(413"), "429": log.count("rate limit"), "hata": error,
                    "tohum": seed_hits(seeds, ch["no"], pairs) if variant == "tohumlu" else [],
                    "yanit": reply,
                }
                rows.append(row)
                with open(os.path.join(out_dir, "sonuc.jsonl"), "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                time.sleep(SLEEP_BETWEEN)
    summary = summarize(rows, efforts, variants)
    with open(os.path.join(out_dir, "ozet.md"), "w", encoding="utf-8") as f:
        f.write(summary)
    print(summary)
    print(gc.usage_summary())
    return 0


def summarize(rows: list, efforts: list, variants: list) -> str:
    lines = [f"# Gözden geçirme ölçümü — {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", "",
             "| küme | düzey | çağrı | yanıt yok | TAMAM | öneri | yeri bulunan | tohuma dokunan | "
             "istem | yanıt | düşünme | boşa | sn/çağrı | 413 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for v in variants:
        for e in efforts:
            rs = [r for r in rows if r["kume"] == v and r["duzey"] == e]
            if not rs:
                continue
            seeds = [t for r in rs for t in r["tohum"]]
            touched = sum(1 for t in seeds if t["oneri"])
            tok = {k: sum(r["token"].get(k, 0) for r in rs) for k in ("istem", "yanit", "akil", "bosa")}
            lines.append(
                f"| {v} | {e} | {len(rs)} | {sum(1 for r in rs if not r['yanit_var'])} | "
                f"{sum(1 for r in rs if r['tamam'])} | {sum(len(r['cift']) for r in rs)} | "
                f"{sum(r['uygulanan'] for r in rs)} | {f'{touched}/{len(seeds)}' if seeds else '-'} | "
                f"{tok['istem']} | {tok['yanit']} | {tok['akil']} | {tok['bosa']} | "
                f"{sum(r['sure_sn'] for r in rs) / len(rs):.1f} | {sum(r['413'] for r in rs)} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("stage", choices=["translate", "review"])
    ap.add_argument("--book", required=True, help="eval/review/<ad>")
    ap.add_argument("--efforts", default="none,low,medium")
    ap.add_argument("--variants", default="ham,tohumlu")
    ap.add_argument("--model", default="", help="gözden geçirme modeli (boş = çeviri modeli)")
    ap.add_argument("--label", default="")
    args = ap.parse_args()
    book = load_book(args.book)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    out_dir = os.path.join(ROOT, "eval", "results",
                           f"review-{os.path.basename(args.book.rstrip('/'))}-{args.stage}-{args.label or stamp}")
    if args.stage == "translate":
        return stage_translate(book, out_dir)
    efforts = [e.strip() for e in args.efforts.split(",") if e.strip()]
    bad = [e for e in efforts if e not in translate.REVIEW_EFFORTS]
    if bad:
        ap.error(f"tanınmayan düzey: {', '.join(bad)}")
    variants = [v.strip() for v in args.variants.split(",") if v.strip()]
    return stage_review(book, out_dir, efforts, variants, args.model.strip() or gc.MODEL)


if __name__ == "__main__":
    sys.exit(main())
