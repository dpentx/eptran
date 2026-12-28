"""
eptran — lib/source_checks.py

KOTASIZ kaynak karşılaştırması (LLM yok). Her bölümün İngilizce aslı ile Türkçe çevirisini paragraf
paragraf hizalar (uzunluk tabanlı, Gale-Church benzeri dinamik programlama) ve modelin sessizce
yaptığı türden hataları arar:

  * SAYI: hizalanmış paragraf grubunda İngilizcedeki bir sayı (rakam ya da yazıyla, 3 ve üstü)
    Türkçede yok. Komşu gruplar da taranır (hizalama sınırı kaysa bile yanlış alarm olmasın).
  * EKSIK_PARAGRAF: uzun bir İngilizce paragrafın Türkçe karşılığı yok (atlanmış olabilir).
  * UZUNLUK: bölümün Türkçe/İngilizce uzunluk oranı olağan aralığın dışında.
  * TIRNAK: İngilizcede tırnaklı konuşma var, Türkçede tırnak düşmüş; ya da Türkçedeki açılış/kapanış
    dengesi İngilizceninkinden farklı.
  * KAYAN_DIYALOG: Türkçede İngilizceden fazla kısa diyalog satırı (bir konuşma başka paragrafa
    taşınmış ya da ikilenmiş olabilir).
  * KARAKTER: İngilizcedeki Çince/Japonca/Korece karakterler (kitap kodu 一-2-II gibi) Türkçede yok
    (knh-9: kodlar temizlikte silinmiş ya da "Bir-İki-İki" diye yazılmıştı).
  * TEKRAR: aynı bölümde uzun bir paragraf (ya da yakındaki uzun bir paragrafın sonu) bir kez daha
    yazılmış, İngilizcede böyle bir tekrar yok (knh-9, 18. bölüm: üç paragraflık blok ikilenmişti).

knh-02'nin İngilizce aslıyla satır satır düzeltilmesinde (Aralık 2026) elle kullanılan denetimlerin
hatta taşınmış hâli. Ayar knh-02 üzerinde yapıldı: aynı bölümlerin ham makine çevirisi ile elle düzeltilmiş
hâli karşılaştırıldı ve yalnızca ikisini ayırt eden sinyaller bırakıldı (tırnak 23 → 0, kayan diyalog
36 → 0 bulgu). Olumsuzluk denetimi bilerek YOK: temiz metinde 22, ham metinde 29 bulgu verdi ("not
allowed" → "yasak", "not that it matters" → "bana ne" gibi meşru çeviriler). DANIŞMANLIKTIR: dosya
değiştirmez, hiçbir şeyi engellemez. Bulgular "bakılacak yer"dir, yanlış alarm olabilir.
Rapor herkese açık PR'a yorum olarak düştüğü için İngilizce kaynaktan metin alıntılanmaz; yalnızca
kısa Türkçe parçalar ve sayılar yazılır.
"""
import math
import os
import re

# ---------------------------------------------------------------- hizalama

_C, _S2 = 1.12, 6.8   # Türkçe/İngilizce karakter oranı ve varyansı (knh-02'den)
_PENALTY = {(1, 1): 0, (1, 0): 4.5, (0, 1): 4.5, (2, 1): 2.3, (1, 2): 2.3, (3, 1): 5, (1, 3): 5}


def _cost(len_en: int, len_tr: int) -> float:
    if len_en == 0 and len_tr == 0:
        return 0.0
    mean = (len_en + len_tr / _C) / 2
    d = (len_tr - len_en * _C) / math.sqrt(max(mean, 1) * _S2)
    return d * d / 2


