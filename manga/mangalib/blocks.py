"""
Sayfadaki bir yazı bloğu (balon, anlatım kutusu, ses efekti, tabela...) ve JSON biçimi.

Görsel model kutuları 0-1000 aralığında normalize [ymin, xmin, ymax, xmax] ("box_2d") olarak
döndürür; burada piksel (x0, y0, x1, y1) kutuya çevrilir, sayfa sınırına kırpılır. Boş metinli,
ters ya da birkaç pikselden küçük kutular atılır: model bazen hayalî bloklar uydurur.
"""
from dataclasses import asdict, dataclass, field

KINDS = ("balloon", "narration", "sfx", "sign", "other")
MIN_SIDE = 6


@dataclass
class TextBlock:
    box: tuple            # (x0, y0, x1, y1) piksel
    kind: str
    source: str
    translation: str = ""
    extra: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        d = asdict(self)
        d["box"] = list(self.box)
        if not d["extra"]:
            d.pop("extra")
        return d

    @classmethod
    def from_json(cls, d: dict) -> "TextBlock":
        return cls(box=tuple(int(v) for v in d["box"]), kind=d.get("kind", "other"),
                   source=d.get("source", ""), translation=d.get("translation", ""),
                   extra=d.get("extra") or {})


def from_model(obj, width: int, height: int):
    """Modelin tek bir öğesi -> TextBlock (geçersizse None)."""
    if not isinstance(obj, dict):
        return None
    text = obj.get("text")
    box = obj.get("box_2d")
    if not isinstance(text, str) or not text.strip():
        return None
    if not (isinstance(box, (list, tuple)) and len(box) == 4):
        return None
    try:
        ymin, xmin, ymax, xmax = (float(v) for v in box)
    except (TypeError, ValueError):
        return None
    clamp = lambda v, hi: max(0, min(hi, round(v)))
    x0, x1 = clamp(xmin / 1000 * width, width), clamp(xmax / 1000 * width, width)
    y0, y1 = clamp(ymin / 1000 * height, height), clamp(ymax / 1000 * height, height)
    if x1 - x0 < MIN_SIDE or y1 - y0 < MIN_SIDE:
        return None
    kind = obj.get("kind") if obj.get("kind") in KINDS else "other"
    return TextBlock(box=(x0, y0, x1, y1), kind=kind, source=" ".join(text.split()))


def page_record(name: str, size: tuple, blocks: list) -> dict:
    return {"page": name, "width": size[0], "height": size[1],
            "blocks": [b.to_json() for b in blocks]}
