"""
Unicode script karışımlarını temizler.
Örn: 'unutسام' → 'unut' (Arapça kısım çıkarılır)
"""
import unicodedata


def _script(ch: str) -> str:
    try:
        name = unicodedata.name(ch, '')
        if 'LATIN' in name:    return 'latin'
        if 'ARABIC' in name:   return 'arabic'
        if 'CYRILLIC' in name: return 'cyrillic'
        if 'GREEK' in name:    return 'greek'
        if 'CJK' in name or 'HIRAGANA' in name or 'KATAKANA' in name:
            return 'cjk'
        return 'other'
    except Exception:
        return 'other'


def non_latin_letters(text: str) -> set:
    """Metindeki Latin olmayan harfler. Kaynakta (İngilizce bölümde) geçen bu karakterler çeviride
    kalmalıdır; temizlik ve yabancı kelime denetimi onlara dokunmaz (bkz. clean, find_foreign_words)."""
    return {ch for ch in (text or "") if ch.isalpha() and _script(ch) != 'latin'}


def clean(text: str, keep=None) -> str:
    """
    Kelime içi script karışımlarını tespit et, Latin olmayan kısımları at.
    Tamamen yabancı script olan bozuk kelimeler sessizce atlanır.

    keep: korunacak karakterler (genelde non_latin_letters(kaynak_metin)). knh-9'da kaynaktaki
    kitap kodu "二—1—I." karışık belirteç sayılıp "—1—I." diye kırpılmıştı.
    """
    words = text.split(' ')
    result = []
    for word in words:
        if len(word) < 2:
            result.append(word)
            continue

        scripts = {_script(ch) for ch in word if ch.isalpha()}
        if len(scripts) <= 1:
            result.append(word)
            continue

        # Mixed script: latin olmayan alfabetik karakterleri at (kaynakta geçenler hariç)
        latin_only = ''.join(
            ch for ch in word
            if not ch.isalpha() or _script(ch) == 'latin' or (keep and ch in keep)
        )
        if latin_only == word:
            result.append(word)
            continue
        if latin_only.strip():
            result.append(latin_only)
            print(f"    unicode temizlendi: '{word}' → '{latin_only}'")
        # Hiç Latin yoksa kelimeyi tamamen atla

    return ' '.join(result)


def find_foreign_words(text: str, allowed=None) -> list:
    """
    Tamamen Latin olmayan script'ten oluşan TAM kelimeleri tespit et
    (örn. cümle ortasına sızmış ayrı bir Arapça/Kiril/Yunan kelimesi).
    unicode_cleaner.clean() kelime İÇİ karışımı temizler, bu fonksiyon
    ise ayrı duran yabancı script kelimeleri raporlar — silmez, sadece bulur.

    allowed: kaynakta geçen karakterler; harflerinin hepsi bunlardan olan kelime yabancı sayılmaz.
    knh-9'da kaynaktaki "一-2" kodu yabancı kelime sayılınca "her kelime Türkçe olsun" diye yeniden
    çevrildi ve model kodları "Bir-İki-İki" diye yazdı.
    """
    found = []
    for word in text.split():
        letters = [ch for ch in word if ch.isalpha()]
        if not letters:
            continue
        scripts = {_script(ch) for ch in letters}
        # Tamamen Latin değilse ve Latin de karışmamışsa (yani saf yabancı kelime)
        if scripts and 'latin' not in scripts and scripts != {'other'}:
            if allowed and all(ch in allowed for ch in letters):
                continue
            found.append(word)
    return found
