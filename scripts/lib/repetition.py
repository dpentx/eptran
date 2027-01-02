"""Uzun tekrarlar modele kısaltılarak gider, çeviride asıl sayısına açılır.

Neden (2 Ocak 2027, gerçek üretim hatası): Nekomonogatari (Kara) 12. bölümde bir parça, virgülle
ayrılmış 573 "just die" tekrarından oluşan tek bir cümle. Model sayıyı tutturamıyor, yanıt payı
(3.500 token) bitene dek yazıp kesiliyordu. Beş anahtarda beş kez kesik yanıt alındı, her deneme
~33 bin token yaktı. Parçada cümle sınırı olmadığı için bölünemiyordu da; dört denemede kuyruk dururdu.

collapse(): aynı kısa öbeğin (1-6 sözcük) aynı ayraçla art arda en az MIN_REPEATS kez yinelendiği
yerleri KEEP (3) kopyaya indirir, gerçek sayıyı kaydeder. Model bağlamı görür, öbeği yerinde çevirir.
expand(): çeviride öbeğin art arda kopyalarını bulup kaynaktaki sayıya açar. Kopyalar bulunamazsa
None döner; çağıran kısaltılmış çeviriyi yazar ve status.json'a not düşer.

Kısa tekrarlara ("hayır, hayır, hayır") dokunulmaz: model onları sorunsuz çeviriyor.
"""
import re

MIN_REPEATS = 10
KEEP = 3

_W = r"[\w'’]"
_SEP = r"(?:[,;]?[ \t]+|[.!?…]+[ \t]+|[ \t]*[—–][ \t]*)"

# Kaynak: aynı öbek (sözcükleri arasında yalnızca boşluk) aynı ayraçla en az MIN_REPEATS kez.
# Baştaki geri bakış sözcük ortasından başlamayı önler ("adjust die, just die" → "just die").
_SRC = re.compile(
    rf"(?<!{_W})(?P<u>{_W}+(?:[ \t]+{_W}+){{0,5}}?)(?P<s>{_SEP})"
    rf"(?:(?P=u)(?P=s)){{{MIN_REPEATS - 2},}}(?P=u)(?!{_W})",
    re.IGNORECASE,
)


def _dst(min_copies: int) -> re.Pattern:
    # Çeviri: öbek (en çok 80 karakter, noktalama içermez) aynı ayraçla art arda en az min_copies kez.
    # Tembel öbek en kısa tekrarlayan birimi bulur ("öl artık, öl artık" → "öl artık").
    return re.compile(
        rf"(?<!{_W})(?P<u>{_W}(?:[^\n,;.!?…—–]{{0,80}}?{_W})?)(?P<s>{_SEP})"
        rf"(?P=u)(?:(?P=s)(?P=u)){{{min_copies - 2},}}(?!{_W})",
        re.IGNORECASE,
    )


_DST = [_dst(KEEP), _dst(2)]


def _copies(m: re.Match) -> tuple:
    """Eşleşmedeki öbek uzunluğu, ayraç ve kopya sayısı. Büyük/küçük harf duyarsız geri başvuru aynı
    uzunlukta metne uyar, kopyaların yeri bu yüzden hesapla bulunur."""
    full, unit, sep = m.group(0), m.group("u"), m.group("s")
    step = len(unit) + len(sep)
    return full, len(unit), sep, 1 + (len(full) - len(unit)) // step


def collapse(text: str):
    """(modele gidecek metin, tekrarlar). Tekrar yoksa metin aynen döner, liste boştur."""
    runs = []

    def repl(m):
        full, ulen, sep, count = _copies(m)
        runs.append({"birim": m.group("u"), "ayrac": sep, "sayi": count})
        return full[:KEEP * ulen + (KEEP - 1) * len(sep)]

    return _SRC.sub(repl, text), runs


def expand(translated: str, runs: list):
    """Kısaltılmış çeviriyi kaynaktaki tekrar sayılarına açar. Bir tekrarın kopyaları çeviride
    bulunamazsa None."""
    pos, out = 0, translated
    for run in runs:
        m = None
        for pat in _DST:
            m = pat.search(out, pos)
            if m:
                break
        if not m:
            return None
        full, ulen, sep, _ = _copies(m)
        first, second = full[:ulen], full[ulen + len(sep):2 * ulen + len(sep)]
        new = first + (sep + second) * (run["sayi"] - 1)
        out = out[:m.start()] + new + out[m.end():]
        pos = m.start() + len(new)
    return out
