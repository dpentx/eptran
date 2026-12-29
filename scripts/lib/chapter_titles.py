"""
Bölüm başlıklarını TEK bir şablona oturtur.

Şablon:   "Bölüm N: Başlık"   (başlık yoksa sadece "Bölüm N")
Özel:     Prolog, Epilog, Ara Bölüm, Sonsöz, Önsöz  ("Prolog: Başlık" gibi)

NEDEN (Ekim 2026, kullanıcı geri bildirimi): Model, bölüm başlığını çevirirken
bazen "Bölüm 12: ...", bazen "Chapter 12: ..." yazıyordu; ayrıca ayraç ve
büyük/küçük harf da değişiyordu. Bunu prompt'la değil, KODLA çözüyoruz —
model ne yazarsa yazsın çıktı hep aynı biçimde olur.

Dosya biçimi DEĞİŞMİYOR: "# <kaynak başlık>\\n\\n<Türkçe başlık>\\n\\n<gövde>".
Sadece ikinci paragraf (Türkçe başlık) normalleştirilir; ilk satır kaynağın
orijinal başlığı olarak kalır (pr_check/qa_audit boilerplate kontrolü ona bakıyor).
"""
import re

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
         "seventy": 70, "eighty": 80, "ninety": 90}

# "Chapter Twenty-One" -> 21 (İngilizce sayı sözcükleri, 0-99)
_NUM_WORD = (
    r"(?:(?:" + "|".join(_TENS) + r")(?:[-\s](?:" + "|".join(_UNITS) + r"))?"
    r"|" + "|".join(sorted(_UNITS, key=len, reverse=True)) + r")"
)
_NUM = rf"(?P<num>\d+|{_NUM_WORD})"
_SEP = r"\s*[:：\-–—.]?\s*"

_NUMBERED = re.compile(
    rf"^\s*(?:chapter|bölüm)\s+{_NUM}\b{_SEP}(?P<sub>.*)$", re.IGNORECASE
)

# Türkçe numara biçimi: "7. Bölüm: X", "Yedinci Bölüm: X". Model başlığı Türkçe kurala göre yazınca
# eskiden tanınmıyor, kaynaktan türetilen başlık başa ekleniyor, modelin satırı gövdede kalıyordu.
_ORD_WORDS = {"birinci": 1, "ikinci": 2, "üçüncü": 3, "dördüncü": 4, "beşinci": 5, "altıncı": 6,
              "yedinci": 7, "sekizinci": 8, "dokuzuncu": 9, "onuncu": 10}
# Ayraç (":" vb.) ya da satır sonu ŞART: "İkinci bölüm başladığında..." gibi bir gövde cümlesi
# başlık sanılmasın.
_NUMBERED_TR = re.compile(
    r"^\s*(?:(?P<d>\d+)\s*\.|(?P<w>" + "|".join(_ORD_WORDS) + r"))\s*bölüm\b"
    r"(?:\s*[:：\-–—.]\s*(?P<sub>.*?)|\s*)$",
    re.IGNORECASE)

# (regex, Türkçe karşılık)
_SPECIAL = [
    (re.compile(rf"^\s*(?:prologue|prolog)\b{_SEP}(?P<sub>.*)$", re.IGNORECASE), "Prolog"),
    (re.compile(rf"^\s*(?:epilogue|epilog)\b{_SEP}(?P<sub>.*)$", re.IGNORECASE), "Epilog"),
    (re.compile(rf"^\s*(?:interlude|ara\s+bölüm)\b{_SEP}(?P<sub>.*)$", re.IGNORECASE), "Ara Bölüm"),
    (re.compile(rf"^\s*(?:afterword|son\s*söz)\b{_SEP}(?P<sub>.*)$", re.IGNORECASE), "Sonsöz"),
    (re.compile(rf"^\s*(?:foreword|preface|ön\s*söz)\b{_SEP}(?P<sub>.*)$", re.IGNORECASE), "Önsöz"),
]


