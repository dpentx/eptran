import os
import re

import ebooklib
from ebooklib import epub
from bs4 import BeautifulSoup
from lxml import etree

from lib.git_utils import read_status, write_status, open_pr, current_branch
from lib.chapter_format import parse_chapter
from lib.web_ingest import push_book
from lib import epub_patch, epub_read

STATUS_FILE = "status.json"


def normalize(s):
    return re.sub(r'\W+', '', s.lower())


def load_txt_chapters(output_dir):
    """Load translated txt files in order.

    Başlık/gövde ayrıştırması lib/chapter_format.parse_chapter'da TEK yerde durur (library'ye
    yayın biçimi dönüşümü ve epub aynı kuralı kullansın diye; eskiden iki kopya vardı ve
    ayrışabiliyordu). Kural geçmişi (knh-11 ünlemli başlık, genel ön/arka sayfa başlıkları)
    orada ve lib/chapter_titles.py'de belgelidir.
    """
    txt_files = sorted(
        [f for f in os.listdir(output_dir) if f.endswith(".txt")]
    )
    chapters = []
    for fname in txt_files:
        path = os.path.join(output_dir, fname)
        with open(path, encoding="utf-8") as f:
            content = f.read()
        title, body = parse_chapter(fname, content)
        chapters.append({"filename": fname, "title": title, "body": body})
    return chapters


def text_to_xhtml(title, body):
    """Bölümün XHTML'i. Gövde kuralı lib/epub_patch.body_to_html'de (yamalanan epub ile aynı)."""
    from lib.epub_patch import body_to_html, _esc
    body_html = body_to_html(body)
    safe_title = _esc(title)

    return f"""<?xml version='1.0' encoding='utf-8'?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN"
  "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="tr" lang="tr">
<head>
  <title>{safe_title}</title>
  <meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>
</head>
<body>
  <h1>{safe_title}</h1>
  {body_html}
</body>
</html>"""


# Okuyucuların çoğu (KOReader dahil) yayıncı CSS'ini kullanıcı ayarıyla ezebilir; bu yüzden
# yalın: Türkçe heceleme, girintili paragraf (aralık yok), sahne geçişi ortada.
EPUB_CSS = b"""
body { font-family: serif; margin: 0 4%; text-align: justify; line-height: 1.45;
       hyphens: auto; -webkit-hyphens: auto; -epub-hyphens: auto; adobe-hyphenate: auto;
       widows: 2; orphans: 2; }
h1 { text-align: center; margin: 2em 0 1.2em; line-height: 1.25;
     hyphens: none; -webkit-hyphens: none; -epub-hyphens: none; page-break-after: avoid; }
h2 { margin: 1.5em 0 0.6em; hyphens: none; -epub-hyphens: none; page-break-after: avoid; }
p { margin: 0 0 0.9em; text-indent: 0; }
p.sahne { text-align: center; margin: 1.2em 0; }
p.surum { color: #666; font-size: 0.9em; margin-top: 2em; }
img { max-width: 100%; display: block; margin: 1em auto; }
"""


def _add_translator(book) -> None:
    """Çevirmen: dc:contributor (rol trl). Yazar listesine girmez."""
    book.add_metadata("DC", "contributor", "eptran", {"id": "cevirmen"})
    book.add_metadata(None, "meta", "trl", {"refines": "#cevirmen", "property": "role",
                                             "scheme": "marc:relators"})


def _add_series_metadata(book, series) -> None:
    """Calibre (calibre:series) ve EPUB3 (belongs-to-collection) seri bilgisi. KOReader, Calibre
    ve çoğu okuyucu ciltleri bununla tek seri altında sıralı gruplar. series: {"name", "index"}."""
    if not series or not series.get("name"):
        return
    name, index = series["name"], series.get("index")
    book.add_metadata(None, "meta", "", {"name": "calibre:series", "content": name})
    book.add_metadata("OPF", "meta", name, {"property": "belongs-to-collection", "id": "seri"})
    book.add_metadata("OPF", "meta", "series", {"refines": "#seri", "property": "collection-type"})
    if index is not None:
        book.add_metadata(None, "meta", "", {"name": "calibre:series_index", "content": str(index)})
        book.add_metadata("OPF", "meta", str(index), {"refines": "#seri", "property": "group-position"})


