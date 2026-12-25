"""
Özel adlar (çeviri ÖNCESİ).

candidate_names(kaynak_metin, hafıza):
   Bölümde geçen, sözlükte henüz OLMAYAN olası özel adları LLM'siz bulur (büyük harfli,
   metinde hiç küçük harfle geçmeyen, İngilizce sözlükte olmayan ya da cümle ortasında büyük
   harfle yazılan sözcükler) ve her birinin geçtiği ilk cümleyi verir. memory.learn_new_names
   yalnızca bu adayları modele sorar; aday yoksa hiç istek atılmaz.

build_protected_str(hafıza, ...):
   Modele "çevirme, olduğu gibi bırak" denecek adlar (bkz. protected_names).

NOT (Aralık 2026): Eskiden her bölümün başında metnin 16 bin karakterlik örneği modele "özel
isimleri listele" diye gönderiliyor (~4 bin token), bölüm sonunda da bilinen bütün sözlük
anahtarları + 6 bin karakterlik örnek "yeni adları bul" diye bir kez daha gidiyordu (~3 bin
token): bölüm başına ~7 bin token, knh-3'te çevirinin ~%25'i. İkisinin yerini
memory.learn_new_names aldı.
NOT (Ekim 2026): Eskiden burada çeviri SONRASI İngilizce kalıntı tarayan
fix_text/fix_paragraph/_build_whitelist da vardı; bunların yerini
review_fix.py aldı ve hiçbir yerden çağrılmıyorlardı, kaldırıldı.
"""
import re