# ÖN/ARKA SAYFA BAŞLIKLARI (numarasız, hikâye dışı): kaynak başlığı bunlardan biriyse Türkçe
# karşılığı KODLA belirlenir; modelin ilk satırı başlık sayılmaz (knh-11: "Translator's Notes"
# için modelin ürettiği ilk satır alt başlıktı ("Şogi'yi Gösterin!") ve ünlemle bittiği için
# başlık sayılmayıp İngilizce kaynak başlığı epub'a gitti; "Copyright" için de alt satır
# ("Eczacının Günlükleri: Cilt 11") başlık sanıldı). Sıra önemli: ilk eşleşen kazanır.
_GENERIC = [
    (re.compile(r"^\s*character\s+profiles?\b", re.IGNORECASE), "Karakter Tanımları"),
    (re.compile(r"^\s*cast\s+of\s+characters\b", re.IGNORECASE), "Karakterler"),
    (re.compile(r"^\s*copyright\b", re.IGNORECASE), "Telif Hakkı"),
    # knh-02: "Bonus Translator’s Notes" eşleşmiyordu (desen "translator" ile başlıyordu); başlık
    # modelin satırından ("Bonus Çevirmen Notları") geliyor, kalıntı denetimi de sayfayı hikâye sanıyordu.
    # "Bonus" önekli sayfalar (knh-1: "Bonus: Translator’s Notes") da öteki ciltlerle aynı başlığı alır:
    # serinin bütün ciltlerinde içindekiler satırı tek biçimde "Çevirmen Notları".
    (re.compile(r"^\s*bonus\b[\s:–—-]*translator[’']?s?[’']?\s+notes?\b", re.IGNORECASE), "Çevirmen Notları"),
    (re.compile(r"^\s*translator[’']?s?[’']?\s+notes?\b", re.IGNORECASE), "Çevirmen Notları"),
    (re.compile(r"^\s*editor[’']?s?[’']?\s+notes?\b", re.IGNORECASE), "Editörün Notları"),
    (re.compile(r"^\s*(?:table\s+of\s+)?contents\b", re.IGNORECASE), "İçindekiler"),
    (re.compile(r"^\s*introduction\b", re.IGNORECASE), "Giriş"),
    (re.compile(r"^\s*dedication\b", re.IGNORECASE), "İthaf"),
    (re.compile(r"^\s*acknowledge?ments?\b", re.IGNORECASE), "Teşekkürler"),
    (re.compile(r"^\s*about\s+the\s+author\b", re.IGNORECASE), "Yazar Hakkında"),
    (re.compile(r"^\s*title\s+page\b", re.IGNORECASE), "Başlık Sayfası"),
    (re.compile(r"^\s*maps?\b", re.IGNORECASE), "Harita"),
    (re.compile(r"^\s*glossary\b", re.IGNORECASE), "Sözlük"),
    (re.compile(r"^\s*appendix\b", re.IGNORECASE), "Ek"),
    (re.compile(r"^\s*credits\b", re.IGNORECASE), "Emeği Geçenler"),
]

# Modelin bu sayfalar için yazabileceği Türkçe başlık biçimleri (ilk satır bunlardan biriyse
# o satır başlık satırıdır ve gövdeden çıkarılır). Ayrıca satır sözlük başlığıyla BAŞLIYORSA
# (örn. "Çevirmen Notları – Eczacının Günlükleri 11. Cilt") da başlık sayılır.
_GENERIC_ALIASES = {
    "Karakter Tanımları": ["Karakter Profilleri", "Karakterler", "Karakter Tanıtımları"],
    "Telif Hakkı": ["Telif Hakları", "Telif", "Telif Hakkı Bilgisi"],
    "Çevirmen Notları": ["Çevirmenin Notları", "Çevirmen Notu", "Çevirmenin Notu", "Ek Çevirmen Notları",
                         "Bonus Çevirmen Notları", "Bonus: Çevirmen Notları", "Çevirmenin Ek Notları",
                         "Ek Çevirmen Notu"],
    "Editörün Notları": ["Editör Notları", "Editörün Notu"],
    "İçindekiler": ["İçerik", "Fihrist"],
    "Giriş": ["Tanıtım", "Önsöz"],
    "Teşekkürler": ["Teşekkür", "Minnettarlık"],
    "Yazar Hakkında": ["Yazar Üzerine", "Yazarın Hakkında"],
}


def _norm(s: str) -> str:
    return re.sub(r"\W+", "", (s or "").lower())