def align(en: list, tr: list) -> list:
    """[(en_indeksleri, tr_indeksleri)] — sırayı koruyan 1-1, 1-0, 0-1, 2-1, 1-2, 3-1, 1-3 grupları.
    Uzun bölümlerde hızlı kalsın diye köşegen çevresinde bir bantla sınırlı."""
    n_en, n_tr = len(en), len(tr)
    if not n_en or not n_tr:
        return [([i], []) for i in range(n_en)] + [([], [j]) for j in range(n_tr)]
    band = max(40, abs(n_en - n_tr) + 20)
    inf = float("inf")
    cost = {(0, 0): 0.0}
    back = {}
    len_en = [len(x) for x in en]
    len_tr = [len(x) for x in tr]
    for i in range(n_en + 1):
        center = i * n_tr / n_en
        lo, hi = max(0, int(center) - band), min(n_tr, int(center) + band)
        for j in range(lo, hi + 1):
            here = cost.get((i, j), inf)
            if here == inf:
                continue
            for (a, b), pen in _PENALTY.items():
                if i + a > n_en or j + b > n_tr:
                    continue
                c = here + pen + _cost(sum(len_en[i:i + a]), sum(len_tr[j:j + b]))
                if c < cost.get((i + a, j + b), inf):
                    cost[(i + a, j + b)] = c
                    back[(i + a, j + b)] = (a, b)
    if (n_en, n_tr) not in back:   # bant dışında kaldı: hizalanamadı
        return []
    groups, i, j = [], n_en, n_tr
    while i or j:
        a, b = back[(i, j)]
        groups.append((list(range(i - a, i)), list(range(j - b, j))))
        i, j = i - a, j - b
    return groups[::-1]


# ---------------------------------------------------------------- sayılar

_EN_UNITS = {"three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
             "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
             "seventeen": 17, "eighteen": 18, "nineteen": 19, "dozen": 12}
_EN_SMALL = {"one": 1, "two": 2, **{k: v for k, v in _EN_UNITS.items() if v < 10}}
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
            "eighty": 80, "ninety": 90}
_EN_ORD = {"third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9,
           "tenth": 10}
# "dörd": ünsüz yumuşaması (dördü, dörder, dördünü)
_TR_UNITS = {"iki": 2, "üç": 3, "dört": 4, "dörd": 4, "beş": 5, "altı": 6, "yedi": 7, "sekiz": 8, "dokuz": 9}
_TR_TENS = {"on": 10, "yirmi": 20, "otuz": 30, "kırk": 40, "elli": 50, "altmış": 60, "yetmiş": 70,
            "seksen": 80, "doksan": 90}
_TR_ORD = {"üçüncü": 3, "dördüncü": 4, "beşinci": 5, "altıncı": 6, "yedinci": 7, "sekizinci": 8,
           "dokuzuncu": 9, "onuncu": 10}
# "altı" ekli biçimleri: "altısı", "altıya", "altıda" — ama "altın" (altın) ve "altında" (altında) değil.
_ALTI_FORMS = re.compile(r"^altı(s\w*|y\w*|da|dan|şar\w*)?$")


def _runs(tokens: list, value) -> list:
    """Ardışık sayı sözcüklerini tek sayıya çevirir: "twelve hundred" → 1200, "bin iki yüz" → 1200,
    "yetmiş iki" → 72. Dizi noktalamada ve geçersiz birleşimde kesilir: "beşte üç" → 5 ve 3 (kesir),
    yani birlerin ardından gelen birler toplanmaz.
    value(token) → ("n", değer) | ("x100", None) | ("x1000", None) | None (sayı değil / ayraç)"""
    out, total, cur, last = [], 0, 0, None

    def flush():
        nonlocal total, cur, last
        if last is not None:
            out.append(total + cur)
        total, cur, last = 0, 0, None

    for tok in tokens:
        v = value(tok)
        if v is None:
            flush()
            continue
        kind, n = v
        if kind == "n":
            joins = last is None or last in ("x100", "x1000") or (
                last == "n" and cur % 10 == 0 and cur < 100 and 0 < n < 10)
            if not joins:
                flush()
            cur += n
        elif kind == "x100":
            cur = (cur or 1) * 100
        else:
            total += (cur or 1) * 1000
            cur = 0
        last = kind
    flush()
    return out


