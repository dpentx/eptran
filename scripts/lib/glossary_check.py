"""
eptran — lib/glossary_check.py

KOTASIZ sözlük tutarlılık denetimi (LLM yok). Kitap PR'ı açılınca tutarlılık raporunun
(scripts/consistency_report.py) ilk bölümü olarak çalışır; Gemini kotası bitse de rapor verir.

İki tür bulgu:
  * INGILIZCE_BICIM: sözlükte Türkçe karşılığı farklı olan bir ad/terim metinde İngilizce
    biçimiyle kalmış ("Empress Gyokuyou" yerine "İmparatoriçe Gyokuyou" olmalıydı).
  * YAZIM_VARYANTI: bir karakter adının sözlükteki biçiminden farklı yazımı
    ("Gyokuou" / "Gyoku-ou", "Enen" / "En’en", "Jinsi" / "Jinshi").

Danışmanlıktır: hiçbir dosyayı değiştirmez. Yanlış alarmı azaltmak için varyant denetimi
yalnızca büyük harfle başlayan kelimelere bakar; tek harf farkı yalnızca 6+ harfli adlarda
sayılır ve sözlükteki başka bir ada denk gelen kelime asla varyant sayılmaz.
"""
import re

_WORD = re.compile(r"[A-ZÇĞİÖŞÜ][\w\-’']*")
_SUFFIX = re.compile(r"[’'][a-zçğıöşü]+$")


def _norm(s: str) -> str:
    return re.sub(r"[\s\-’'.]", "", s).lower()


def _edit1(a: str, b: str) -> bool:
    """Tam olarak bir ekleme/silme/değiştirme farkı mı?"""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    for i in range(len(b)):
        if b[:i] + b[i + 1:] == a:
            return True
    return False


def _strip_suffix(word: str) -> str:
    # "Maomao’nun" -> "Maomao", "En’en’in" -> "En’en" (yalnızca SON ek atılır)
    return _SUFFIX.sub("", word)


def english_forms(chapters: list, characters: dict, terms: dict) -> list:
    """[(sözlük_ingilizce, türkçe, [bölüm_no...])]"""
    out = []
    for en, tr in list(characters.items()) + list(terms.items()):
        if not en or not tr or _norm(en) == _norm(tr) or not re.search(r"[A-Za-z]", en):
            continue
        flags = 0 if en[:1].isupper() else re.IGNORECASE
        rx = re.compile(r"(?<![\w’'])" + re.escape(en) + r"(?![\w])", flags)
        hits = [no for no, _, text in chapters if rx.search(text.replace(tr, " "))]
        if hits:
            out.append((en, tr, hits))
    return out


_STUTTER = re.compile(r"^(\w{1,2})-(?=\1)", re.IGNORECASE)   # "J-Jinshi" kekemelik


def variants(chapters: list, characters: dict) -> list:
    """[(metindeki_biçim, sözlükteki_biçim, adet, [bölüm_no...])]

    Normalize hâli aynı olan farklı yazımlar (tire/kesme/boşluk farkı: "Gyoku-en"/"Gyokuen")
    her zaman bulgudur. Tek harf farkı (6+ harfli adlarda) yalnızca NADİR ise bulgudur
    (en fazla 3 kez ya da doğru yazımın %20'sinden az): sık geçen benzer ad büyük olasılıkla
    başka bir karakterdir ("Suirei" ile "Suiren" gibi)."""
    names = {}

    def add(tok):
        tok = tok.replace("'", "’")
        if len(_norm(tok)) >= 4 and tok[:1].isupper():
            names.setdefault(_norm(tok), tok)

    for en, tr in characters.items():
        en, tr = (en or "").strip(), (tr or "").strip()
        for form in (en, tr):
            if form and " " not in form:
                add(form)
        # Çok kelimeli kayıtlarda yalnızca İKİ dilde de geçen kelime özel addır
        # ("Empress Gyokuyou"/"İmparatoriçe Gyokuyou" -> Gyokuyou); "Kardeşi", "Consort" gibi
        # sıradan kelimeler ad sayılmaz.
        if " " in en or " " in tr:
            en_t = {_strip_suffix(t.replace("'", "’")) for t in en.split()}
            tr_t = {_strip_suffix(t.replace("'", "’")) for t in tr.split()}
            for tok in en_t & tr_t:
                add(tok)
    known_raw = set(names.values())
    seen, counts = {}, {}
    for no, _, text in chapters:
        for m in _WORD.finditer(text.replace("'", "’")):
            word = _STUTTER.sub("", _strip_suffix(m.group(0))).strip("-’")
            if len(word) < 4:
                continue
            counts[word] = counts.get(word, 0) + 1
            if word in known_raw:
                continue
            key = _norm(word)
            canon, exact = names.get(key), True
            if canon is None and len(key) >= 5:
                canon = next((c for k, c in names.items() if len(k) >= 6 and _edit1(key, k)), None)
                exact = False
            if canon and canon != word:
                cnt, chs, ex = seen.get((word, canon), (0, [], exact))
                seen[(word, canon)] = (cnt + 1, chs + ([no] if no not in chs else []), ex)
    out = []
    for (word, canon), (n, chs, exact) in seen.items():
        if not exact and not (n <= 3 or n < 0.2 * counts.get(canon, 0)):
            continue
        out.append((word, canon, n, chs))
    return sorted(out, key=lambda r: -r[2])


def render(eng: list, var: list, max_rows: int = 25) -> str:
    lines = ["#### Sözlük denetimi (kotasız)", ""]
    if not eng and not var:
        lines.append("Sözlükten sapma bulunmadı.")
        return "\n".join(lines)
    for en, tr, hits in eng[:max_rows]:
        lines.append(f"- İngilizce biçim kalmış: “{en}” → “{tr}” olmalı (bölüm {', '.join(map(str, hits[:12]))})")
    for word, canon, n, hits in var[:max_rows]:
        lines.append(f"- Yazım varyantı: “{word}” ({n} kez, bölüm {', '.join(map(str, hits[:12]))}) "
                     f"→ sözlükte “{canon}”")
    return "\n".join(lines)