def generic_title(source_title: str):
    """Kaynak başlığı bilinen bir ön/arka sayfa başlığıysa Türkçe karşılığını, yoksa None döner."""
    line = (source_title or "").strip().lstrip("#").strip()
    # "Bonus" öneki her ön/arka sayfada olabilir (knh-10: "Bonus Editor’s Notes" tanınmıyordu).
    line = re.sub(r"^bonus\b[\s:–—-]*", "", line, flags=re.IGNORECASE)
    if not line:
        return None
    for rx, tr in _GENERIC:
        if rx.match(line):
            return tr
    return None


# Öykü dünyasına ait ad taşımayan ön/arka sayfalar. Buradaki büyük harfli sözcükler (çevirmen,
# editör ve yayınevi adları; çevirmen notlarındaki "God", "Bible", "Egypt", "European") hafızaya
# ad diye giriyor, hafiza.json'la sonraki ciltlere de taşınıyordu (knh-7: "God" -> "Tanrı",
# "European" -> "Avrupalı"; knh-6'dan beri "Kevin", "Sasha"). Karakter, harita ve sözlük
# sayfaları bilerek dışarıda: oradaki adlar öykünün kendisi.
_NO_NAME_LEARNING = {"Telif Hakkı", "Çevirmen Notları", "Editörün Notları", "İçindekiler",
                     "Teşekkürler", "Yazar Hakkında", "Başlık Sayfası", "Emeği Geçenler", "İthaf"}


def learns_names(source_title: str) -> bool:
    """Bu bölümde yeni ad taraması yapılmalı mı? Hikâye bölümlerinde evet, yukarıdaki ön/arka
    sayfalarda hayır."""
    return generic_title(source_title) not in _NO_NAME_LEARNING


def is_generic_title_line(tr_title: str, line: str) -> bool:
    """Modelin ilk satırı bu sayfanın başlık satırı mı? (alias ya da başlıkla başlayan kısa satır)"""
    n = _norm(line)
    if not n or len(line.strip()) >= 120:
        return False
    names = [tr_title] + _GENERIC_ALIASES.get(tr_title, [])
    return any(n == _norm(x) or n.startswith(_norm(x)) for x in names)


def _to_int(num: str):
    num = num.lower()
    if num.isdigit():
        return int(num)
    parts = re.split(r"[-\s]+", num)
    if len(parts) == 1:
        return _TENS.get(parts[0], _UNITS.get(parts[0]))
    if len(parts) == 2 and parts[0] in _TENS and parts[1] in _UNITS:
        return _TENS[parts[0]] + _UNITS[parts[1]]
    return None


def _clean_sub(sub: str) -> str:
    sub = sub.strip().strip("*_").strip()
    # Başlığı saran tırnaklar / baştaki ayraç artıkları
    sub = re.sub(r'^[\s:：\-–—.]+', '', sub)
    if len(sub) >= 2 and sub[0] in "\"'“”‘’" and sub[-1] in "\"'“”‘’":
        sub = sub[1:-1].strip()
    return sub


def parse(line: str):
    """
    Bir başlık satırını ayrıştırır. Döner: (kind, number, subtitle) ya da None.
      kind: "chapter" | "Prolog" | "Epilog" | "Ara Bölüm" | "Sonsöz" | "Önsöz"
    Başlık kalıbına uymayan her şey için None (örn. normal bir cümle).
    """
    if not line:
        return None
    line = line.strip().lstrip("#").strip()
    m = _NUMBERED.match(line)
    if m:
        n = _to_int(m.group("num"))
        if n is not None:
            return ("chapter", n, _clean_sub(m.group("sub")))
    m = _NUMBERED_TR.match(line)
    if m:
        w = (m.group("w") or "").lower().replace("i̇", "i")
        n = int(m.group("d")) if m.group("d") else _ORD_WORDS.get(w)
        if n is not None:
            return ("chapter", n, _clean_sub(m.group("sub") or ""))
    for rx, tr in _SPECIAL:
        m = rx.match(line)
        if m:
            return (tr, None, _clean_sub(m.group("sub")))
    return None


def render(kind: str, number, subtitle: str) -> str:
    head = f"Bölüm {number}" if kind == "chapter" else kind
    return f"{head}: {subtitle}" if subtitle else head


