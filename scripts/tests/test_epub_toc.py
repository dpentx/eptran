"""epub_patch: bölüm başlığı değişince içindekiler (nav.xhtml, toc.ncx) da güncellenir."""
import os
import sys
import zipfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _yardimci import GeciciKlasorTestCase  # noqa: E402

from lib import epub_patch  # noqa: E402

NAV = ('<nav><ol><li><a href="Text/chapter_001.xhtml">Bölüm 1: Eski</a></li>'
       '<li><a href="Text/chapter_002.xhtml">Bölüm 2: Dokunma</a></li></ol></nav>')
NCX = ('<navMap><navPoint id="a"><navLabel><text>Bölüm 1: Eski</text></navLabel>'
       '<content src="Text/chapter_001.xhtml"/></navPoint>'
       '<navPoint id="b"><navLabel><text>Bölüm 2: Dokunma</text></navLabel>'
       '<content src="Text/chapter_002.xhtml"/></navPoint></navMap>')
CH = '<html><head><title>{t}</title><link href="../Style/default.css"/></head><body><h1>{t}</h1><p>x</p></body></html>'


def _epub(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("EPUB/nav.xhtml", NAV)
        z.writestr("EPUB/toc.ncx", NCX)
        z.writestr("EPUB/Text/chapter_001.xhtml", CH.format(t="Bölüm 1: Eski"))
        z.writestr("EPUB/Text/chapter_002.xhtml", CH.format(t="Bölüm 2: Dokunma"))


class EpubTocTest(GeciciKlasorTestCase):
    """Bu testler eskiden yalın pytest fonksiyonlarıydı; CI `unittest discover` ile koştuğu için
    hiç çalışmıyorlardı (bkz. test_ci_toplama.py)."""

    def test_patched_chapter_title_updates_nav_and_ncx(self):
        src, dst = str(self.tmp_path / "a.epub"), str(self.tmp_path / "b.epub")
        _epub(src)
        assert epub_patch.patch_epub(src, dst, {1: ("Bölüm 1: Yeni & Güzel", "Metin.")}) == [1]
        with zipfile.ZipFile(dst) as z:
            nav = z.read("EPUB/nav.xhtml").decode()
            ncx = z.read("EPUB/toc.ncx").decode()
            assert z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        assert ">Bölüm 1: Yeni &amp; Güzel</a>" in nav and ">Bölüm 2: Dokunma</a>" in nav
        assert "<text>Bölüm 1: Yeni &amp; Güzel</text>" in ncx and "<text>Bölüm 2: Dokunma</text>" in ncx

    def test_patched_chapter_title_updates_head_title(self):
        """<h1> ve içindekiler yenilenirken <head><title> eskide kalmasın (knh-12 hatası)."""
        src, dst = str(self.tmp_path / "a.epub"), str(self.tmp_path / "b.epub")
        _epub(src)
        epub_patch.patch_epub(src, dst, {1: ("Bölüm 1: Yeni & Güzel", "Metin.")})
        with zipfile.ZipFile(dst) as z:
            ch1 = z.read("EPUB/Text/chapter_001.xhtml").decode()
            ch2 = z.read("EPUB/Text/chapter_002.xhtml").decode()
        assert "<title>Bölüm 1: Yeni &amp; Güzel</title>" in ch1
        assert '<link href="../Style/default.css"/>' in ch1
        assert "<h1>Bölüm 1: Yeni &amp; Güzel</h1>" in ch1
        assert "<title>Bölüm 2: Dokunma</title>" in ch2  # dokunulmayan bölüm aynen kalır
