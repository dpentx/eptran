"""
lib/epub_patch.py testleri: yerinde bölüm değişimi, zip düzeni, convert.py ile gövde eşliği.

Çalıştır (repo kökünden):  python scripts/tests/test_epub_patch.py
"""
import os
import re
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import epub_patch as ep  # noqa: E402

HEAD = ("<?xml version='1.0' encoding='utf-8'?>\n<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="tr" xml:lang="tr">\n  <head>\n'
        "    <title>{t}</title>\n  </head>\n  ")


def chapter_xhtml(title, paras):
    body = "\n".join(f"<p>{p}</p>" for p in paras)
    return HEAD.format(t=title) + f"<body><h1>{title}</h1>\n  {body}\n</body>\n</html>\n"


def make_epub(path, with_image=True):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", "<container/>", compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("EPUB/content.opf", "<package/>", compress_type=zipfile.ZIP_DEFLATED)
        if with_image:
            z.writestr("EPUB/Images/cover.jpg", b"\xff\xd8binary", compress_type=zipfile.ZIP_STORED)
        z.writestr("EPUB/Text/chapter_001.xhtml", chapter_xhtml("Bölüm 1: A", ["bir", "iki"]),
                   compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("EPUB/Text/chapter_002.xhtml", chapter_xhtml("Bölüm 2: B", ["üç", "dört"]),
                   compress_type=zipfile.ZIP_DEFLATED)


class PatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eptran-epub-test-")
        self.src = os.path.join(self.tmp, "in.epub")
        self.dst = os.path.join(self.tmp, "out.epub")
        make_epub(self.src)

    def test_only_target_chapter_changes_and_layout_is_kept(self):
        patched = ep.patch_epub(self.src, self.dst, {2: ("Bölüm 2: B", "yeni bir\n\nikinci paragraf")})
        self.assertEqual(patched, [2])
        with zipfile.ZipFile(self.src) as a, zipfile.ZipFile(self.dst) as b:
            self.assertEqual(a.namelist(), b.namelist())                  # sıra aynı
            self.assertEqual(b.namelist()[0], "mimetype")                 # mimetype ilk
            self.assertEqual(b.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
            for name in a.namelist():
                if name != "EPUB/Text/chapter_002.xhtml":
                    self.assertEqual(a.read(name), b.read(name), name)    # diğerleri aynen
                self.assertEqual(a.getinfo(name).compress_type, b.getinfo(name).compress_type, name)
            new = b.read("EPUB/Text/chapter_002.xhtml").decode()
            self.assertIn("<p>yeni bir</p>\n<p>ikinci paragraf</p>", new)
            self.assertIn("<title>Bölüm 2: B</title>", new)              # head dokunulmaz
            self.assertNotIn("üç", new)
            self.assertIsNone(b.testzip())

    def test_missing_chapter_raises_and_writes_nothing_silently(self):
        with self.assertRaises(ValueError):
            ep.patch_epub(self.src, self.dst, {9: ("x", "y")})

    def test_patch_is_idempotent(self):
        ep.patch_epub(self.src, self.dst, {1: ("Bölüm 1: A", "bir\n\niki")})
        again = os.path.join(self.tmp, "again.epub")
        ep.patch_epub(self.dst, again, {1: ("Bölüm 1: A", "bir\n\niki")})
        with zipfile.ZipFile(self.dst) as a, zipfile.ZipFile(again) as b:
            for n in a.namelist():
                self.assertEqual(a.read(n), b.read(n), n)


class ParityTest(unittest.TestCase):
    """body_to_html, convert.text_to_xhtml'in gövde mantığıyla birebir aynı kalmalı."""

    def test_matches_convert_text_to_xhtml(self):
        try:
            import convert
        except Exception as e:  # ebooklib/bs4 yoksa
            self.skipTest(f"convert import edilemedi: {e}")
        bodies = [
            "Düz paragraf.\nİkinci satır aynı paragraf.\n\nYeni paragraf.",
            "## Alt başlık\n\nMetin [EPUB_IMAGE:Insert1.jpg] sonra.\n\n# Bir başlık\n\nSon.",
            "  boşluklu  \n\n\n\nçok boş satır\n\n",
        ]
        for body in bodies:
            full = convert.text_to_xhtml("Başlık", body)
            inner = re.search(r"<body>(.*)</body>", full, re.DOTALL).group(1)
            self.assertEqual(inner.strip(), ep._new_body_inner("Başlık", body).strip(), body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
