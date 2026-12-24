"""
Named Entity Recognition (çeviri ÖNCESİ).

extract_from_source(kaynak_metin):
   Kaynak (İngilizce) metinden özel isimleri çıkarır. Bölüm başına 1 LLM
   çağrısı. Sonuç hafızaya eklenir ve translate prompt'una "şu kelimeleri
   çevirme" olarak geçilir (bkz. build_protected_str).

NOT (Ekim 2026): Eskiden burada çeviri SONRASI İngilizce kalıntı tarayan
fix_text/fix_paragraph/_build_whitelist da vardı; bunların yerini
review_fix.py aldı ve hiçbir yerden çağrılmıyorlardı, kaldırıldı.
"""
import re
import time

from . import groq_client as gc

# ── Kaynak metin NER (çeviri öncesi) ─────────────────────────────────────────

_SOURCE_NER_SYSTEM = (
    "Sana verilen İngilizce metindeki özel isimleri listele: "
    "kişi adları, yer adları, kurum/organizasyon adları, kitap/eser adları, "
    "unvanlar, takma adlar. "
    "Her ismi yeni satıra yaz. Sadece listeyi döndür, açıklama ekleme. "
    "Eğer özel isim yoksa boş satır döndür."
)


def representative_sample(text: str, max_chars: int = 16000) -> str:
    """
    Metnin TAMAMINI göndermek yerine, baştan/ortadan/sondan temsili
    parçalar alarak yeterince kapsamlı ama sınırlı boyutlu bir örnek
    oluşturur.

    ÖNEMLİ (Temmuz 2026): Eskiden burada sadece ilk N karakter alınıyordu
    ("ilk 6000 karakter yeterli, önemli isimler erken geçer" varsayımıyla)
    — bu, tek chunk'lık kısa bölümlerde doğruydu ama artık bölümler
    4-5k kelimelik parçalara ayrılıp uzun bölümler 5-6 parçaya kadar
    çıkabiliyor (25-30k+ karakter). Sadece başı taramak, bölümün
    ortasında ya da sonunda tanıtılan bir karakteri/terimi tamamen
    kaçırıyordu. reasoning_effort=low ile token bütçesi rahatladığı için
    artık baş+orta+son örneklemeyi karşılayabiliyoruz.
    """
    if len(text) <= max_chars:
        return text
    part = max_chars // 3
    start = text[:part]
    mid_point = len(text) // 2
    middle = text[mid_point - part // 2: mid_point + part // 2]
    end = text[-part:]
    return f"{start}\n\n[...]\n\n{middle}\n\n[...]\n\n{end}"


def extract_from_source(source_text: str, clients: list, key_index: list) -> set:
    """
    Kaynak (İngilizce) metinden özel isimleri çıkar.
    Bölüm başına 1 kez çağrılır, hafızaya eklenir.
    Küçük harf set döner.
    """
    sample = representative_sample(source_text)
    # Yanıt bir ad listesi (birkaç yüz token): model takılırsa kayıp bu küçük payla sınırlı kalır;
    # sığmazsa gc.call tam payla bir kez daha dener.
    result = gc.call(clients, key_index, _SOURCE_NER_SYSTEM, sample, temperature=0.1, max_out=1024)
    time.sleep(1)

    entities = set()
    for line in (result or "").splitlines():
        name = line.strip().strip('-').strip('•').strip()
        if not name:
            continue
        entities.add(name.lower())
        # Çok kelimeli isimlerin her kelimesini de ekle
        for word in name.split():
            if len(word) > 2:
                entities.add(word.lower())
    return entities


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