def _tokens(text: str, word_rx: str) -> list:
    """Sözcükler ve ayraç olarak noktalama ("|"): kesir ve listeler birleşmesin."""
    return ["|" if not re.match(word_rx, t) else t for t in re.findall(word_rx + r"|[^\w\s]", text)]


def _en_value(tok: str):
    if tok.isdigit():
        return ("n", int(tok))
    if tok in ("hundred",):
        return ("x100", None)
    if tok in ("thousand",):
        return ("x1000", None)
    for table in (_EN_TENS, _EN_UNITS, _EN_SMALL, _EN_ORD):
        if tok in table:
            return ("n", table[tok])
    return None


# Sayı içerse de sayı anlamı taşımayan kalıplar ("a third party" = "tarafsız biri").
_EN_NUMBER_IDIOMS = re.compile(r"\bthird[\s-]+part(y|ies)\b|\bsecond thoughts?\b", re.I)


def en_numbers(text: str) -> set:
    # Kesirler ("three out of five") ve "one in ten" de bu yoldan geçer; "one" tek başına sayı sayılmaz.
    text = _EN_NUMBER_IDIOMS.sub(" ", text)
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text.lower()).replace("-", " ")
    tokens = _tokens(text, r"[a-z]+|\d+")
    # "a hundred and twenty": sayılar arasındaki "and" bağlaçtır
    tokens = [t for i, t in enumerate(tokens)
              if not (t == "and" and 0 < i < len(tokens) - 1
                      and _en_value(tokens[i - 1]) and _en_value(tokens[i + 1]))]
    return {x for x in _runs(tokens, _en_value) if x >= 3}


def _tr_value(word: str):
    """Türkçe sayı sözcüğü (ekli biçimler dahil): "üçü", "beşer", "yediye", "otuzlu", "on altısında"."""
    if word.isdigit():
        return ("n", int(word))
    if word == "bir":
        return ("n", 1)
    # "yüzde" (yüzde on = %10) ve "yüzü/yüze" (yüz = surat) sayı değildir; "bina", "bindi" de değil.
    if word in ("yüz", "yüzlerce"):
        return ("x100", None)
    if word in ("bin", "bine", "binde", "binden", "binin", "binlik", "binlerce", "binler", "binleri"):
        return ("x1000", None)
    if word in ("düzine", "düzinelerce"):
        return ("n", 12)
    for k, v in _TR_ORD.items():
        if word.startswith(k):
            return ("n", v)
    if word in _TR_TENS:
        return ("n", _TR_TENS[word])
    for k, v in _TR_TENS.items():
        # "on" ekli biçimleri ("ona", "onu", "onda") zamirle karışır: yalnızca yalın "on" sayılır
        if k != "on" and word.startswith(k) and len(word) - len(k) <= 4:
            return ("n", v)
    if _ALTI_FORMS.match(word):
        return ("n", 6)
    for k, v in _TR_UNITS.items():
        if k != "altı" and (word == k or (word.startswith(k) and len(word) - len(k) <= 5
                                          and not word.startswith(k + "nci"))):
            return ("n", v)
    return None


def tr_numbers(text: str) -> set:
    text = text.replace("I", "ı").replace("İ", "i").lower().replace("’", " ")
    text = re.sub(r"(?<=\d)\.(?=\d{3})", "", text)
    words = _tokens(text, r"[a-zçğıöşüâîû]+|\d+")
    # "onda bir" (one in ten): "onda" ardından bir sayı geliyorsa 10'dur, ve kesirdir (toplanmaz)
    fixed = []
    for i, w in enumerate(words):
        if w in ("onda", "ondan") and i + 1 < len(words) and (_tr_value(words[i + 1])
                                                               or words[i + 1].startswith("bir")):
            fixed += ["on", "|"]
        else:
            fixed.append(w)
    found = {x for x in _runs(fixed, _tr_value) if x >= 3}
    if "yarım saat" in text:          # "thirty minutes"
        found.add(30)
    return found


