#!/usr/bin/env python3
"""
eptran — eval/golden_pool.py

Okuyucu önerilerinden gelen ALTIN SET ADAY HAVUZUNU (eptran-library'deki .golden/)
listeler ve bir çifti common_pitfalls.json'a taşır. Havuz hiçbir prompta kendiliğinden
girmez; hangi çiftin kalıcı kurala dönüşeceğine sen karar verirsin.

Kullanım (repo kökünden):

  python eval/golden_pool.py list                         # library'yi (public) klonlayıp listeler
  python eval/golden_pool.py list --dir ../eptran-library # yerel kopyadan
  python eval/golden_pool.py pitfall <id> --pattern "thousand-yard stare"
  python eval/golden_pool.py pitfall <id> --pattern "..." --avoid "..." --correct "..." --dry-run

NEDEN --pattern ZORUNLU: havuz Türkçe→Türkçe düzeltmeleri tutar (okuyucu çeviriyi düzeltir);
common_pitfalls.json ise İNGİLİZCE kaynak örüntüsünü ister ("eunuch", "down to earth"...).
Kaynak örüntüyü ben çıkaramam, sen yazarsın. --avoid/--correct verilmezse çiftin
önce/sonra metni kullanılır.

HER ÇİFT TUZAK DEĞİLDİR: Yazım hatası ("hizmetkâzdı"), tek seferlik üslup tercihi ya da
doğru bir karşılığın daha gevşek bir alternatifi (örn. "aşılamak" doğru bir karşılık) kalıcı
kurala dönüşmemeli. Tuzak = farklı kitaplarda TEKRAR eden, anlam kaydıran bir örüntü.

fewshot.json için bu araç yok: few-shot tam bir kaynak+çeviri paragrafı ister, havuzda yalnızca
düzeltilen parça var (eval/add_pair.py fewshot).
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PITFALLS_FILE = os.path.join(ROOT, "common_pitfalls.json")
DEFAULT_REPO = "dpentx/eptran-library"
POOL_DIR = ".golden"


def load_pool(lib_dir: str) -> list:
    """library klasöründeki .golden/*/*.json kayıtlarını düz bir çift listesine açar."""
    pairs = []
    for path in sorted(glob.glob(os.path.join(lib_dir, POOL_DIR, "*", "*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, json.JSONDecodeError):
            print(f"Uyarı: bozuk havuz kaydı atlandı: {path}", file=sys.stderr)
            continue
        for p in rec.get("pairs", []):
            if not isinstance(p, dict) or "id" not in p:
                continue
            pairs.append({**p, "slug": rec.get("slug", ""), "chapter": rec.get("chapter", ""),
                          "chapter_title": rec.get("chapter_title", ""), "created": rec.get("created", "")})
    return pairs


def find_pair(pool: list, ref: str) -> dict:
    hits = [p for p in pool if p["id"] == ref]
    if not hits:
        raise SystemExit(f"Havuzda '{ref}' kimlikli çift yok. `list` ile bak.")
    if len(hits) > 1:
        raise SystemExit(f"'{ref}' birden fazla kayıtta var: "
                         + ", ".join(f"{h['slug']}/{h['chapter']}-{h['created']}" for h in hits))
    return hits[0]


def read_pitfalls(path: str = PITFALLS_FILE) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_pitfalls(data: dict, path: str = PITFALLS_FILE):
    """Mevcut biçimi korur: _meta tek satır, her kayıt tek satır (gidiş-dönüş birebir aynı)."""
    entries = ",\n".join("    " + json.dumps(e, ensure_ascii=False) for e in data["entries"])
    text = ("{\n  \"_meta\": " + json.dumps(data["_meta"], ensure_ascii=False) + ",\n"
            "  \"entries\": [\n" + entries + "\n  ]\n}\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def add_pitfall(data: dict, pattern: str, avoid: str, correct: str) -> dict:
    """Yeni kaydı ekler; aynı örüntü varsa (büyük/küçük harf duyarsız) reddeder."""
    pattern, avoid, correct = pattern.strip(), avoid.strip(), correct.strip()
    if not pattern or not correct:
        raise SystemExit("--pattern ve düzeltme (correct) boş olamaz.")
    for e in data["entries"]:
        if e.get("pattern", "").strip().casefold() == pattern.casefold():
            raise SystemExit(f"Bu örüntü zaten var: {e}")
    entry = {"pattern": pattern, "avoid": avoid, "correct": correct}
    data["entries"].append(entry)
    return entry


def _lib_dir(args):
    if args.dir:
        return args.dir, None
    tmp = tempfile.mkdtemp(prefix="eptran-lib-")
    subprocess.run(["git", "clone", "--quiet", "--depth", "1",
                    f"https://github.com/{args.repo}.git", tmp], check=True)
    return tmp, tmp


def cmd_list(args) -> int:
    lib, _ = _lib_dir(args)
    pool = load_pool(lib)
    if not pool:
        print("Havuz boş (henüz birleşen öneri yok).")
        return 0
    for p in pool:
        print(f"[{p['id']}]  {p['slug']} / {p['chapter']}  {p['chapter_title']}")
        print(f"    önce : {p['before']}")
        print(f"    sonra: {p['after']}")
        if p.get("context_before") or p.get("context_after"):
            print(f"    bağlam: …{p.get('context_before', '')} ⟦·⟧ {p.get('context_after', '')}…")
        if p.get("note"):
            print(f"    not  : {p['note']}")
    print(f"\n{len(pool)} aday. Tuzak olarak taşımak için: pitfall <id> --pattern \"<İngilizce örüntü>\"")
    return 0


def cmd_pitfall(args) -> int:
    lib, _ = _lib_dir(args)
    pair = find_pair(load_pool(lib), args.id)
    data = read_pitfalls()
    entry = add_pitfall(data, args.pattern, args.avoid if args.avoid is not None else pair["before"],
                        args.correct if args.correct is not None else pair["after"])
    print("Eklenecek kayıt:\n  " + json.dumps(entry, ensure_ascii=False))
    if args.dry_run:
        print("(dry-run: dosya değişmedi)")
        return 0
    write_pitfalls(data)
    print(f"{PITFALLS_FILE} güncellendi. Değişikliği bir dalda commit'leyip PR aç (main korumalı).")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("list", "pitfall"):
        p = sub.add_parser(name)
        p.add_argument("--dir", help="yerel eptran-library klasörü (yoksa --repo klonlanır)")
        p.add_argument("--repo", default=DEFAULT_REPO)
        if name == "pitfall":
            p.add_argument("id", help="havuzdaki çiftin id'si (list çıktısında köşeli parantez içinde)")
            p.add_argument("--pattern", required=True, help="İNGİLİZCE kaynak örüntüsü")
            p.add_argument("--avoid", help="kaçınılacak yanlış (varsayılan: çiftin 'önce' metni)")
            p.add_argument("--correct", help="doğru karşılık (varsayılan: çiftin 'sonra' metni)")
            p.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    return {"list": cmd_list, "pitfall": cmd_pitfall}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