def normalize_title(line: str, source_title: str = "", known: dict = None) -> str:
    """
    Tek bir başlık satırını şablona çevirir. Başlık kalıbına uymuyorsa
    (ör. "* * *", "Çevirmen Notları") satırı DOKUNMADAN geri döner.

    source_title verilirse ve numara taşıyorsa, numara ONDAN alınır —
    model numarayı yanlış yazmış olsa bile kaynak doğru kabul edilir.
    """
    p = parse(line)
    if p is None:
        return line.strip()
    kind, number, sub = p
    sp = parse(source_title) if source_title else None
    if sp:
        # Tür de numara gibi KAYNAKTAN gelir (knh-6, knh-7: "Prologue" için model "Önsöz" yazdı).
        kind, number = sp[0], sp[1]
    if _is_kind_only(sub):
        # "Epilog: Epilog", "Prolog: Önsöz": alt başlık yalnızca tür adını tekrarlıyor (knh-6).
        sub = ""
    if sp and sub:
        sub = fix_part_marker(sub, sp[2], known)
    return render(kind, number, sub)


def _is_kind_only(sub: str) -> bool:
    """Alt başlık tek başına bir tür adı mı ("Epilog", "Önsöz", "Bölüm 3")?"""
    q = parse(sub) if sub else None
    return q is not None and not q[2]


# ---------------------------------------------------------------------------
# Çok parçalı bölümler: "The Bandit Village (Part Two)". Model parça işaretini her seferinde
# başka yazıyordu ("(İkinci Bölüm)", "(Birinci Kısım)", "(Bölüm Bir)") ve aynı başlığın
# parçalarını farklı çeviriyordu (knh-12: "Haydut Köyü" / "Bantı Köyü"). Parça işareti KODLA
# "(Birinci Kısım)" biçimine getirilir; known verilirse ilk parçanın Türkçe başlığı sonraki
# parçalarda da kullanılır.
# ---------------------------------------------------------------------------
_ORDINAL_TR = {1: "Birinci", 2: "İkinci", 3: "Üçüncü", 4: "Dördüncü", 5: "Beşinci",
               6: "Altıncı", 7: "Yedinci", 8: "Sekizinci", 9: "Dokuzuncu", 10: "Onuncu"}
_CARDINAL_TR = {"bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "altı": 6, "yedi": 7,
                "sekiz": 8, "dokuz": 9, "on": 10}
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}
_PART_EN = re.compile(r"[\s,:;–—-]*[(\[]?\s*\bpart\s+(?P<n>[a-z]+(?:-[a-z]+)?|\d+)\s*[)\]]?\s*$",
                      re.IGNORECASE)
_TR_WORD = "(?:" + "|".join(list(_ORDINAL_TR.values()) + [w.capitalize() for w in _ORDINAL_TR.values()]
                             + [w.lower() for w in _ORDINAL_TR.values()]) + ")"
_TR_CARD = "(?:Bir|İki|Üç|Dört|Beş|Altı|Yedi|Sekiz|Dokuz|On|bir|iki|üç|dört|beş|altı|yedi|sekiz|dokuz|on)"
_PART_NOUN = "(?:Bölüm|Kısım|Parça|bölüm|kısım|parça)"
_PART_TR = re.compile(
    r"[\s,:;–—-]*[(\[]?\s*(?:"
    rf"(?P<w>{_TR_WORD})\s+{_PART_NOUN}"            # (İkinci Bölüm) / (Birinci Kısım)
    rf"|{_PART_NOUN}\s+(?P<c>{_TR_CARD}|\d+)"       # (Bölüm Bir) / (Kısım 2)
    rf"|(?P<d>\d+)\.\s*{_PART_NOUN}"               # (2. Bölüm)
    r")\s*[)\]]?\s*$")


def _part_number_en(word: str):
    w = word.lower()
    if w in _ROMAN:
        return _ROMAN[w]
    return _to_int(w)


def split_part_en(sub: str):
    """"The Bandit Village (Part Two)" -> ("The Bandit Village", 2); parça yoksa (sub, None)."""
    m = _PART_EN.search(sub or "")
    if not m:
        return sub, None
    n = _part_number_en(m.group("n"))
    if not n:
        return sub, None
    return sub[:m.start()].strip(), n


