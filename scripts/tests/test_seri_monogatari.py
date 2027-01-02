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

    def test_adlar_cevrilmez_miss_mister_san_olur(self):
        # Repo sahibinin tercihleri (2 Ocak 2027): "aberration" → "tuhaflık", İngilizce baskının Miss/Mister'ı
        # (Japoncadaki -san) → "-san", "Black Hanekawa" olduğu gibi.
        data = series.load("monogatari")
        chars = data["characters"]
        for en, tr in chars.items():
            if en.split()[0] in ("Miss", "Mister", "Missus"):
                self.assertEqual(tr, en.split(" ", 1)[1] + "-san", en)  # Miss H → H-san de
            elif en not in ("Cat", "Tiger"):
                self.assertEqual(tr, en, "adlar çevrilmez")
        self.assertEqual((chars["Cat"], chars["Tiger"]), ("Kedi", "Kaplan"))
        self.assertEqual(chars["Black Hanekawa"], "Black Hanekawa")
        self.assertEqual(data["terms"]["aberration"], "tuhaflık")

    def test_hitap_tablosu_gecerli_ve_notlar_ilgili_parcaya_girer(self):
        import json
        from lib import memory as mem
        with open(os.path.join(SERIES_DIR, "monogatari.json"), encoding="utf-8") as f:
            raw = json.load(f)
        data = series.load("monogatari")
        self.assertEqual(len(data["hitap"]), len(raw["hitap"]), "hiçbir hitap satırı elenmemeli")
        m = series.apply_overlay({"characters": {}, "terms": {}}, data)
        ctx = mem.build_context(m, source_text="Miss Senjogahara said the aberration was a Cat. Hanekawa nodded.")
        self.assertIn("Miss Senjogahara → Senjogahara-san", ctx)
        self.assertIn("aberration → tuhaflık", ctx)
        self.assertIn("'Kedi' ve 'Kaplan'", ctx)
        self.assertIn("Hanekawa → Senjogahara: sen", ctx)
        self.assertNotIn("Oshino → Hanekawa", ctx, "ilgisiz çift girmez")
        ctx = mem.build_context(m, source_text="I told Miss H. about Mr. Samsa.")
        self.assertIn("Miss H → H-san", ctx)
        self.assertIn("'Mr. Samsa' → 'Bay Samsa'", ctx, "Batılı adlar kural dışı")


if __name__ == "__main__":
    unittest.main()
