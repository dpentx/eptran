"""Çeviri kalıbı ölçümü (lib/style_metrics.py, scripts/style_report.py) ve çeviri istemindeki kural.

Ayar Aralık 2026'da elle düzeltilmiş ciltlerle hattın ham çıktısı karşılaştırılarak yapıldı (modülün
belgesine bakın). Buradaki cümleler o metinlerden değil, sınama için yazılmış örneklerdir.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import consistency_report as cr  # noqa: E402
import style_report  # noqa: E402
import translate  # noqa: E402
from lib import fewshot, groq_client as gc  # noqa: E402
from lib import style_metrics as sm  # noqa: E402

FILLER = "Kadın pencereden bahçeye baktı ve uzun süre öylece bekledi. "   # 10 kelime


def chapter(no: int, title: str, body: str) -> tuple:
    return (no, title, f"# {title}\n\nBölüm {no}: Deneme\n\n{body}")


class CountTest(unittest.TestCase):
    def test_bes_kalip_sayilir(self):
        text = ("Eğer gelirsen haber ver. Büyük bir güce sahipti. Bilgiye sahip olmak iyidir. "
                "Mektup hizmetçi tarafından getirildi. Sessiz bir şekilde yürüdü. "
                "Görünüşe göre yağmur yağacak.")
        words, found = sm.count(text)
        self.assertEqual(dict(found), {"EGER": 1, "SAHIP": 2, "TARAFINDAN": 1, "SEKILDE": 1, "GORUNUSE": 1})
        self.assertEqual(words, 24)

    def test_dogal_kullanimlar_sayilmaz(self):
        text = ("Ev sahibi kapıyı açtı. Kızına sahip çıktı. Adam öbür tarafından geldi. "
                "Tuhaf bir şekilde sessizdi. Ama bir şekilde kaçtı. Bir şekilde kurtuldu.")
        self.assertEqual(sum(sm.count(text)[1].values()), 0)

    def test_buyuk_harf_ve_turkce_i(self):
        _, found = sm.count("EĞER İSTERSEN gel. Görünüşe Göre kimse yok.")
        self.assertEqual((found["EGER"], found["GORUNUSE"]), (1, 1))

    def test_kesme_isaretli_ad_tek_kelime(self):
        self.assertEqual(sm.count("Jinshi’nin elleri soğuktu.")[0], 3)

    def test_yogunluk(self):
        self.assertEqual(sm.density(2000, sm.Counter({"EGER": 3, "SAHIP": 1})), 2.0)
        self.assertEqual(sm.density(0, sm.Counter()), 0.0)


class BookStatsTest(unittest.TestCase):
    def test_on_arka_sayfa_ve_kisa_bolum_atlanir(self):
        long_body = FILLER * 40 + "Eğer gelirse kaçarız. Sessiz bir şekilde bekledi."
        chapters = [
            chapter(1, "Chapter 1: Başlangıç", long_body),
            chapter(2, "Translator's Notes", long_body),        # çevirmen notu: hikâye değil
            chapter(3, "Chapter 2: Kısa", FILLER * 5),            # 50 kelime: yoğunluk anlamsız
        ]
        st = sm.book_stats(chapters)
        self.assertEqual([r[0] for r in st["chapters"]], [1])
        self.assertEqual(st["skipped"], 2)
        self.assertEqual(st["found"]["EGER"] + st["found"]["SEKILDE"], 2)
        self.assertAlmostEqual(st["density"], 2000 / st["words"])

    def test_rapor_bolumu(self):
        chapters = [chapter(1, "Chapter 1", FILLER * 40 + "Eğer gelirse kaçarız."),
                    chapter(2, "Chapter 2", FILLER * 40 + "Eğer gelirse. Eğer giderse. Görünüşe göre öyle.")]
        out = sm.section(chapters)
        self.assertIn("#### Çeviri kalıpları (kotasız)", out)
        self.assertIn("“eğer” (koşul eki çoğu zaman yeter): 3", out)
        self.assertIn("“görünüşe göre”: 1", out)
        self.assertNotIn("tarafından”", out.split("En yoğun")[0].split("_\n")[-1])   # sıfır olan yazılmaz
        self.assertIn("En yoğun bölümler: 2 (", out)
        self.assertRegex(out, r"\*\*\d+,\d\*\*")                  # ondalık virgülle
        self.assertEqual(sm.section([]), "")

    def test_kaynak_metin_alintilanmaz(self):
        body = FILLER * 40 + "Eğer gizli cümle buradaysa kimse görmesin."
        out = sm.section([chapter(1, "Chapter 1", body)])
        self.assertNotIn("gizli cümle", out)


class StyleReportCliTest(unittest.TestCase):
    def test_calisma_ve_yayin_bicimi_okunur(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "001_knh-x.txt"), "w", encoding="utf-8") as f:
                f.write("# Chapter 1\n\nBölüm 1: Deneme\n\n" + FILLER * 40 + "Eğer gelirse.")
            with open(os.path.join(d, "002.txt"), "w", encoding="utf-8") as f:
                f.write("Bölüm 2: Deneme\n\n" + FILLER * 40 + "Sessiz bir şekilde.")
            with open(os.path.join(d, "memory.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            rows = style_report.read_dir(d)
            self.assertEqual([r[0] for r in rows], [1, 2])
            self.assertEqual(rows[0][1], "Chapter 1")
            st = sm.book_stats(rows)
            self.assertEqual((st["found"]["EGER"], st["found"]["SEKILDE"]), (1, 1))
            with mock.patch("builtins.print") as p:
                self.assertEqual(style_report.main([d, "--chapters"]), 0)
            printed = "\n".join(str(c.args[0]) for c in p.call_args_list)
            self.assertIn("2 bölüm", printed)
            self.assertNotIn("Kadın pencereden", printed)     # metin yazdırılmaz


class ConsistencyReportTest(unittest.TestCase):
    def test_gemini_yokken_raporda_kalip_bolumu(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "output", "knh-x"))
            for no in (1, 2):
                with open(os.path.join(d, "output", "knh-x", f"00{no}_knh-x.txt"), "w", encoding="utf-8") as f:
                    f.write(f"# Chapter {no}\n\nBölüm {no}: Deneme\n\n" + FILLER * 40 + "Eğer gelirse.")
            cwd = os.getcwd()
            os.chdir(d)
            try:
                with mock.patch.object(cr, "_default_llm", return_value=None), \
                        mock.patch.object(cr, "deterministic_section", return_value=""), \
                        mock.patch("lib.source_checks.section", return_value=""), \
                        mock.patch("sys.argv", ["consistency_report.py", "knh-x", "--out", "r.md"]), \
                        mock.patch("builtins.print"):
                    self.assertEqual(cr.main(), 0)
                with open("r.md", encoding="utf-8") as f:
                    report = f.read()
            finally:
                os.chdir(cwd)
        self.assertIn("çeviri kalıpları", report)
        self.assertIn("#### Çeviri kalıpları (kotasız)", report)
        self.assertIn("“eğer” (koşul eki çoğu zaman yeter): 2", report)


class TranslatePromptTest(unittest.TestCase):
    ROOT = os.path.join(os.path.dirname(__file__), "..", "..")

    def setUp(self):
        self._cwd = os.getcwd()
        os.chdir(self.ROOT)      # fewshot.json göreli okunuyor

    def tearDown(self):
        os.chdir(self._cwd)

    def prompts(self):
        seen = []

        def fake_call(clients, key_index, system_msg, user_msg, **kw):
            seen.append(system_msg)
            return "TAMAM"
        with mock.patch.object(gc, "call", side_effect=fake_call):
            translate.translate_chapter({"title": "Ch", "text": "If he had come, it was said by her."},
                                        [], [0], "", "", 0, 1)
            translate.refine_translation("If he had come.", "Gelseydi.", [], [0], "Ch")
        return seen

    def test_ornekler_yalnizca_ceviri_isteminde(self):
        ceviri, gozden = self.prompts()
        for _, target in fewshot.pick_examples():
            self.assertIn(target, ceviri)
            self.assertNotIn(target, gozden)
        self.assertNotIn("9. İngilizce kalıpları kopyalama", ceviri)   # ölçümde işe yaramadı (knh-04: 3,92)
        self.assertNotIn("okunabilirlikten önemli değil", ceviri)      # eski çelişkili 8. kural
        with mock.patch.dict(os.environ, {"EPTRAN_FEWSHOT": "0"}):
            self.assertNotIn("ÖRNEK ÇEVİRİLER", self.prompts()[0])

    def test_ornekler_altin_sette_degil_ve_kalipsiz(self):
        with open(os.path.join("eval", "gold", "ozgun-sahneler.jsonl"), encoding="utf-8") as f:
            gold = [json.loads(line) for line in f if line.strip()]
        self.assertGreaterEqual(len(gold), 10)
        for item in gold:
            self.assertEqual(sum(sm.count(item["reference"])[1].values()), 0, item["id"])
            self.assertEqual(item["source"].count("\n\n"), item["reference"].count("\n\n"), item["id"])
        examples = fewshot.pick_examples()
        self.assertTrue(examples)
        for source, target in examples:
            self.assertEqual(sum(sm.count(target)[1].values()), 0)
            self.assertFalse(any(source in g["source"] or source == g["source"] for g in gold))


if __name__ == "__main__":
    unittest.main(verbosity=2)