def representative_sample(text: str, max_chars: int = 16000) -> str:
    """
    Metnin TAMAMINI göndermek yerine, baştan/ortadan/sondan temsili
    parçalar alarak yeterince kapsamlı ama sınırlı boyutlu bir örnek
    oluşturur (ilk hafıza çıkarımı, cilt özeti, ön tanıma kullanır).
    """
    if len(text) <= max_chars:
        return text
    part = max_chars // 3
    start = text[:part]
    mid_point = len(text) // 2
    middle = text[mid_point - part // 2: mid_point + part // 2]
    end = text[-part:]
    return f"{start}\n\n[...]\n\n{middle}\n\n[...]\n\n{end}"


_PROTECTED_PREFIX = "Aşağıdaki özel isim ve terimleri Türkçeye ÇEVİRME, olduğu gibi bırak: "
# Tek başına özel ad olmayan, çevrilmesi gereken unvan/akrabalık/yer sözcükleri: NER bunları
# çok sözcüklü adlardan ayıklayıp döndürse de "çevirme" listesine girmemeli.
_COMMON_WORDS = {
    "the", "and", "you", "his", "her", "she", "him", "they", "them", "this", "that", "with",
    "from", "lady", "ladies", "lord", "lords", "sir", "master", "mistress", "miss", "madam",
    "young", "old", "elder", "great", "grand", "little", "big", "new", "former", "late",
    "house", "palace", "pavilion", "office", "service", "court", "hall", "gate", "temple",
    "prince", "princess", "king", "queen", "emperor", "empress", "consort", "consorts",
    "dowager", "imperial", "royal", "minister", "vice", "doctor", "dr", "chief", "head",
    "captain", "general", "commander", "brother", "sister", "father", "mother", "son",
    "daughter", "uncle", "aunt", "grandfather", "grandmother", "village", "city", "capital",
    "quarter", "district", "province", "west", "east", "north", "south", "western", "eastern",
    "northern", "southern", "majesty", "highness", "eunuch", "eunuchs", "concubine",
}
_WORD = re.compile(r"[^\W\d_][\w’'.-]*")


def _translated_words(glossary: dict) -> set:
    """Sözlüğün ÇEVİRDİĞİ İngilizce sözcükler (küçük harf): bir anahtarın Türkçe karşılığında
    geçmeyen her sözcüğü. "Empress Dowager → Ana İmparatoriçe" → {"empress", "dowager"};
    "Consort Lishu → Lishu Hanım" → {"consort"} ("lishu" karşılıkta aynen geçtiği için ad)."""
    out = set()
    for en, tr in glossary.items():
        tr_cf = (tr or "").casefold()
        for w in _WORD.findall(en or ""):
            w_cf = w.casefold().strip(".’'")
            if w_cf and not re.search(r"(?<!\w)" + re.escape(w_cf) + r"(?!\w)", tr_cf):
                out.add(w_cf)
    return out


def protected_names(memory: dict, extra_entities: set = None, source_text: str = None) -> list:
    """Modele "çevirme, olduğu gibi bırak" denecek adlar.

    Yalnızca GERÇEK özel adlar korunur. Sözlükte Türkçe bir karşılığı olan ifade ya da sözcük
    ("Crystal Pavilion → Kristal Köşkü", "Empress", "Consort", "Lady", "Dowager"...) korunmaz:
    eskiden sözlüğün bütün anahtarları ve çok sözcüklü adların her sözcüğü bu listeye giriyordu,
    model aynı istekte hem "Crystal Pavilion'ı Kristal Köşkü diye çevir" hem "Crystal Pavilion'ı
    çevirme" talimatını alıyordu (unvanların İngilizce kalması ya da "Konsort Lishu" gibi yarım
    çevrilmesi buradan). source_text verilirse yalnızca o metinde geçen adlar döner."""
    chars = memory.get("characters") or {}
    terms = memory.get("terms") or {}
    glossary = {**terms, **chars}
    by_cf = {k.casefold(): v for k, v in glossary.items() if isinstance(k, str)}
    translated = _translated_words(glossary)

    def wanted(name: str, from_ner: bool = False) -> bool:
        cf = name.casefold().strip()
        if len(cf) < 2:
            return False
        if cf in by_cf:  # sözlükte: yalnızca karşılığı kendisiyse (Jinshi → Jinshi) korunur
            return (by_cf[cf] or "").casefold().strip() == cf
        words = [w.casefold().strip(".’'") for w in _WORD.findall(name)]
        if not words or any(w in translated or w in _COMMON_WORDS for w in words):
            return False
        # NER küçük harfle ve çok sözcüklü adları sözcük sözcük de döndürür ("dr. you" → "you"):
        # üç harfli ya da daha kısa tek sözcükler gerçek ad olsa bile sıradan sözcüklere çok
        # benzer, sözlükte kendi kaydı yoksa korunmaz.
        return not (from_ner and len(words) == 1 and len(cf) <= 3)

    candidates = set()
    for en, tr in glossary.items():
        if not isinstance(en, str):
            continue
        if wanted(en):
            candidates.add(en)
        # Unvanlı adın ad kısmı: "Consort Lishu → Lishu Hanım" → "Lishu"
        for w in _WORD.findall(en):
            w = w.strip(".’'")
            if (len(w) > 3 and w[:1].isupper() and w.casefold() not in translated
                    and w.casefold() not in _COMMON_WORDS):
                candidates.add(w)
    for e in extra_entities or ():
        if isinstance(e, str) and wanted(e, from_ner=True):
            candidates.add(e.strip())

    # Aynı adın büyük/küçük harf varyantlarından birini tut (NER küçük harf döndürür).
    best = {}
    for c in sorted(candidates):
        cf = c.casefold()
        if cf not in best or (c[:1].isupper() and not best[cf][:1].isupper()):
            best[cf] = c
    names = sorted(best.values(), key=str.casefold)
    if source_text is None:
        return names
    out = []
    for n in names:
        m = re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", source_text, flags=re.IGNORECASE)
        if m:  # metindeki yazılışıyla ("xiaomao" → "Xiaomao")
            out.append(m.group(0) if not n[:1].isupper() else n)
    return out


def build_protected_str(memory: dict, extra_entities: set = None, source_text: str = None) -> str:
    """
    Korunacak adları (bkz. protected_names) translate prompt'una eklenecek formata dönüştür.
    """
    names = protected_names(memory, extra_entities, source_text)
    if not names:
        return ""
    return _PROTECTED_PREFIX + ", ".join(names)


def parse_protected_str(protected_str: str) -> set:
    """Eski bölüm meta'larındaki protected_str'den ad listesini geri çıkarır (entities alanı
    eklenmeden önce kaydedilmiş, yarıda kalmış bölümler için)."""
    if not protected_str or ": " not in protected_str:
        return set()
    body = protected_str.split(": ", 1)[1]
    return {x.strip() for x in body.split(", ") if x.strip()}


# ── Yeni ad adayları (LLM'siz) ───────────────────────────────────────────────

_CAND_TOKEN = re.compile(r"[A-Za-z][A-Za-z’'-]*")
_LOWER_TOKEN = re.compile(r"(?<![\w’'])([a-z][a-z’'-]+)")
_SENTENCE_END = ".!?…\n"
MAX_CANDIDATES = 40
_CONTEXT_CHARS = 240


def _known_words(memory: dict) -> set:
    out = set()
    for section in ("characters", "terms"):
        for key in (memory.get(section) or {}):
            if isinstance(key, str):
                for w in _WORD.findall(key):
                    out.add(w.casefold().strip(".’'"))
    return out


def _stutter(word: str) -> bool:
    """Kekeleme ("Wh-What", "H-Hey"): son parçanın başı öncekilerle aynı."""
    parts = [p for p in word.split("-") if p]
    return len(parts) > 1 and all(parts[-1].casefold().startswith(p.casefold()) for p in parts[:-1])


def _english(word: str) -> bool:
    from . import dictionary
    if dictionary.is_english_word(word):
        return True
    return word[-1:] in "sS" and len(word) > 3 and dictionary.is_english_word(word[:-1])


def _sentence_at(text: str, pos: int) -> str:
    start = max(text.rfind(c, 0, pos) for c in _SENTENCE_END) + 1
    ends = [i for i in (text.find(c, pos) for c in _SENTENCE_END) if i != -1]
    end = min(ends) + 1 if ends else len(text)
    sentence = text[start:end]
    if len(sentence) > _CONTEXT_CHARS:
        lo = max(0, pos - start - _CONTEXT_CHARS // 2)
        sentence = sentence[lo:lo + _CONTEXT_CHARS]
    return " ".join(sentence.split())


def candidate_names(text: str, memory: dict, limit: int = MAX_CANDIDATES) -> dict:
    """Metinde geçen, sözlükte olmayan olası özel adlar → geçtiği ilk cümle (metindeki sırayla).

    Aday: büyük harfle başlayan, metinde hiç küçük harfle geçmeyen, sözlük anahtarlarında ve
    _COMMON_WORDS'te olmayan sözcük. İngilizce sözlükte olan sözcük (cümle başı "Frankly",
    "Meanwhile") ancak bir kez de cümle ortasında büyük harfle yazılmışsa ("... said Rose")
    sayılır. Kısaltma/iyelik ("I'm", "Jinshi's") ve kekeme yazımlar elenir; tireli adlar
    ("Lo-en") kalır. knh-3'ün 14-22. bölümlerinde bölüm başına 0-13 aday çıktı; 16 bin
    karakterlik örnekle eski NER'in yerine yalnızca bunların cümleleri gider."""
    text = text or ""
    lower = set(_LOWER_TOKEN.findall(text))
    known = _known_words(memory or {})
    mid, first = set(), {}
    for m in _CAND_TOKEN.finditer(text):
        word = m.group(0)
        if not word[:1].isupper():
            continue
        word = re.sub(r"[’']s$", "", word).strip("’'-")
        if len(word) < 3 or "’" in word or "'" in word or _stutter(word):
            continue
        i = m.start() - 1
        while i >= 0 and text[i] in " \t":
            i -= 1
        if i >= 0 and (text[i].isalpha() or text[i] in ",;:—–"):
            mid.add(word)
        first.setdefault(word, m.start())
    out = {}
    for word, pos in sorted(first.items(), key=lambda kv: kv[1]):
        cf = word.casefold()
        if word.lower() in lower or cf in known or cf in _COMMON_WORDS:
            continue
        if word not in mid and _english(word):
            continue
        out[word] = _sentence_at(text, pos)
        if len(out) >= limit:
            break
    return out
