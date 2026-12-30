"""extract_epub satır içi etiketlerde (italik, kalın, span, bağlantı) paragrafı bölmez.

Eskiden get_text(separator="\\n") her metin düğümünün arasına satır sonu koyuyordu:
<p>Önce <i>italik</i> sonra.</p> üç satıra bölünüyor, kısa satırlar şiir sanılıp
birleştirilmiyor, model bölünmeyi aynen çeviriyor, ciltleme de her birini <br/>'a
çeviriyordu (knh-8'de 254 kırık satır). Bu testler <br/> ile yazılmış dizelerin ve
görsel yer tutucularının yerinde kaldığını da sabitler.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _yardimci import GeciciKlasorTestCase  # noqa: E402

from ebooklib import epub  # noqa: E402

import translate  # noqa: E402

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")

FILLER = " ".join(["The herbs were sorted by colour, smell and the season they were picked in."] * 5)


def _make_epub(path):
    book = epub.EpubBook()
    book.set_identifier("test-satir-ici")
    book.set_title("Test")
    book.set_language("en")
    book.add_item(epub.EpubItem(uid="pic", file_name="Images/pic.png", media_type="image/png", content=PNG))
    ch = epub.EpubHtml(title="Chapter 1", file_name="Text/ch1.xhtml", lang="en")
    ch.content = (
        "<html><body>"
        "<h1>Chapter 1: <i>The</i> Title</h1>"
        "<p>He said it was <i>very</i> important, <em>to him</em>.</p>"
        '<p><span class="a">First</span><span class="b">Second</span> word, <a href="#n1"><b>linked</b></a> too.</p>'
        "<p>Line one<br/>Line two</p>"
        '<p><img src="../Images/pic.png" alt=""/></p>'
        f"<p>Last paragraph. {FILLER}</p>"
        "</body></html>"
    )
    book.add_item(ch)
    book.toc = [ch]
    book.spine = [ch]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(path, book)


class EpubSatirIciTest(GeciciKlasorTestCase):
    def setUp(self):
        super().setUp()
        self.path = str(self.tmp_path / "kitap.epub")
        _make_epub(self.path)
        chapters, self.images, _ = translate.extract_epub(self.path)
        self.assertEqual(len(chapters), 1)
        self.chapter = chapters[0]
        self.lines = self.chapter["text"].split("\n")

    def test_italik_paragrafi_bolmez(self):
        self.assertIn("He said it was very important, to him.", self.lines)

    def test_span_ve_baglanti_paragrafi_bolmez(self):
        self.assertIn("FirstSecond word, linked too.", self.lines)

    def test_br_dizesi_korunur(self):
        self.assertIn("Line one\nLine two", self.chapter["text"])

    def test_gorsel_yer_tutucusu_kendi_paragrafinda_kalir(self):
        name = list(self.images)[0]
        self.assertIn(f"\n\n[EPUB_IMAGE:{name}]\n\n", self.chapter["text"])

    def test_baslik_ilk_satirla_ayni(self):
        # qa_audit._strip_leading_title ilk satırı başlıkla birebir karşılaştırır.
        self.assertEqual(self.chapter["title"], "Chapter 1: The Title")
        self.assertEqual(self.lines[0], "Chapter 1: The Title")

    def test_paragraf_icinde_tek_satir_sonu_kalmaz(self):
        paras = [p for p in self.chapter["text"].split("\n\n") if p.strip()]
        kirik = [p for p in paras if "\n" in p and not p.startswith("Line one")]
        self.assertEqual(kirik, [])


if __name__ == "__main__":
    unittest.main()
