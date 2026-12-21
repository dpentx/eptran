"""
scripts/rebuild_release_epub.py testleri: yayımlanmış kitabın epub'ının library metninden ve
güncel başlık kurallarıyla yeniden üretilmesi (Release'e yükleme taklit edilmez, --no-upload).

Çalıştır (repo kökünden):  python scripts/tests/test_rebuild_release_epub.py
"""
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

try:
    from ebooklib import epub
    import rebuild_release_epub as rr
except Exception as e:  # ebooklib/bs4 yoksa
    epub = None
    _IMPORT_ERROR = e

LONG = "word " * 120  # build_epub bölümü >=300 karakter metinle bölüm sayar


def make_original(path):
    book = epub.EpubBook()
    book.set_identifier("rr-test")
    book.set_title("The Test Book: Volume 2")
    book.set_language("en")
    book.add_author("A. Writer")
    items = []
    for name, title in (("chapter1.xhtml", "Chapter 1: Dawn"), ("notes.xhtml", "Translator’s Notes – Test vol. 2"),
                        ("copyright.xhtml", "Copyright")):
        it = epub.EpubHtml(title=title, file_name=name, content=f"<h1>{title}</h1><p>{LONG}</p>")
        book.add_item(it)
        items.append(it)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav"] + items
    epub.write_epub(path, book)


@unittest.skipIf(epub is None, "ebooklib/bs4 yok")
class RebuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eptran-rebuild-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.orig = os.path.join(self.tmp, "orig.epub")
        make_original(self.orig)
        self.lib = os.path.join(self.tmp, "lib")
        book = os.path.join(self.lib, "seri", "kitap-2")
        os.makedirs(book)
        # Yayın biçimi: ilk satır başlık, boş satır, gövde. Ön/arka sayfalar sözlük başlıklarıyla.
        files = {
            "001.txt": "Bölüm 1: Şafak\n\nMetin burada. " + "kelime " * 60,
            "002.txt": "Çevirmen Notları\n\nŞogi’yi Gösterin!\n\nMerhaba. " + "kelime " * 60,
            "003.txt": "Telif Hakkı\n\nEczacının Günlükleri: Cilt 2\n\nYazan: X. " + "kelime " * 60,
        }
        for n, c in files.items():
            with open(os.path.join(book, n), "w", encoding="utf-8") as f:
                f.write(c)
        os.makedirs(os.path.join(self.lib, ".golden", "kitap-2"))  # seri sanılmamalı
        with open(os.path.join(self.lib, ".golden", "kitap-2", "001-x.json"), "w") as f:
            f.write("{}")

    def test_find_series_dir_ignores_dot_dirs_and_unknown_slug(self):
        self.assertTrue(rr.find_series_dir(self.lib, "kitap-2").endswith(os.path.join("seri", "kitap-2")))
        with self.assertRaises(SystemExit):
            rr.find_series_dir(self.lib, "yok")

    def test_rebuild_uses_dictionary_titles_in_nav(self):
        out = os.path.join(self.tmp, "kitap-2_tr.epub")
        rr.rebuild_epub("kitap-2", self.lib, self.orig, out)
        with zipfile.ZipFile(out) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.namelist()[0], "mimetype")
            ncx = next(n for n in z.namelist() if n.endswith(".ncx"))
            titles = re.findall(r"<text>(.*?)</text>", z.read(ncx).decode())
        self.assertIn("Bölüm 1: Şafak", titles)
        self.assertIn("Çevirmen Notları", titles)
        self.assertIn("Telif Hakkı", titles)
        self.assertFalse([t for t in titles if "Translator" in t or t == "Copyright"], titles)


if __name__ == "__main__":
    unittest.main(verbosity=2)