def split_part_tr(sub: str):
    """"Haydut Köyü (İkinci Bölüm)" -> ("Haydut Köyü", 2); parça işareti yoksa (sub, None)."""
    m = _PART_TR.search(sub or "")
    if not m:
        return sub, None
    n = None
    if m.group("w"):
        word = m.group("w")
        n = next((k for k, v in _ORDINAL_TR.items() if v.lower() == word.lower()
                  or v == word), None)
    elif m.group("c"):
        c = m.group("c")
        n = int(c) if c.isdigit() else _CARDINAL_TR.get(c.lower().replace("i̇", "i"))
        if n is None and c[:1] == "İ":
            n = _CARDINAL_TR.get("i" + c[1:].lower())
    elif m.group("d"):
        n = int(m.group("d"))
    return sub[:m.start()].strip(), n


def fix_part_marker(tr_sub: str, src_sub: str, known: dict = None) -> str:
    """Kaynak alt başlık "(Part N)" taşıyorsa Türkçesini "<başlık> (N'inci Kısım)" yapar.

    known: {ingilizce_başlık_küçük_harf: türkçe_başlık}. Verilirse ilk görülen parçanın Türkçe
    başlığı kaydedilir ve sonraki parçalarda aynısı kullanılır (aynı kitap içinde).
    """
    base_en, n = split_part_en(src_sub or "")
    if n is None or not tr_sub:
        return tr_sub
    base_tr, _ = split_part_tr(tr_sub)
    if known is not None and base_en:
        key = base_en.strip().lower()
        if known.get(key):
            base_tr = known[key]
        elif base_tr:
            known[key] = base_tr
    ordinal = _ORDINAL_TR.get(n, f"{n}.")
    return f"{base_tr} ({ordinal} Kısım)" if base_tr else f"{ordinal} Kısım"


def known_subtitles(pairs) -> dict:
    """[(kaynak_başlık, türkçe_başlık)] -> fix_part_marker'ın "known" sözlüğü.

    Yayımlanmış çok parçalı bölümlerin ("(Part N)") Türkçe başlıklarından kurulur: tek bir parça
    yeniden çevrildiğinde (retranslate.py) başlığı öteki parçalarla aynı kalır (knh-12'de aynı
    bölümün parçaları "Haydut Köyü" / "Bantı Köyü" diye ayrışmıştı). İlk görülen parça kazanır.
    """
    known = {}
    for src, tr in pairs:
        sp, tp = parse(src or ""), parse(tr or "")
        if not sp or not tp or not sp[2] or not tp[2]:
            continue
        base_en, n = split_part_en(sp[2])
        if n is None or not base_en:
            continue
        base_tr, _ = split_part_tr(tp[2])
        if base_tr:
            known.setdefault(base_en.strip().lower(), base_tr)
    return known


def _safe_translate(translate_fn, subtitle: str) -> str:
    """Alt başlığı çevirir; herhangi bir hata/saçma çıktıda "" döner (güvenli)."""
    if not translate_fn or not subtitle:
        return ""
    try:
        out = translate_fn(subtitle) or ""
    except Exception:
        return ""
    out = out.strip().splitlines()[0].strip() if out.strip() else ""
    out = _clean_sub(out.rstrip(".").strip())
    if not out or len(out) > max(60, 3 * len(subtitle)):
        return ""
    return out


def _looks_like_bare_title(line: str) -> bool:
    """Kısa, harf içeren ve cümle gibi bitmeyen satır (ör. "Sonbahar")."""
    line = line.strip()
    return (0 < len(line) <= 60 and any(c.isalpha() for c in line)
            and not line.endswith((".", "!", "?", "…", ",", ";", ":", "”", "\""))
            and line[0] not in "\"“‘'")


