"""lib/epub_read: manifest'te olup arşivde olmayan bir dosya (Kobo epub'larındaki ../js/kobo.js) bütün kitabın
okunmasını durdurmasın. Ocak 2027'de Nekomonogatari Kara/Beyaz çeviri başlarken bu yüzden düştü."""
import glob
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ebooklib import epub  # noqa: E402

import translate  # noqa: E402
from lib import epub_read  # noqa: E402
from tests._yardimci import GeciciKlasorTestCase  # noqa: E402

BODY = "<p>" + "Bir kedi çatıda uyudu ve rüzgâr esti. " * 20 + "</p>"


def yap_epub(path, missing=("../js/kobo.js",), spine_missing=False, ncx_missing=False):
    """En küçük epub: iki bölüm, NCX; manifest'e arşivde OLMAYAN girdiler eklenir."""
    items = [
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="c1" href="Text/p_0001.xhtml" media-type="application/xhtml+xml"/>',
        '<item id="c2" href="Text/p_0002.xhtml" media-type="application/xhtml+xml"/>',
    ]
    spine = ['<itemref idref="c1"/>', '<itemref idref="c2"/>']
    for i, href in enumerate(missing):
        items.append(f'<item id="m{i}" href="{href}" media-type="application/javascript"/>')
    if spine_missing:
        items.append('<item id="kayip" href="Text/kayip.xhtml" media-type="application/xhtml+xml"/>')
        spine.insert(1, '<itemref idref="kayip"/>')
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>Deneme</dc:title><dc:creator>Yazar</dc:creator><dc:identifier id="id">x</dc:identifier>
    <dc:language>en</dc:language>
  </metadata>
  <manifest>{''.join(items)}</manifest>
  <spine toc="ncx">{''.join(spine)}</spine>
</package>"""
    ncx = """<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head/><docTitle><text>Deneme</text></docTitle>
<navMap><navPoint id="n1" playOrder="1"><navLabel><text>001</text></navLabel><content src="Text/p_0001.xhtml"/></navPoint></navMap></ncx>"""

    def xhtml(num):
        return (f'<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>{num}'
                f'</title></head><body><h1><span class="koboSpan">{num}</span></h1>{BODY}</body></html>')

    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip")
        z.writestr("META-INF/container.xml", """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""")
        z.writestr("OEBPS/content.opf", opf)
        if not ncx_missing:
            z.writestr("OEBPS/toc.ncx", ncx)
        z.writestr("OEBPS/Text/p_0001.xhtml", xhtml("001"))
        z.writestr("OEBPS/Text/p_0002.xhtml", xhtml("002"))


class EpubReadTest(GeciciKlasorTestCase):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp_path, "kitap.epub")

    def gecici_kalan(self):
        return glob.glob(os.path.join(tempfile.gettempdir(), "eptran-onarilan-*"))

    def test_ebooklib_tek_basina_duser(self):
        # Kaynağın kendisi: ebooklib bu epub'ı okuyamıyor. Bir gün okursa epub_read'in onarımı boşta kalır.
        yap_epub(self.path)
        try:
            epub.read_epub(self.path)
        except KeyError as e:
            self.assertIn("There is no item named", str(e))
        else:
            self.skipTest("bu ebooklib sürümü eksik dosyaya takılmıyor")

    def test_eksik_betik_atlanir_asil_dosyaya_dokunulmaz(self):
        yap_epub(self.path)
        with open(self.path, "rb") as f:
            before = f.read()
        book = epub_read.read_epub(self.path)
        names = [i.get_name() for i in book.get_items()]
        self.assertIn("Text/p_0001.xhtml", names)
        self.assertFalse(any("kobo" in n for n in names))
        self.assertEqual(book.get_metadata("DC", "title")[0][0], "Deneme")
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), before, "asıl epub değişmez")
        self.assertEqual(self.gecici_kalan(), [], "geçici kopya silinir")

    def test_ceviri_bolumleri_cikarir(self):
        yap_epub(self.path)
        chapters, _, meta = translate.extract_epub(self.path)
        self.assertEqual([c["title"] for c in chapters], ["001", "002"])
        self.assertIn("kedi", chapters[0]["text"])
        self.assertEqual(meta, {"title": "Deneme", "author": "Yazar"})

    def test_spinedaki_eksik_belge_ve_toc_da_duser(self):
        yap_epub(self.path, spine_missing=True, ncx_missing=True)
        chapters, _, _ = translate.extract_epub(self.path)
        self.assertEqual([c["title"] for c in chapters], ["001", "002"])
        tmp, dropped = epub_read._without_missing_items(self.path)
        self.addCleanup(os.remove, tmp)
        self.assertCountEqual(dropped, ["../js/kobo.js", "Text/kayip.xhtml", "toc.ncx"])

    def test_saglam_epubda_onarim_yok(self):
        yap_epub(self.path, missing=())
        with mock.patch.object(epub_read, "_without_missing_items") as repair:
            epub_read.read_epub(self.path)
        repair.assert_not_called()

    def test_baska_hatalar_aynen_gecer(self):
        with mock.patch.object(epub_read.epub, "read_epub", side_effect=KeyError("başka bir şey")):
            with self.assertRaises(KeyError):
                epub_read.read_epub(self.path)


if __name__ == "__main__":
    unittest.main()