def _placeholder_images(chapters, original_epub_path) -> dict:
    """Bölümlerde [EPUB_IMAGE:img_NNN] yer tutucusu varsa resimleri orijinal epub'tan çözer.

    translate.extract_epub resimleri belirlenimci adlarla (img_001, img_002, ... spine sırası)
    yer tutucuya çevirir; aynı fonksiyon aynı orijinalde aynı adları üretir. Böylece epub
    kitaplarda görselleri kitap dalına yazmaya (ve merge ile main'e taşımaya) gerek kalmaz.
    Yer tutucu yoksa (bugünkü kitapların hepsi) hiçbir şey yapılmaz."""
    from lib.epub_patch import image_names
    wanted = []
    for ch in chapters:
        wanted += image_names(ch.get("body", ""))
    if not wanted or not original_epub_path:
        return {}
    try:
        from translate import extract_epub
        _, images, _ = extract_epub(original_epub_path)
    except Exception as e:
        print(f"Uyarı: metin içi görseller orijinalden çözülemedi: {e}")
        return {}
    missing = [n for n in wanted if n not in images]
    if missing:
        print(f"Uyarı: {len(missing)} metin içi görsel orijinalde bulunamadı: {missing[:5]}")
    return {n: images[n] for n in dict.fromkeys(wanted) if n in images}


def find_original_epub(book_slug):
    # Kaynak private eptran-source'ta (lib/source_store): yerelde yoksa oradan önbelleğe iner.
    from lib import source_store
    return source_store.find(book_slug, exts=(".epub",))


def get_book_metadata(book_slug, original_epub_path):
    """
    eptran-web'e (push_book) gönderilecek başlık/yazarı, orijinal epub'ın
    DC metadata'sından çıkarır — build_epub()'ın kendi içinde zaten
    yaptığı title çıkarımıyla AYNI mantık, burada ayrıca author da
    okunuyor (build_epub bunu hiç kullanmıyordu, epub'ın kendi
    <meta name="author"> alanı zaten epub içine gömülü kalıyordu).

    Orijinal epub yoksa (PDF/bağımsız metin modu) ya da DC metadata boşsa,
    slug'dan türetilmiş nötr bir başlığa ve None yazara düşer — bu kalıcı
    bir sorun değil: eptran-web aynı sourceKey ile bir sonraki gönderimde
    title/author'ı günceller (bkz. ingest.ts), yalnızca ilk görünüşte
    kaba bir başlık olur.
    """
    if original_epub_path and os.path.exists(original_epub_path):
        original_book = epub_read.read_epub(original_epub_path)
        title_meta = original_book.get_metadata('DC', 'title')
        author_meta = original_book.get_metadata('DC', 'creator')
        title = title_meta[0][0] if title_meta else book_slug.replace("_", " ")
        author = author_meta[0][0] if author_meta else None
        return title, author
    return book_slug.replace("_", " "), None


def get_spine_order(original_book):
    """Spine sırasına göre item listesi döndür."""
    spine_ids = [idref for idref, _ in original_book.spine]
    items_by_id = {item.id: item for item in original_book.get_items()}
    ordered = []
    for sid in spine_ids:
        if sid in items_by_id:
            ordered.append(items_by_id[sid])
    return ordered


def extract_cover_image(original_book):
    """Orijinal epub'ın gerçek kapak resmi (yoksa None). Kural lib/cover.find_cover_item'da
    TEK yerde durur: library'deki cover.jpg ve sitedeki kapak da aynı kuralı kullanır (eskiden
    ayrı bir kopya vardı ve knh-15'in yanlış kapak düzeltmesi oraya ulaşmamıştı)."""
    from lib.cover import find_cover_item
    return find_cover_item(original_book)