def enforce_title_line(source_title: str, translation: str, translate_fn=None, known: dict = None):
    """
    Çevrilmiş metnin ilk satırını (modelin yazdığı başlığı) şablona oturtur.
    Döner: (yeni_metin, uyarı_ya_da_None).

      - İlk satır başlık kalıbına uyuyorsa: şablona çevrilir.
      - Model başlığı HİÇ yazmamışsa (gerçek veride sık: knh-15'te 24
        bölümün 7'si) ve kaynak başlığı bölüm/prolog vb. ise, kaynaktan
        türetilen başlık BAŞA EKLENİR. Alt başlık translate_fn ile çevrilir
        (verilmediyse ya da başarısız olursa sadece "Bölüm N").
      - Numarasız özel bölümlerde (Epilogue → "Sonbahar") kısa, başlık-gibi
        ilk satır alt başlık sayılır: "Epilog: Sonbahar".
      - Kaynak başlığı da kalıba uymuyorsa (ör. "* * *"): metne dokunulmaz.
      - Çok parçalı bölümlerde parça işareti "(İkinci Kısım)" biçimine getirilir; known
        (kitabın hafızasındaki alt_basliklar) verilirse parçaların başlığı da eşitlenir.
    """
    text = translation.lstrip("\n")
    first, _, rest = text.partition("\n")
    rest = rest.lstrip("\n")

    # Ön/arka sayfa (Copyright, Translator's Notes...): başlık sözlükten gelir; modelin ilk satırı
    # başlıksa onunla değiştirilir, değilse (alt başlık/gövde) olduğu gibi gövdede kalır.
    gen = generic_title(source_title)
    if gen:
        if is_generic_title_line(gen, first):
            return gen + ("\n\n" + rest if rest else ""), None
        return gen + "\n\n" + text, None

    sp = parse(source_title) if source_title else None

    if parse(first) is not None:
        return normalize_title(first, source_title, known) + ("\n\n" + rest if rest else ""), None

    if sp is None:
        return translation, None

    kind, number, src_sub = sp

    # Kısa, başlık gibi ilk satır yalnızca KAYNAKTA alt başlık varsa alt başlık sayılır. Kaynak
    # "Epilogue" iken "Bir yıl sonra" gibi bir gövde satırı başlığa taşınıp gövdeden düşüyordu.
    if kind != "chapter" and src_sub and _looks_like_bare_title(first):
        return render(kind, number, fix_part_marker(first.strip(), src_sub, known)) + ("\n\n" + rest if rest else ""), None

    tr_sub = _safe_translate(translate_fn, src_sub)
    tr_sub = fix_part_marker(tr_sub, src_sub, known) if tr_sub else tr_sub
    derived = render(kind, number, tr_sub)
    warn = (f"model başlık satırını atlamış, '{derived}' eklendi "
            f"(kaynak: {source_title!r})")
    return derived + "\n\n" + text, warn