# ---------------------------------------------------------------- tırnak

_SHORT_QUOTE_MAX = 45


def _quote_balance(text: str) -> int:
    return text.count("“") - text.count("”")


def _has_quotes(text: str) -> bool:
    return any(q in text for q in "“”\"«»")


def _short_quote(line: str) -> bool:
    return len(line) < _SHORT_QUOTE_MAX and line.startswith("“") and line.count("“") == 1


# ---------------------------------------------------------------- denetim

KINDS = {
    "SAYI": "Sayı",
    "EKSIK_PARAGRAF": "Eksik paragraf",
    "UZUNLUK": "Uzunluk oranı",
    "TIRNAK": "Tırnak",
    "KAYAN_DIYALOG": "Kayan diyalog",
    "KARAKTER": "Kaynak karakteri",
    "TEKRAR": "Tekrarlanan paragraf",
    "HIZALANAMADI": "Hizalanamadı",
}
_PLACEHOLDER = re.compile(r"^\[(EPUB_)?IMAGE[:\]]")
_MIN_MISSING_CHARS = 60
_MERGED_MIN_RATIO = 0.6
_RATIO_LO, _RATIO_HI, _RATIO_MIN_CHARS = 0.85, 1.6, 1500
# Çince/Japonca/Korece karakter dizileri: kaynakta geçen kod ya da isim çeviride aynen kalmalı.
_CJK_RUN = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]+")
_REPEAT_MIN, _REPEAT_WINDOW = 40, 6


def paragraphs(text: str) -> list:
    out = []
    for line in (text or "").split("\n"):
        line = line.strip()
        if line and not _PLACEHOLDER.match(line):
            out.append(line)
    return out


def _snip(text: str, n: int = 70) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _repeats(paras: list) -> list:
    """[(ilk, tekrar)] dizinleri: aynı bölümde ikinci kez geçen uzun paragraf ya da yakında geçen uzun
    bir paragrafın sonunun/başının ayrı paragraf olarak yinelenmesi. Kısa satırlar (“Evet.”) sayılmaz."""
    norms = [re.sub(r"\W+", "", p.lower()) for p in paras]
    seen, out = {}, []
    for i, k in enumerate(norms):
        if len(k) < _REPEAT_MIN:
            continue
        if k in seen:
            out.append((seen[k], i))
            continue
        seen[k] = i
        for j in range(max(0, i - _REPEAT_WINDOW), i):
            if len(norms[j]) > len(k) and (norms[j].endswith(k) or norms[j].startswith(k)):
                out.append((j, i))
                break
    return out


