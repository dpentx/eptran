"""
Orijinal epub'dan kapak resmini çıkarıp eptran-web için küçültür.

web_ingest.push_book() bunu, çağıran taraf açıkça bir kapak vermediyse
kendisi kullanır — böylece convert.py ve backfill_ingest.py'de hiçbir
değişiklik gerekmeden hem yeni kitaplar hem eski kitaplar kapağıyla
birlikte gönderilir.
"""
import io
import os
import posixpath
from urllib.parse import unquote

import ebooklib
from bs4 import BeautifulSoup

from . import epub_read


def _image_from_spine_pages(book, pages=3):
    """Spine'ın ilk birkaç sayfasında (tipik olarak cover.xhtml) referans
    verilen ilk resmi döner — yayıncı kapağı metadata'ya işaretlememişse bile
    kapak sayfası neredeyse hep spine'ın başındadır."""
    for idref, _ in book.spine[:pages]:
        page = book.get_item_with_id(idref)
        if page is None or page.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        soup = BeautifulSoup(page.get_content(), "html.parser")
        refs = [t.get("src") for t in soup.find_all("img")]
        refs += [t.get("xlink:href") or t.get("href") for t in soup.find_all("image")]
        for ref in refs:
            if not ref:
                continue
            target = posixpath.normpath(
                posixpath.join(posixpath.dirname(page.get_name()), unquote(ref))
            )
            img = book.get_item_with_href(target)
            if img is not None and str(getattr(img, "media_type", "")).startswith("image/"):
                return img
    return None


def find_cover_item(original_book):
    """
    Orijinal epub'ın GERÇEK kapak resmini bulur; bulamazsa None (yanlış bir
    resim seçmektense kapaksız kalmak daha iyi).

    NOT (Eylül 2026, gerçek üretim hatası — knh-15): Eski hâli sadece
    ITEM_IMAGE tipine bakıyordu. EPUB3'te kapak (properties="cover-image")
    ebooklib'de ITEM_COVER olarak okunur — yani gerçek kapak
    (Images/Cover.jpg) hiç aday değildi; adında "cover" geçen bir ITEM_IMAGE
    de olmayınca "ilk resim" seçiliyordu: manifest sırasına göre rastgele bir
    ek illüstrasyon (Insert6.jpg).

    Öncelik: 1) ITEM_COVER  2) EPUB2 <meta name="cover">  3) adında "cover"
    geçen resim  4) spine'ın ilk sayfalarının (cover.xhtml) referans verdiği
    resim.
    """
    for item in original_book.get_items_of_type(ebooklib.ITEM_COVER):
        return item

    try:
        for _, attrs in original_book.get_metadata("OPF", "cover"):
            cid = (attrs or {}).get("content")
            item = original_book.get_item_with_id(cid) if cid else None
            if item is not None and str(getattr(item, "media_type", "")).startswith("image/"):
                return item
    except Exception:
        pass

    for item in original_book.get_items_of_type(ebooklib.ITEM_IMAGE):
        if "cover" in os.path.basename(item.get_name()).lower():
            return item

    return _image_from_spine_pages(original_book)


MAX_WIDTH = 400
FALLBACK_MAX_BYTES = 1_000_000


def load_cover(book_slug: str, originals_dir: str = "input/.originals"):
    """
    input/.originals/<slug>.epub içinden kapak resmini bulur ve
    (bytes, mime) döner. Bulunamazsa ya da hata olursa None.

    Resim ~400px genişliğe küçültülüp JPEG'e çevrilir (site küçük bir grid
    kartında gösteriyor, DB'ye gömülüyor: birkaç on KB yeter). Pillow yoksa
    ham resim <=1MB ise olduğu gibi, değilse atlanır.

    Fail-soft: kapak çıkarılamaması çeviri/PR/ingest akışını asla etkilemez.
    """
    from . import source_store   # yerelde yoksa private eptran-source'tan
    path = source_store.find(book_slug, originals_dir, exts=(".epub",))
    if not path:
        return None

    try:
        book = epub_read.read_epub(path)

        # Epub'daki kapakla AYNI kural (find_cover_item). Eskiden burada ayrı ve daha zayıf bir
        # kopya vardı: kapak bulunamayınca "ilk resim" seçiliyordu (knh-15'te bir ek illüstrasyon).
        item = find_cover_item(book)
        if item is None:
            return None

        raw = item.get_content()
        try:
            from PIL import Image

            img = Image.open(io.BytesIO(raw)).convert("RGB")
            if img.width > MAX_WIDTH:
                new_h = round(img.height * MAX_WIDTH / img.width)
                img = img.resize((MAX_WIDTH, new_h), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=82, optimize=True)
            return buf.getvalue(), "image/jpeg"
        except ImportError:
            mime = getattr(item, "media_type", None) or "image/jpeg"
            return (raw, mime) if len(raw) <= FALLBACK_MAX_BYTES else None
    except Exception as e:
        print(f"  Uyarı: kapak çıkarılamadı: {e}")
        return None


COVER_FILES = ("cover.jpg", "cover.png")


def save_cover(book_slug: str, dest_dir: str, originals_dir: str = "input/.originals") -> bool:
    """Kapağı library'deki cilt klasörüne <dest_dir>/cover.jpg olarak yazar.

    Kapak zaten oradaysa dokunmaz (her push'ta yeniden hesaplanmasın). Yazıldıysa
    True. Fail-soft: hata/kapak yok durumunda sadece False döner, akışı bozmaz.
    Okuyucu/izleme siteleri kapağı library'den (raw URL) okur.
    """
    try:
        if any(os.path.exists(os.path.join(dest_dir, n)) for n in COVER_FILES):
            return False
        found = load_cover(book_slug, originals_dir)
        if not found:
            return False
        data, mime = found
        ext = "png" if mime == "image/png" else "jpg"
        os.makedirs(dest_dir, exist_ok=True)
        with open(os.path.join(dest_dir, f"cover.{ext}"), "wb") as f:
            f.write(data)
        return True
    except Exception as e:
        print(f"  Uyarı: kapak library'ye yazılamadı: {e}")
        return False
