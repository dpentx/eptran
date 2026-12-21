"""epub_patch: bölüm başlığı değişince içindekiler (nav.xhtml, toc.ncx) da güncellenir."""
import os
import sys
import zipfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import epub_patch  # noqa: E402

NAV = ('<nav><ol><li><a href="Text/chapter_001.xhtml">Bölüm 1: Eski</a></li>'
       '<li><a href="Text/chapter_002.xhtml">Bölüm 2: Dokunma</a></li></ol></nav>')
NCX = ('<navMap><navPoint id="a"><navLabel><text>Bölüm 1: Eski</text></navLabel>'
       '<content src="Text/chapter_001.xhtml"/></navPoint>'
       '<navPoint id="b"><navLabel><text>Bölüm 2: Dokunma</text></navLabel>'
       '<content src="Text/chapter_002.xhtml"/></navPoint></navMap>')
CH = '<html><body><h1>{t}</h1><p>x</p></body></html>'


def _epub(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("EPUB/nav.xhtml", NAV)
        z.writestr("EPUB/toc.ncx", NCX)
        z.writestr("EPUB/Text/chapter_001.xhtml", CH.format(t="Bölüm 1: Eski"))
        z.writestr("EPUB/Text/chapter_002.xhtml", CH.format(t="Bölüm 2: Dokunma"))


def test_patched_chapter_title_updates_nav_and_ncx(tmp_path):
    src, dst = str(tmp_path / "a.epub"), str(tmp_path / "b.epub")
    _epub(src)
    assert epub_patch.patch_epub(src, dst, {1: ("Bölüm 1: Yeni & Güzel", "Metin.")}) == [1]
    with zipfile.ZipFile(dst) as z:
        nav = z.read("EPUB/nav.xhtml").decode()
        ncx = z.read("EPUB/toc.ncx").decode()
        assert z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
    assert ">Bölüm 1: Yeni &amp; Güzel</a>" in nav and ">Bölüm 2: Dokunma</a>" in nav
    assert "<text>Bölüm 1: Yeni &amp; Güzel</text>" in ncx and "<text>Bölüm 2: Dokunma</text>" in ncx
