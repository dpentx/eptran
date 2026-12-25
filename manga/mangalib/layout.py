"""
Çeviri metnini kutuya sığdırma (yazı tipi ölçüsünden bağımsız, saf mantık; testli).

measure_at(size) -> (text -> piksel genişliği) veren bir fabrika alır; böylece gerçek yazı tipi
yerine testte sabit genişlikli sahte bir ölçü kullanılabilir. Türkçe uzun sözcükler kutudan
taşarsa harf harf bölünür (tire eklenmeden; balonlarda nadiren gerekir).
"""


def wrap(text: str, max_width: float, measure) -> list:
    words = text.split()
    lines, cur = [], ""
    for word in words:
        # Tek başına sığmayan sözcük: sığdığı kadar parçala.
        while measure(word) > max_width and len(word) > 1:
            cut = len(word) - 1
            while cut > 1 and measure(word[:cut]) > max_width:
                cut -= 1
            head, word = word[:cut], word[cut:]
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(head)
        candidate = f"{cur} {word}" if cur else word
        if measure(candidate) <= max_width:
            cur = candidate
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def fit(text: str, box_w: float, box_h: float, measure_at, line_height: float = 1.15,
        min_size: int = 8, max_size: int = 64) -> tuple:
    """Kutuya sığan EN BÜYÜK yazı boyu ve satırlar: (boyut, [satır]). Hiçbiri sığmazsa en küçük
    boyut (taşma pahasına; boş bırakmaktansa okunur metin)."""
    best = None
    lo, hi = min_size, max(min_size, max_size)
    while lo <= hi:
        mid = (lo + hi) // 2
        lines = wrap(text, box_w, measure_at(mid))
        height = len(lines) * mid * line_height
        widest = max((measure_at(mid)(l) for l in lines), default=0)
        if lines and height <= box_h and widest <= box_w:
            best = (mid, lines)
            lo = mid + 1
        else:
            hi = mid - 1
    if best:
        return best
    return min_size, wrap(text, box_w, measure_at(min_size))
