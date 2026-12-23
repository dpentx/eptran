"""Epub kitaplarda görseller dala yazılmaz: ciltleme onları orijinal epub'tan çözer (convert._placeholder_images).

translate.extract_epub görselleri belirlenimci adlarla ([EPUB_IMAGE:img_001.png] ...) yer tutucuya
çevirir; ciltlemede aynı orijinalden aynı adlar yeniden üretilir. Bu testler zincirin iki ucunun
aynı adları ürettiğini ve PDF dışında images/ yazılmadığını sabitler.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ebooklib import epub  # noqa: E402

import convert  # noqa: E402
import translate  # noqa: E402
from lib.epub_patch import image_names  # noqa: E402

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def _make_epub(path):
    book = epub.EpubBook()
    book.set_identifier("test-gorsel")
    book.set_title("Test")
    book.set_language("en")
    book.add_item(epub.EpubItem(uid="pic", file_name="Images/pic.png", media_type="image/png", content=PNG))
    chapters = []
    for i in (1, 2):
        ch = epub.EpubHtml(title=f"Chapter {i}", file_name=f"Text/ch{i}.xhtml", lang="en")
        img = '<p><img src="../Images/pic.png" alt=""/></p>' if i == 1 else ""
        # extract_epub 300 karakterden kısa sayfaları bölüm saymaz (yalnızca görsel olan sayfaları
        # ciltleme orijinalden olduğu gibi kopyalar); bu yüzden gövde yeterince uzun.
        filler = " ".join(["The herbs were sorted by colour, smell and the season they were picked in."] * 5)
        ch.content = (f"<html><body><h1>Chapter {i}</h1><p>First paragraph of chapter {i}. {filler}</p>"
                      f"{img}<p>Second paragraph of chapter {i}. {filler}</p></body></html>")
        book.add_item(ch)
        chapters.append(ch)
    book.toc = chapters
    book.spine = chapters
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(path, book)


class EpubImagesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "kitap.epub")
        _make_epub(self.path)

    def test_yer_tutucu_ve_cozumleme_ayni_adi_uretir(self):
        chapters, images, _ = translate.extract_epub(self.path)
        placeholders = [n for c in chapters for n in image_names(c["text"])]
        self.assertEqual(placeholders, list(images), "gövdedeki yer tutucu ile görsel adı aynı olmalı")
        name = placeholders[0]
        self.assertEqual(images[name], PNG)
        # Ciltleme: çevrilmiş bölümlerde aynı yer tutucu → görsel orijinal epub'tan, bayt bayt aynı.
        translated = [{"body": f"Türkçe paragraf.\n\n[EPUB_IMAGE:{name}]\n\nİkinci paragraf."}]
        self.assertEqual(convert._placeholder_images(translated, self.path), {name: PNG})

    def test_yer_tutucu_yoksa_hicbir_sey_yapilmaz(self):
        self.assertEqual(convert._placeholder_images([{"body": "Düz metin."}], self.path), {})
        self.assertEqual(convert._placeholder_images([{"body": "[EPUB_IMAGE:img_001.png]"}], None), {})

    def test_orijinalde_olmayan_ad_atlanir(self):
        got = convert._placeholder_images([{"body": "[EPUB_IMAGE:img_999.png]"}], self.path)
        self.assertEqual(got, {})

    def test_images_klasoru_yalnizca_pdf_icin_yazilir(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "translate.py"), encoding="utf-8").read()
        self.assertIn('if images and file_ext == ".pdf":', src)


if __name__ == "__main__":
    unittest.main()
