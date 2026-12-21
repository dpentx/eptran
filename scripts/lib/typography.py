"""
eptran — lib/typography.py

Türkçe metin için TEK tipografi kuralı. Model aynı kitapta bile düz ve kıvrık tırnağı,
düz ve kıvrık kesmeyi karışık yazıyor (Aralık 2026 library sayımı: 7069 düz " ile 3313 çift
“ ”, 3423 düz ' ile 2023 ’). Okurun gördüğü her yerde (epub, library, okuyucu sitesi) aynı
metin olsun diye kural, başlık/gövde ayrıştırmasının tek yeri olan
lib/chapter_format.parse_chapter'da uygulanır.

Kurallar:
  "            -> “ (açılış) / ” (kapanış), bağlama göre
  '            -> ’ (kesme ve kapanış: Maomao’nun, ‘kelime’) / ‘ (boşluktan sonra, harften önce)
  ...          -> … (tek karakter; satır sonunda bölünmez)
  --           -> —

İDEMPOTENT: dönüştürülmüş metinde düz tırnak, "..." ve "--" kalmaz; tekrar uygulamak metni
değiştirmez (library'de yayın biçimine dönüşüm de tekrar uygulandığında değişmemeli).
"""
import re

_OPENERS = set(" \t\n\r([{“‘—–-/")
_ELLIPSIS = re.compile(r"\.\.\.")
_DASH = re.compile(r"(?<!-)--(?!-)")


def _quotes(text: str) -> str:
    out = []
    n = len(text)
    for i, ch in enumerate(text):
        if ch not in "\"'":
            out.append(ch)
            continue
        prev = out[-1] if out else ""
        nxt = text[i + 1] if i + 1 < n else ""
        opening_ctx = (prev == "" or prev in _OPENERS)
        if ch == '"':
            out.append("“" if opening_ctx and nxt not in ("", " ", "\n") else
                       ("“" if prev == "" else "”"))
        else:
            # Harf/rakamdan sonra: kesme (Maomao’nun) ya da kapanış -> ’.
            # Boşluktan/açılıştan sonra ve harften önce: açılış tek tırnak -> ‘.
            if opening_ctx and nxt and (nxt.isalnum() or nxt in "“\"…"):
                out.append("‘")
            else:
                out.append("’")
    return "".join(out)


def turkish(text: str) -> str:
    """Tırnak, kesme, üç nokta ve uzun tireyi düzeltir. Boş/None için girdiyi döner."""
    if not text:
        return text
    text = _ELLIPSIS.sub("…", text)
    text = _DASH.sub("—", text)
    if '"' in text or "'" in text:
        text = _quotes(text)
    return text


# --------------------------------------------------------------------------
# Eşleştirme yardımcıları (okuyucu önerileri eski/yeni tipografiyle gelebilir)
# --------------------------------------------------------------------------

_EQUIV = {
    '"': '["“”„]', "“": '["“”„]', "”": '["“”„]', "„": '["“”„]',
    "'": "['‘’]", "‘": "['‘’]", "’": "['‘’]",
    "—": "(?:—|--)", "…": r"(?:…|\.\.\.)",
}


def tolerant_pattern(needle: str) -> str:
    """Metinde tipografi farkına (düz/kıvrık tırnak, ... / …, -- / —) ve boşluk farkına
    duyarsız arama için düzenli ifade. Eşleşmenin konumu metindeki GERÇEK aralıktır."""
    parts = []
    i = 0
    n = len(needle)
    while i < n:
        ch = needle[i]
        if ch.isspace():
            while i < n and needle[i].isspace():
                i += 1
            parts.append(r"\s+")
            continue
        if needle.startswith("...", i):
            parts.append(_EQUIV["…"])
            i += 3
            continue
        if needle.startswith("--", i):
            parts.append(_EQUIV["—"])
            i += 2
            continue
        parts.append(_EQUIV.get(ch, re.escape(ch)))
        i += 1
    return "".join(parts)


def canonical(text: str) -> str:
    """Karşılaştırma için tipografi ve boşluktan arındırılmış biçim."""
    t = re.sub(r"\s+", "", text or "")
    t = t.replace("…", "...").replace("—", "--")
    return re.sub("[“”„]", '"', re.sub("[‘’]", "'", t))
