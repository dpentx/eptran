"""series/monogatari.json: Monogatari ciltleri dosya adından tanınır ve kısa ad her ciltte "mono-<cilt>" olur.
Seri dosyası yokken kısa adı Gemini öneriyordu: Kara "mono-7" oldu, Beyaz başka bir önek alabilirdi. Beyaz'ın
epub başlığında yazım hatası var ("NEKOMONOKATARI WHITE"); tanıma dosya adına dayanıyor."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import intake, series  # noqa: E402

SERIES_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "series")
AUTHOR = "Nisioisin, Illustrated by Vofan"


class MonogatariSeriTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"EPTRAN_SERIES_DIR": os.path.abspath(SERIES_DIR)})
        p.start()
        self.addCleanup(p.stop)

    def test_iki_cilt_de_taninir_diger_seriler_karismaz(self):
        for title, fname in (
            ("NEKOMONOGATARI (BLACK)", "Monogatari Series v07 - NEKOMONOGATARI (BLACK) [Vertical] [LuCaZ].epub"),
            ("NEKOMONOKATARI WHITE", "Monogatari Series v08 - NEKOMONOGATARI (WHITE) [Vertical] [LuCaZ].epub"),
        ):
            self.assertEqual(series.detect_from_metadata(title, AUTHOR, fname), "monogatari", title)
        self.assertEqual(series.detect_from_metadata("The Apothecary Diaries", "Natsu Hyuuga", "knh-17.epub"),
                         "kusuriya")

    def test_kisa_ad_gemini_baska_onek_onerse_de_mono(self):
        raw = {"series_slug": "monogatari", "volume": 8, "short_prefix": "neko", "confidence": "medium"}
        self.assertEqual(intake.normalize(raw, intake._catalog(), "monogatari", ["mono-7"])["book_slug"], "mono-8")

    def test_adlar_oldugu_gibi(self):
        data = series.load("monogatari")
        self.assertTrue(data["characters"])
        self.assertTrue(all(k == v for k, v in data["characters"].items()), "adlar çevrilmez")


if __name__ == "__main__":
    unittest.main()
