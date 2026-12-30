"""
eptran — lib/trap_check.py

KOTASIZ ölçüm: common_pitfalls.json'daki tuzaklar işe yarıyor mu? Kaynakla hizalanmış her paragraf grubunda
İngilizce kalıp ('match') aranır, karşısındaki Türkçede yanlış karşılık ('bad') var mı bakılır. Böylece her
yeni ciltte "kaynakta 12 yerde geçti, 1'inde yanlışa düşüldü" görülür; hâlâ sık düşülen tuzak ya kodla
düzeltilir (lib/auto_fixes.py) ya da kaydı değiştirilir.

Yalnızca iki alanı da olan kayıtlar ölçülür. Rapor herkese açık PR'a düştüğü için metin alıntılanmaz: kalıbın
adı, sayılar ve bölüm numaraları yazılır.
"""
import re
from collections import defaultdict

from . import pitfalls, source_checks as sc


def _lower(text: str) -> str:
    return text.replace("I", "ı").replace("İ", "i").lower().replace("’", "'")


def _rules(entries=None) -> list:
    out = []
    for e in pitfalls._load_entries() if entries is None else entries:
        if e.get("match") and e.get("bad"):
            try:
                out.append((e["pattern"], re.compile(e["match"], re.MULTILINE), re.compile(e["bad"])))
            except re.error:
                continue
    return out


def count(pairs: list, entries=None) -> list:
    """pairs: [(bölüm_no, en_metin, tr_metin)]. Döner: [(kalıp, geçtiği yer, yanlış, [bölümler])], çok yanlıştan aza."""
    rules = _rules(entries)
    seen, wrong, where = defaultdict(int), defaultdict(int), defaultdict(set)
    for no, en_text, tr_text in pairs:
        en, tr = sc.paragraphs(en_text), sc.paragraphs(tr_text)
        for ei, tj in sc.align(en, tr):
            en_g = " ".join(en[k] for k in ei).replace("’", "'")
            tr_g = _lower(" ".join(tr[k] for k in tj))
            for name, match, bad in rules:
                if tr_g and match.search(en_g):
                    seen[name] += 1
                    if bad.search(tr_g):
                        wrong[name] += 1
                        where[name].add(no)
    return sorted(((n, seen[n], wrong[n], sorted(where[n])) for n in seen), key=lambda r: (-r[2], -r[1], r[0]))


def render(rows: list) -> str:
    """Tutarlılık raporundaki bölüm; tuzak hiç geçmiyorsa boş."""
    if not rows:
        return ""
    seen, wrong = sum(r[1] for r in rows), sum(r[2] for r in rows)
    lines = ["#### Bilinen çeviri tuzakları (kotasız)", "",
             f"_common_pitfalls.json'daki kalıplar kaynakta **{seen}** yerde geçiyor, **{wrong}** yerde yanlış "
             f"karşılık görünüyor. Bakılacak yerlerdir; bağlama göre doğru olan da çıkabilir._"]
    bad = [r for r in rows if r[2]]
    if bad:
        lines.append("")
    for name, n, w, chapters in bad:
        lines.append(f"- {name}: {n} yerin {w}'inde (bölüm {', '.join(map(str, chapters))})")
    return "\n".join(lines)
