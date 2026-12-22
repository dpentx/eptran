"""
Çeviriyi sayfaya yerleştirme (Pillow).

İskelet düzeyinde basit dizgi: balon ve anlatım kutularında özgün yazının üstü beyaz, köşeleri
yuvarlatılmış bir dikdörtgenle örtülür ve Türkçe metin ortalanarak yazılır. Ses efekti ve
tabelalarda çizimin üstü tamamen örtülmez; yarı saydam bir zemin ve kenarlı yazı kullanılır.
Gerçek "temizleme" (inpainting) ve balon biçimine göre dizgi sonraki aşamadır (README).
"""
import io
import os

from PIL import Image, ImageDraw, ImageFont

from .layout import fit

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)


def find_font() -> str | None:
    """MANGA_FONT ortam değişkeni, yoksa Türkçe harfleri olan bilinen bir sistem yazı tipi."""
    env = os.environ.get("MANGA_FONT")
    if env and os.path.isfile(env):
        return env
    return next((p for p in FONT_CANDIDATES if os.path.isfile(p)), None)


def _font(path: str | None, size: int):
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def render_page(image_bytes: bytes, blocks: list, font_path: str | None = None) -> bytes:
    """Çevirisi olan blokları sayfaya yazar; PNG baytı döner."""
    font_path = font_path or find_font()
    with Image.open(io.BytesIO(image_bytes)) as src:
        img = src.convert("RGB")
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    texts = []
    for b in blocks:
        if not b.translation.strip():
            continue
        x0, y0, x1, y1 = b.box
        w, h = x1 - x0, y1 - y0
        pad = max(2, int(min(w, h) * 0.08))
        radius = max(2, int(min(w, h) * 0.2))
        alpha = 255 if b.kind in ("balloon", "narration") else 200
        od.rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=(255, 255, 255, alpha))
        texts.append((b, (x0 + pad, y0 + pad, x1 - pad, y1 - pad)))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(img)
    for b, (ix0, iy0, ix1, iy1) in texts:
        bw, bh = max(1, ix1 - ix0), max(1, iy1 - iy0)
        measure_at = lambda size: (lambda s, f=_font(font_path, size): draw.textlength(s, font=f))
        size, lines = fit(b.translation, bw, bh, measure_at)
        font = _font(font_path, size)
        step = size * 1.15
        top = iy0 + (bh - step * len(lines)) / 2
        stroke = max(1, size // 10) if b.kind in ("sfx", "sign", "other") else 0
        for i, line in enumerate(lines):
            lw = draw.textlength(line, font=font)
            draw.text((ix0 + (bw - lw) / 2, top + i * step), line, font=font, fill=(0, 0, 0),
                      stroke_width=stroke, stroke_fill=(255, 255, 255))
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()
