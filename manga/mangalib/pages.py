"""
Sayfa okuma/yazma: CBZ/ZIP arşivi ya da görsel klasörü -> doğal sıralı sayfa listesi; çıktı CBZ.

Arşiv içeriği yalnızca belleğe okunur (diske çıkarılmaz), bu yüzden "../" gibi zararlı adlar
dosya sistemine dokunamaz; yine de gizli dosyalar, __MACOSX çöpü ve görsel olmayanlar atlanır.
"""
import io
import os
import re
import zipfile
from dataclasses import dataclass

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
MAX_PAGE_BYTES = 40 * 1024 * 1024
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


@dataclass
class Page:
    name: str   # arşivdeki/klasördeki ad (yalnızca sıralama ve kayıt için)
    data: bytes

    @property
    def mime(self) -> str:
        return MIME.get(os.path.splitext(self.name)[1].lower(), "application/octet-stream")


def natural_key(name: str):
    """"p2" < "p10"; büyük/küçük harf duyarsız."""
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", name)]


def _wanted(name: str) -> bool:
    base = os.path.basename(name.replace("\\", "/"))
    return (not name.startswith("__MACOSX/") and "/__MACOSX/" not in name and base
            and not base.startswith(".") and os.path.splitext(base)[1].lower() in IMAGE_EXT)


def read_pages(path: str) -> list:
    """CBZ/ZIP dosyası ya da görsel klasörü -> [Page] (doğal sırada)."""
    pages = []
    if os.path.isdir(path):
        for name in os.listdir(path):
            full = os.path.join(path, name)
            if os.path.isfile(full) and _wanted(name) and os.path.getsize(full) <= MAX_PAGE_BYTES:
                with open(full, "rb") as f:
                    pages.append(Page(name, f.read()))
    else:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.is_dir() or not _wanted(info.filename) or info.file_size > MAX_PAGE_BYTES:
                    continue
                pages.append(Page(info.filename, z.read(info)))
    pages.sort(key=lambda p: natural_key(p.name))
    return pages


def select(pages: list, spec: str | None) -> list:
    """"1-10,15" gibi 1'den başlayan sayfa seçimi (deneme çalıştırmaları için); boşsa hepsi."""
    if not spec:
        return list(pages)
    wanted = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        wanted.update(range(lo, hi + 1))
    return [p for i, p in enumerate(pages, 1) if i in wanted]


def write_cbz(images: list, out_path: str) -> None:
    """[(ad, bayt)] -> CBZ. Görseller zaten sıkıştırılmış olduğu için ZIP_STORED."""
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for name, data in images:
            z.writestr(name, data)
    os.replace(tmp, out_path)


def image_size(data: bytes) -> tuple:
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        return im.size