def check_chapter(no: int, en_text: str, tr_text: str) -> list:
    """[(tür, bölüm_no, ayrıntı)] — ayrıntı yalnızca Türkçe parça ve sayılar içerir."""
    en, tr = paragraphs(en_text), paragraphs(tr_text)
    if not en or not tr:
        return []
    found = []
    tr_rep = _repeats(tr)
    if len(tr_rep) > len(_repeats(en)):
        for first, again in tr_rep:
            found.append(("TEKRAR", no, f"{again - first} paragraf önceki metin yinelenmiş: “{_snip(tr[again], 50)}”"))
    en_chars, tr_chars = sum(map(len, en)), sum(map(len, tr))
    ratio = tr_chars / max(1, en_chars)
    if en_chars >= _RATIO_MIN_CHARS and not (_RATIO_LO <= ratio <= _RATIO_HI):
        found.append(("UZUNLUK", no, f"Türkçe/İngilizce oranı {ratio:.2f}"))
    if ratio < 0.5 or ratio > 2.5:
        # Bölümler eşleşmiyor (kaynakta farklı bölünme): ayrıntılı karşılaştırma anlamsız olur.
        found.append(("HIZALANAMADI", no, "bölüm uzunlukları çok farklı, ayrıntılı karşılaştırma atlandı"))
        return found
    groups = align(en, tr)
    if not groups:
        found.append(("HIZALANAMADI", no, "paragraflar hizalanamadı"))
        return found
    for gi, (ei, tj) in enumerate(groups):
        en_g = " ".join(en[k] for k in ei)
        tr_g = " ".join(tr[k] for k in tj)
        if ei and not tj:
            if len(en_g) >= _MIN_MISSING_CHARS:
                prev_tr = next((tr[g[1][-1]] for g in reversed(groups[:gi]) if g[1]), "")
                found.append(("EKSIK_PARAGRAF", no,
                              f"{len(en_g)} karakterlik İngilizce paragrafın karşılığı yok"
                              + (f"; şundan sonra: “{_snip(prev_tr, 50)}”" if prev_tr else "")))
            continue
        if not ei or not tj:
            continue
        # Atlanmış paragraf çoğu zaman (1,0) grubu olarak değil, birleşme olarak görünür: hizalayıcı iki
        # İngilizce paragrafı tek bir Türkçe paragrafa bağlar, ama o Türkçe paragraf ikisini birden
        # karşılayamayacak kadar kısadır. Meşru birleşmelerde oran ~1,0-1,2.
        if len(ei) >= 2 and len(tj) == 1 and len(en_g) >= 2 * _MIN_MISSING_CHARS:
            merged_ratio = len(tr_g) / (len(en_g) * _C)
            if merged_ratio < _MERGED_MIN_RATIO:
                found.append(("EKSIK_PARAGRAF", no,
                              f"{len(ei)} İngilizce paragraf tek ve kısa bir Türkçe paragrafa düşüyor "
                              f"(oran {merged_ratio:.2f}); biri atlanmış olabilir: “{_snip(tr_g, 50)}”"))
        near = " ".join(tr[k] for g in groups[max(0, gi - 1):gi + 2] for k in g[1])
        lost = sorted({run for run in _CJK_RUN.findall(en_g) if run not in near})
        if lost:
            found.append(("KARAKTER", no, f"kaynaktaki {', '.join(lost)} Türkçede yok: “{_snip(tr_g)}”"))
        tr_nums = tr_numbers(near)
        # İngilizce "ten thousand, twenty" deyip "bin"i örtük bırakabiliyor; Türkçe "yirmi bin" der.
        missing = sorted(n for n in en_numbers(en_g) if n not in tr_nums and n * 1000 not in tr_nums)
        if missing:
            found.append(("SAYI", no, f"İngilizcede {', '.join(map(str, missing))} var, Türkçede yok: “{_snip(tr_g)}”"))
        # Tırnaklar komşu gruplarla birlikte SAYILIR (aynı sebep): Türkçede iki ya da daha fazla açılış
        # tırnağı eksikse konuşma anlatıya dönmüş olabilir.
        if "“" in en_g:
            window = groups[max(0, gi - 1):gi + 2]
            en_q = sum(en[k].count("“") for g in window for k in g[0])
            tr_q = sum(tr[k].count("“") + tr[k].count('"') // 2 for g in window for k in g[1])
            if en_q - tr_q >= 2:
                found.append(("TIRNAK", no, f"{en_q - tr_q} konuşmanın tırnağı düşmüş olabilir: “{_snip(tr_g)}”"))
        if any(_quote_balance(tr[k]) for k in tj) and _quote_balance(tr_g) != _quote_balance(en_g):
            found.append(("TIRNAK", no, f"açılış/kapanış tırnakları dengesiz: “{_snip(tr_g)}”"))
        if len(tj) >= 2 and len(tj) > len(ei):
            extra = [k for k in tj if _short_quote(tr[k])]
            if extra and tr_g.count("“") > en_g.count("“"):
                found.append(("KAYAN_DIYALOG", no, f"fazladan kısa diyalog satırı: “{_snip(tr[extra[0]], 45)}”"))
    return found


def compare_book(pairs: list) -> list:
    """pairs: [(bölüm_no, en_metin, tr_metin)]"""
    out = []
    for no, en_text, tr_text in pairs:
        out.extend(check_chapter(no, en_text, tr_text))
    return out


def render(findings: list, chapters_checked: int, per_kind: int = 8) -> str:
    head = ["#### Kaynakla karşılaştırma (kotasız)", "",
            f"_{chapters_checked} bölüm İngilizce aslıyla paragraf paragraf hizalandı. "
            "Bulgular bakılacak yerlerdir; yanlış alarm olabilir._"]
    if not findings:
        return "\n".join(head + ["", "Bulgu yok."])
    lines = head + [""]
    for kind, label in KINDS.items():
        rows = [f for f in findings if f[0] == kind]
        if not rows:
            continue
        lines.append(f"- **{label}** ({len(rows)})")
        for _, no, detail in rows[:per_kind]:
            lines.append(f"  - Bölüm {no}: {detail}")
        if len(rows) > per_kind:
            lines.append(f"  - … ve {len(rows) - per_kind} tane daha")
    return "\n".join(lines)


# ---------------------------------------------------------------- kitap düzeyi

def _tr_body(text: str) -> str:
    """Çalışma biçimi ('# ...\\n\\n<başlık>\\n\\n<gövde>') ya da yayın biçimi ('<başlık>\\n\\n<gövde>')."""
    parts = text.split("\n\n", 2)
    if parts and parts[0].startswith("#") and len(parts) == 3:
        return parts[2]
    return text.split("\n\n", 1)[1] if "\n\n" in text else ""


_EN_HEADING = re.compile(r"^(chapter\s+\w+|prologue|epilogue|interlude|afterword|side story)\b", re.I)


def _norm_heading(s: str) -> str:
    return re.sub(r"[\W_]+", " ", s).strip().lower()


def _en_body(chapter: dict) -> str:
    """İngilizce gövde, başlık satırı olmadan. extract_epub başlığı bazen gövdede bırakıyor; Türkçe
    tarafta başlık ayrı satır olduğu için ilk paragraf yanlış hizalanırdı (knh-12, 15. bölüm)."""
    text, title = chapter.get("text") or "", chapter.get("title") or ""
    first, sep, rest = text.lstrip().partition("\n")
    if sep and rest.strip() and (_norm_heading(first) == _norm_heading(title)
                                 or (_EN_HEADING.match(first.strip()) and len(first) < 120)):
        return rest
    return text


def source_chapters(slug: str, originals_dir: str = "input/.originals") -> list:
    """Kitabın İngilizce bölümleri [{"title", "text"}]; n. eleman n+1 numaralı bölümdür. Kaynak yoksa []."""
    src = next((os.path.join(originals_dir, slug + ext) for ext in (".epub", ".pdf")
                if os.path.exists(os.path.join(originals_dir, slug + ext))), None)
    if not src:
        return []
    import translate   # ağır bağımlılıklar (ebooklib, fitz) yalnızca gerektiğinde
    if src.endswith(".epub"):
        return translate.extract_epub(src)[0]
    return translate.extract_pdf(src, slug)[0]


def section(slug: str, tr_chapters: list, originals_dir: str = "input/.originals") -> str:
    """Tutarlılık raporuna eklenecek bölüm; kaynak yoksa boş dizgi.
    tr_chapters: consistency_report._read_chapters biçimi [(no, başlık, metin)]."""
    from lib import boilerplate
    en_chapters = source_chapters(slug, originals_dir)
    if not en_chapters:
        return ""
    pairs = []
    for no, _title, text in tr_chapters:
        if not 1 <= no <= len(en_chapters):
            continue
        chapter = en_chapters[no - 1]
        if boilerplate.is_boilerplate_title(chapter.get("title") or ""):
            continue   # çevirmen notu, telif sayfası vb.: kasıtlı farklar içerir
        pairs.append((no, _en_body(chapter), _tr_body(text)))
    from lib import trap_check
    parts = [render(compare_book(pairs), len(pairs)), trap_check.render(trap_check.count(pairs))]
    return "\n\n".join(p for p in parts if p)
