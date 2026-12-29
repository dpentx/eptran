"""
Türkçe çeviride kalmış İngilizce kelimeleri tespit eder.

İki katmanlı kontrol:
  1. Heuristic — Türkçe ekler ve whitelist (hızlı ön filtre)
  2. Sözlük — kelime gerçekten İngilizce sözlükte var mı (kesin doğrulama)

Bir kelime ancak HER İKİ katmandan da "İngilizce" sinyali alırsa
sonuca dahil edilir. Bu, Türkçe kelimelerin (örn. "bir", "her", "geliyor")
yanlışlıkla İngilizce sanılmasını önler — çünkü onlar sözlük katmanında
elenir.
"""
import re

from . import dictionary

# Türkçe zamirler ve temel sözcüklerin TÜM çekimli halleri.
# "bana", "buna", "biri" gibi kelimeler kısa ve sözlükte (370k'lık
# devasa listede) tesadüfen İngilizce kelime olarak da geçebiliyor.
# Bu kelimeler o kadar temel ve sık kullanılır ki ek bazlı heuristic
# yetersiz kalıyor — kökü tanıyıp doğrudan whitelist'e alıyoruz.
_TR_PRONOUN_FORMS = {
    # ben
    'ben', 'beni', 'bana', 'bende', 'benden', 'benim', 'benimle',
    # sen
    'sen', 'seni', 'sana', 'sende', 'senden', 'senin', 'seninle',
    # o / bu / şu (işaret + 3. tekil)
    'o', 'onu', 'ona', 'onda', 'ondan', 'onun', 'onunla',
    'bu', 'bunu', 'buna', 'bunda', 'bundan', 'bunun', 'bununla',
    'şu', 'şunu', 'şuna', 'şunda', 'şundan', 'şunun',
    # biz
    'biz', 'bizi', 'bize', 'bizde', 'bizden', 'bizim', 'bizimle',
    # siz
    'siz', 'sizi', 'size', 'sizde', 'sizden', 'sizin', 'sizinle',
    # onlar / bunlar
    'onlar', 'onları', 'onlara', 'onlarda', 'onlardan', 'onların',
    'bunlar', 'bunları', 'bunlara', 'bunlarda', 'bunlardan', 'bunların',
    # biri / kimi / hiçbiri gibi belirsizlik zamirleri
    'biri', 'birine', 'birini', 'birinde', 'birinden', 'birinin',
    'kimi', 'kimine', 'kimini', 'herkes', 'herkese', 'herkesi',
    'hiçbiri', 'hepsi', 'hepsine', 'hepsini',
    # yana, yandan gibi yön sözcükleri
    'yan', 'yana', 'yanda', 'yandan', 'yanı', 'yanına', 'yanında',
}

# Türkçede yaygın kullanılan yabancı kökenli ama kabul görmüş kelimeler
_WHITELIST = {
    'olan', 'veya', 'için', 'gibi', 'bile', 'daha', 'kadar', 'beri',
    'önce', 'sonra', 'ancak', 'fakat', 'lakin', 'iken', 'yani', 'hatta',
    'zaten', 'artık', 'ise', 'ama', 'televizyon', 'telefon', 'internet',
    'bilgisayar', 'organizasyon', 'motivasyon', 'pozisyon', 'koleksiyon',
    'prodüksiyon', 'üniversite', 'enstitü', 'akademi',
    'hasta', 'can', 'son', 'baba', 'ana', 'kara', 'sol', 'sağ', 'al',
    'var', 'yok', 'çok', 'az', 'tam', 'düz', 'in', 'on', 'el', 'göz',
    'aptal', 'durum', 'renk', 'sarı',
} | _TR_PRONOUN_FORMS

# Türkçe çekim ekleri — bu eklerle biten Latin harfli kelimeler Türkçedir.
# Liste geniş tutuldu çünkü büyük İngilizce sözlük (370k kelime) çok
# büyük olduğu için kısa Türkçe kelimeler bile tesadüfen eşleşebiliyor
# (örn. "zaman", "kalan"). Ek kontrolü asıl güvenilir filtre.
_TR_SUFFIX_RE = re.compile(
    r'(ları|leri|ında|inde|dan|den|lar|ler|ını|ini|'
    r'ına|ine|nın|nin|nun|nün|daki|deki|taki|teki|'
    r'ydı|ydi|ydık|ydınız|ydılar|mış|miş|muş|müş|'
    r'yor|acak|ecek|malı|meli|dır|dir|dur|dür|'
    # Fiil çekimleri / ortaçlar
    r'an|en|arak|erek|ip|up|üp|ken|dıkça|dikçe|'
    r'madan|meden|asıya|esiye|'
    # İyelik + hal ekleri
    r'sı|si|su|sü|nı|ni|nu|nü|ya|ye|da|de|ta|te'
    r')$'
)

# Kesme işaretinden hemen sonra gelen parça Türkçe ektir (Hokuaren’dense, Gyoku-ou’nunkiler); İngilizce
# kelime sayılmaz. Açılış tırnağı ‘ ayrı karakter, ona bitişik kelime yine taranır.
_WORD_RE = re.compile(r"(?<![’'])\b[a-zA-Z]{5,}\b")

# "-ly" ile biten Latin harfli kelime Türkçede yok (Türkçe kelime "-ly" ile bitmez); sözlükte olmasa bile
# İngilizce kalıntıdır. knh-10'un ham çevirisinde üç kez "Aparently" (yanlış yazılmış "Apparently") vardı;
# yanlış yazıldığı için sözlükte bulunmuyor, hiçbir denetimden geçmiyordu. Yayımlanan ~5,9 MB'lık metinde
# bu biçimde tek kelime yok (yanlış alarm 0). Özel adlar (Emily, Italy) bayrağı çağıranın hafıza
# whitelist'inde elenir.
_LY_RE = re.compile(r'^[a-zA-Z]{4,}ly$')

# Tırnaklı bir Türkçe ifadeden hemen sonra parantez içinde verilen İngilizce özgün sözcük: bilerek
# bırakılmış açıklamadır (knh-10 Editörün Notları: “yarıda kesmek” (interrupted)). Kalıntı sayılmaz.
_GLOSS_RE = re.compile(r'([”"])\s*\([A-Za-z][A-Za-z \-\'’]*\)')


def _passes_heuristic(word_lower: str) -> bool:
    """İlk katman: Türkçe ek/whitelist kontrolünden GEÇMEYEN (yani şüpheli) kelime mi?"""
    if word_lower in _WHITELIST:
        return False
    if _TR_SUFFIX_RE.search(word_lower):
        return False
    return True


def find(paragraph: str) -> list:
    """
    Paragraftaki çevrilmemiş İngilizce kelimeleri döndür.
    Heuristic + sözlük kombinasyonu kullanılır — ikisi de onaylamazsa
    kelime sonuca dahil edilmez (yanlış pozitifi azaltır).
    """
    candidates = _WORD_RE.findall(_GLOSS_RE.sub(r'\1', paragraph))
    result = []
    for w in candidates:
        wl = w.lower()

        # Katman 1: heuristic ön filtre
        if not _passes_heuristic(wl):
            continue

        # Katman 2: sözlük doğrulaması (ya da sözlüğe girmeyen "-ly" biçimi, yukarıdaki nota bakın)
        if dictionary.is_english_word(wl) or _LY_RE.match(w):
            result.append(w)

    return result