if __name__ == "__main__":
    cases = [
        ("Chapter 12: The Selection Exam", "Bölüm 12: The Selection Exam"),
        ("BÖLÜM 3 - Seçme Sınavı", "Bölüm 3: Seçme Sınavı"),
        ("Bölüm 7", "Bölüm 7"),
        ("chapter twenty-one: Kış", "Bölüm 21: Kış"),
        ("Chapter 5. Ay Işığı", "Bölüm 5: Ay Işığı"),
        ("Bölüm 9: “Gece Yarısı”", "Bölüm 9: Gece Yarısı"),
        ("Prologue", "Prolog"),
        ("Epilogue: After", "Epilog: After"),
        ("Interlude: Ay", "Ara Bölüm: Ay"),
        ("Ara Bölüm", "Ara Bölüm"),
        ("Afterword", "Sonsöz"),
        ("* * *", "* * *"),
        ("Çevirmen Notları", "Çevirmen Notları"),
        ("Chapter Notes on a Scandal", "Chapter Notes on a Scandal"),  # sayı yok -> dokunma
        ("Bölüm sonu geldi.", "Bölüm sonu geldi."),
    ]
    for src, want in cases:
        got = normalize_title(src)
        assert got == want, (src, got, want)
    # numara kaynaktan gelir
    assert normalize_title("Bölüm 13: X", "Chapter 12: Y") == "Bölüm 12: X"
    # başlık satırı atlanmışsa eklenir
    out, w = enforce_title_line("Chapter 4: The Fox", "Vurucu güneş...\n\nİkinci paragraf")
    assert out.startswith("Bölüm 4\n\nVurucu") and w, (out, w)
    # eksik başlık + alt başlık çevirisi
    out, w = enforce_title_line("Chapter 4: The Fox", "Vurucu güneş...", translate_fn=lambda s: '"Tilki".')
    assert out == "Bölüm 4: Tilki\n\nVurucu güneş...", out
    # çeviri fonksiyonu patlarsa / saçmalarsa güvenli geri dönüş
    def boom(_): raise RuntimeError("rate limit")
    out, w = enforce_title_line("Chapter 4: The Fox", "Metin.", translate_fn=boom)
    assert out == "Bölüm 4\n\nMetin.", out
    out, w = enforce_title_line("Chapter 4: The Fox", "Metin.", translate_fn=lambda s: "x " * 80)
    assert out == "Bölüm 4\n\nMetin.", out
    # numarasız özel bölüm: kısa başlık-gibi ilk satır alt başlık olur
    out, w = enforce_title_line("Epilogue: Autumn", "Sonbahar\n\nYapraklar döküldü.")
    assert out == "Epilog: Sonbahar\n\nYapraklar döküldü." and w is None, out
    # kaynakta alt başlık yoksa kısa gövde satırı başlığa taşınmaz
    out, w = enforce_title_line("Epilogue", "Bir yıl sonra\n\nMaomao uyandı.")
    assert out == "Epilog\n\nBir yıl sonra\n\nMaomao uyandı." and w, out
    # tür kaynaktan gelir, türü tekrarlayan alt başlık atılır (knh-6, knh-7)
    assert enforce_title_line("Prologue", "Önsöz\n\nMetin.")[0] == "Prolog\n\nMetin."
    assert enforce_title_line("Epilogue", "Epilog: Epilog\n\nMetin.")[0] == "Epilog\n\nMetin."
    assert enforce_title_line("Epilogue", "Son Söz\n\nMetin.")[0] == "Epilog\n\nMetin."
    assert enforce_title_line("Chapter 7: The Fox", "7. Bölüm: Tilki\n\nMetin.")[0] == "Bölüm 7: Tilki\n\nMetin."
    assert enforce_title_line("Chapter 7: The Fox", "Yedinci Bölüm: Tilki\n\nMetin.")[0] == "Bölüm 7: Tilki\n\nMetin."
    assert generic_title("Bonus Editor’s Notes") == "Editörün Notları"
    assert parse("İkinci bölüm başladığında Maomao uyudu.") is None
    assert parse("7. Bölüm") == ("chapter", 7, "") and parse("Onuncu Bölüm – Kış") == ("chapter", 10, "Kış")
    k = known_subtitles([("Chapter 19: The Bandit Village (Part One)", "Bölüm 19: Haydut Köyü (Birinci Kısım)"),
                         ("Chapter 20: The Bandit Village (Part Two)", "Bölüm 20: Bantı Köyü (İkinci Kısım)")])
    assert k == {"the bandit village": "Haydut Köyü"}, k
    # ...ama normal bir cümle başlık sanılmaz
    out, w = enforce_title_line("Epilogue", "Yapraklar döküldü.\n\nSonra.")
    assert out.startswith("Epilog\n\nYapraklar") and w, out
    out, w = enforce_title_line("Chapter 4: The Fox", "Chapter 4: Tilki\n\nMetin")
    assert out == "Bölüm 4: Tilki\n\nMetin" and w is None, out
    out, w = enforce_title_line("* * *", "Metin burada.")
    assert out == "Metin burada." and w is None
    # ön/arka sayfa: başlık sözlükten gelir, modelin alt başlığı gövdede kalır (knh-11)
    out, w = enforce_title_line("Copyright", "Eczacının Günlükleri: Cilt 11\n\nYazan: X")
    assert out == "Telif Hakkı\n\nEczacının Günlükleri: Cilt 11\n\nYazan: X" and w is None, out
    out, w = enforce_title_line("Translator’s Notes – Vol. 11", "Şogi’yi Gösterin!\n\nMerhaba.")
    assert out == "Çevirmen Notları\n\nŞogi’yi Gösterin!\n\nMerhaba.", out
    # model başlığı zaten doğru yazdıysa tekrarlanmaz
    out, w = enforce_title_line("Character Profiles", "Karakter Tanımları\n\nMaomao")
    assert out == "Karakter Tanımları\n\nMaomao", out
    assert generic_title("Chapter 4: The Fox") is None and generic_title("Prologue") is None
    assert not learns_names("Bonus Translator’s Notes") and not learns_names("Copyright")
    assert learns_names("Character Profiles") and learns_names("Chapter 4: The Fox") and learns_names("")
    print("chapter_titles: tüm testler geçti")