def build_epub(book_slug, chapters, original_epub_path, output_path, series=None):
    """series: {"name": ..., "index": ...} (bkz. lib/epub_meta.series_info); None ise seri
    bilgisi yazılmaz."""
    book = epub.EpubBook()
    book.set_identifier(f"eptran-{book_slug}-tr")
    book.set_language("tr")
    _add_series_metadata(book, series)

    epub_items = []

    if original_epub_path and os.path.exists(original_epub_path):
        original_book = epub_read.read_epub(original_epub_path)

        title_meta = original_book.get_metadata('DC', 'title')
        book_title = title_meta[0][0] if title_meta else book_slug.replace("_", " ")
        book.set_title(book_title)
        # Yazar orijinalin yazarıdır (eskiden "eptran" yazılıyordu: okuyucular kitabı yanlış
        # yazara grupluyordu). eptran çevirmendir ve dc:contributor olarak eklenir: dc:creator
        # olunca KOReader/Bookshelf onu ikinci yazar sanıp "Natsu Hyuuga and eptran" gösteriyordu.
        author_meta = original_book.get_metadata('DC', 'creator')
        if author_meta and author_meta[0][0]:
            book.add_author(author_meta[0][0])
        _add_translator(book)

        cover_item = extract_cover_image(original_book)
        cover_name = cover_item.get_name() if cover_item else None

        for item in original_book.get_items():
            if item.get_type() in (ebooklib.ITEM_IMAGE, ebooklib.ITEM_COVER):
                # Kapak aşağıda set_cover() ile ayrıca ekleniyor; burada da
                # eklersek aynı dosya iki kez yazılıyor (epub içinde
                # duplicate zip girdisi — katı okuyucular takılabiliyor).
                if item.get_name() == cover_name:
                    continue
                safe_uid = f"img_{re.sub(r'[^a-zA-Z0-9_]', '_', item.get_name())}"
                img_item = epub.EpubItem(
                    uid=safe_uid,
                    file_name=item.get_name(),
                    media_type=item.media_type,
                    content=item.get_content(),
                )
                book.add_item(img_item)

        if cover_item:
            book.set_cover(cover_item.get_name(), cover_item.get_content())

        spine_items = get_spine_order(original_book)
        chapter_index = 0
        # translate.py'nin extract_epub()'ı artık bölünmüş bölümleri
        # (örn. "chapter4.xhtml" + resim eki + "chapter4_1.xhtml") TEK
        # bir çeviri birimi olarak birleştiriyor (bkz. o fonksiyonun
        # docstring'i). Burada da aynı süreklilik mantığı gerekiyor:
        # yoksa "chapter4_1.xhtml" da >=300 karakter gerçek metin
        # içerdiği için AYRI bir bölüm sanılır, chapters[] listesinden
        # fazladan bir eleman tüketilir ve o noktadan sonraki HER
        # bölüm bir kayar (knh-10'da tam olarak bu yaşandı).
        last_chapter_base = None

        for item in spine_items:
            if item.get_type() != ebooklib.ITEM_DOCUMENT:
                continue

            item_name = item.get_name()
            base_noext = os.path.splitext(os.path.basename(item_name))[0]

            # translate.py'nin extract_epub()'ıyla AYNI kural: düz metin
            # "İçindekiler" kopyası sayfalarını (örn. "toc.xhtml") hiç
            # render etme — zaten çevrilmiyor, chapters[] listesinde
            # karşılığı yok.
            if re.search(r"\btoc\b|contents", base_noext.lower()):
                continue

            if last_chapter_base and re.match(
                rf'^{re.escape(last_chapter_base)}_\d+$', base_noext
            ):
                # Önceki gerçek bölümün devamı — içeriği zaten o
                # bölümün chapters[] girdisinde birleşik halde, ayrı
                # bir sayfa olarak render etmiyoruz.
                continue

            soup = BeautifulSoup(item.get_content(), "html.parser")
            for tag in soup(["script", "style"]):
                tag.decompose()
            text = soup.get_text().strip()
            imgs = soup.find_all("img")
            safe_name = item_name.replace('/', '_').replace('.', '_')

            base = os.path.basename(item_name).lower()
            # NOT: "bonus" öneki eskiden buradaydı ama knh-10'da yanlış
            # çıktı — bonus.xhtml gerçek, çevrilmesi gereken içerik
            # (Editörün Notları, 300+ karakter) olduğu halde dosya adı
            # yüzünden "atlanabilir ek sayfa" sanılıyordu. Sonuç: hem
            # chapters[] listesi bir kayıyordu (çevrilmiş içerik yanlış
            # slota — signup.xhtml'in yerine — düşüyordu) hem de
            # kaynağın çevrilmemiş hali gereksiz yere ayrıca ekleniyordu.
            # Asıl güvenilir sinyal zaten aşağıdaki is_image_page (gerçek
            # metin uzunluğu) — dosya adı tahminine güvenmiyoruz artık.
            is_insert = base.startswith("insert") or base.startswith("frontmatter")
            is_image_page = bool(imgs) and len(text) < 300

            if is_insert or is_image_page:
                ill_item = epub.EpubHtml(
                    title="",
                    file_name=f"Text/orig_{safe_name}.xhtml",
                    lang="tr",
                )
                ill_item.set_content(item.get_content())
                book.add_item(ill_item)
                epub_items.append(ill_item)

            elif len(text) >= 300 and chapter_index < len(chapters):
                ch = chapters[chapter_index]
                chapter_index += 1
                last_chapter_base = base_noext
                ch_id = f"chapter_{chapter_index:03d}"
                xhtml = text_to_xhtml(ch["title"], ch["body"])
                epub_ch = epub.EpubHtml(
                    title=ch["title"],
                    file_name=f"Text/{ch_id}.xhtml",
                    lang="tr",
                )
                epub_ch.set_content(xhtml.encode("utf-8"))
                book.add_item(epub_ch)
                epub_items.append(epub_ch)

            else:
                short_item = epub.EpubHtml(
                    title="",
                    file_name=f"Text/short_{safe_name}.xhtml",
                    lang="tr",
                )
                short_item.set_content(item.get_content())
                book.add_item(short_item)
                epub_items.append(short_item)

        if chapter_index < len(chapters):
            print(f"Uyarı: {len(chapters) - chapter_index} bölüm eşleştirilemedi.")

    else:
        print("Orijinal epub bulunamadı — PDF veya bağımsız metin modunda derleniyor.")
        book.set_title(book_slug.replace("_", " "))
        _add_translator(book)

        images_dir = f"output/{book_slug}/images"
        if os.path.exists(images_dir):
            for img_name in sorted(os.listdir(images_dir)):
                img_path = os.path.join(images_dir, img_name)
                if os.path.isdir(img_path):
                    continue
                ext = os.path.splitext(img_name)[1].lower()

                if ext in ('.jpg', '.jpeg'):
                    m_type = "image/jpeg"
                elif ext == '.png':
                    m_type = "image/png"
                elif ext == '.gif':
                    m_type = "image/gif"
                elif ext == '.webp':
                    m_type = "image/webp"
                else:
                    continue

                with open(img_path, "rb") as f_img:
                    img_content = f_img.read()

                epub_img_item = epub.EpubItem(
                    uid=f"img_{re.sub(r'[^a-zA-Z0-9_]', '_', img_name)}",
                    file_name=f"Images/{img_name}",
                    media_type=m_type,
                    content=img_content
                )
                book.add_item(epub_img_item)

            cover_candidates = [f for f in os.listdir(images_dir) if f.startswith("page_1_img_1") or f.startswith("page_2_img_1")]
            if cover_candidates:
                cover_name = sorted(cover_candidates)[0]
                with open(os.path.join(images_dir, cover_name), "rb") as f_img:
                    book.set_cover(f"Images/{cover_name}", f_img.read())

        for i, ch in enumerate(chapters):
            ch_id = f"chapter_{i+1:03d}"
            xhtml = text_to_xhtml(ch["title"], ch["body"])
            epub_ch = epub.EpubHtml(
                title=ch["title"],
                file_name=f"Text/{ch_id}.xhtml",
                lang="tr",
            )
            epub_ch.set_content(xhtml.encode("utf-8"))
            book.add_item(epub_ch)
            epub_items.append(epub_ch)

    # Metin içi görseller ([EPUB_IMAGE:...]); epub modunda orijinalden çözülür, PDF modunda
    # yukarıda images/ klasöründen zaten eklendi.
    if original_epub_path and os.path.exists(original_epub_path):
        for name, data in _placeholder_images(chapters, original_epub_path).items():
            ext = os.path.splitext(name)[1].lower()
            m_type = {".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}.get(ext, "image/jpeg")
            book.add_item(epub.EpubItem(uid=f"yer_tutucu_{re.sub(r'[^a-zA-Z0-9_]', '_', name)}",
                                        file_name=f"Images/{name}", media_type=m_type, content=data))

    # CSS: her bölüm sayfası stil dosyasına BAĞLANIR. Eskiden dosya epub'ta duruyor ama hiçbir
    # sayfa ona bağlanmıyordu; tanımlanan stil okuyuculara hiç uygulanmamıştı.
    css = epub.EpubItem(
        uid="style_default",
        file_name="Style/default.css",
        media_type="text/css",
        content=EPUB_CSS,
    )
    book.add_item(css)
    for item in epub_items:
        if item.file_name.startswith("Text/chapter_"):
            item.add_link(href="../Style/default.css", rel="stylesheet", type="text/css")

    # Bilgilendirme sayfası: kitabın başında (orijinalin kapak/başlık sayfalarından sonra,
    # bölümlerden önce), içindekiler listesinde YOK (bkz. epub_patch.info_page_html).
    info = epub.EpubHtml(title="", file_name=epub_patch.INFO_FILE, lang="tr")
    info.content = (f'<html xmlns="http://www.w3.org/1999/xhtml" lang="tr"><head><title>Bilgilendirme</title>'
                    f'</head><body>{epub_patch.info_page_html(epub_patch.tr_date())}</body></html>')
    info.add_link(href="../Style/default.css", rel="stylesheet", type="text/css")
    book.add_item(info)
    lead = 0
    while lead < len(epub_items) and epub_items[lead].file_name.startswith("Text/orig_"):
        lead += 1

    book.toc = tuple(
        epub.Link(ch.file_name, ch.title, ch.id) for ch in epub_items
        if ch.title and not ch.file_name.startswith("Text/orig_")
        and not ch.file_name.startswith("Text/short_")
    )

    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav"] + epub_items[:lead] + [info] + epub_items[lead:]

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    epub.write_epub(output_path, book)
    print(f"EPUB oluşturuldu: {output_path}")


def main():
    status = read_status()
    book_slug = status.get("book")

    if not book_slug:
        print("status.json'da book bilgisi yok.")
        return

    output_dir = f"output/{book_slug}"
    if not os.path.exists(output_dir):
        print(f"Çıktı dizini bulunamadı: {output_dir}")
        return

    print(f"Kitap: {book_slug}")

    chapters = load_txt_chapters(output_dir)
    print(f"Bölüm sayısı: {len(chapters)}")

    original_epub_path = find_original_epub(book_slug)
    if original_epub_path:
        print(f"Orijinal epub bulundu: {original_epub_path}")
    else:
        print("Orijinal epub bulunamadı — PDF veya bağımsız metin modunda derleniyor.")

    epub_out = f"output/{book_slug}/{book_slug}_tr.epub"

    status["convert_status"] = "running"
    write_status(status, "convert: running")

    from lib.epub_meta import series_info
    series = series_info(book_slug, status.get("library_series") or status.get("series"),
                         status.get("volume"))
    build_epub(book_slug, chapters, original_epub_path, epub_out, series=series)

    status["convert_status"] = "completed"
    status["epub_output"] = epub_out
    write_status(status, "convert: completed")

    print("Dönüşüm tamamlandı.")

    # eptran-web'e (Turso DB'ye) kitabı gönder — bkz. lib/web_ingest.py.
    # Bu adım main'e giden PR'dan BAĞIMSIZ ve fail-soft: WEB_INGEST_URL/
    # WEB_INGEST_SECRET tanımlı değilse ya da istek başarısız olursa
    # sadece uyarı basar, PR açma akışını hiçbir şekilde durdurmaz.
    title, author = get_book_metadata(book_slug, original_epub_path)
    push_book(book_slug, chapters, title, author)

    # Kaynak kitap dalında duruyorsa (eski yükleme yolu ya da translate.py yedeği eptran-source'a yazamamıştı)
    # PR'dan önce private eptran-source'a taşınır: merge edilince public main'e girmesin (lib/source_store).
    # Taşınamazsa pr_check kırmızı olur.
    from lib import source_store
    if source_store.offload_local(book_slug):
        write_status(status, "convert: kaynak eptran-source'a taşındı")

    # Kitap tamamen bitti: çeviri + review + ciltleme. Bu, tüm sürecin TEK
    # onay noktası — kitap dalından (book/<slug>) main'e bir PR açılıyor.
    # convert.yml PR'ı library yayınından SONRA açar (CONVERT_DEFER_PR=1); elle
    # çalıştırmada eskisi gibi burada açılır.
    if os.environ.get("CONVERT_DEFER_PR") != "1":
        open_completion_pr()


def _library_note() -> str:
    """publish_library.py'nin sonucunu (LIBRARY_PUBLISH_RESULT) PR gövdesine çevirir."""
    import json
    path = os.environ.get("LIBRARY_PUBLISH_RESULT")
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        info = {"ok": False}
    if not info.get("ok"):
        return ("\n\n⚠️ **Library'ye yayın başarısız** (convert workflow logu). Bölümler/epub "
                "library'de eksik olabilir; merge'den önce convert.yml'i yeniden çalıştır. "
                "Kitap Bütünlük Kontrolü bu durumda kırmızıdır.")
    return (f"\n\n📚 Library: bölümler {info.get('branch_url')}, epub (draft) {info.get('release_url')}. "
            "Merge olunca staging ana dala alınır ve Release yayımlanır.")


def open_completion_pr() -> None:
    """book/<slug> dalından main'e tamamlanma PR'ını açar (zaten açıksa dokunmaz)."""
    status = read_status()
    book_slug = status.get("book")
    if not book_slug or status.get("convert_status") != "completed":
        print("PR açılmadı: ciltleme tamamlanmamış.")
        return
    output_dir = f"output/{book_slug}"
    count = len([f for f in os.listdir(output_dir) if f.endswith(".txt")]) if os.path.isdir(output_dir) else 0
    epub_out = status.get("epub_output") or f"output/{book_slug}/{book_slug}_tr.epub"
    branch = current_branch()
    title_line = f"📖 {book_slug.replace('_', ' ')} — çeviri tamamlandı"
    body = (
        f"**{count} bölüm** çevrildi, review edildi ve `{epub_out}` "
        f"olarak ciltlendi.\n\n"
        f"Bu PR, `{branch}` dalındaki TÜM süreci (çeviri + review + epub) "
        f"main'e taşıyor — merge etmeden önce dilediğin kadar inceleyebilirsin."
        + _library_note()
    )
    url = open_pr(branch, title_line, body)
    if url:
        from lib import notify
        notify.send(f"{book_slug} tamamlandı", f"{count} bölüm çevrildi ve ciltlendi; PR incelemeni bekliyor.",
                    url=url, tags=["books"])


if __name__ == "__main__":
    main()
