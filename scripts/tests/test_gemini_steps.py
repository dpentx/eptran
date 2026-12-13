"""
Gemini ön tanıma (lib/intake.py) ve çeviri sonu tutarlılık raporu
(scripts/consistency_report.py) testleri. Gemini sahte llm ile taklit edilir;
ağ ve anahtar gerekmez.

Çalıştırma: python scripts/tests/test_gemini_steps.py
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import intake  # noqa: E402
import consistency_report as cr  # noqa: E402

CATALOG = [{"slug": "kusuriya", "name": "Kusuriya no Hitorigoto", "aliases": [], "book_prefix": "knh"},
           {"slug": "plain-series", "name": "Plain", "aliases": [], "book_prefix": None}]


def raw(**kw):
    base = {"series_slug": "kusuriya", "series_name": "Kusuriya", "volume": 2,
            "short_prefix": None, "confidence": "high",
            "characters": {"Maomao": "Maomao"}, "terms": {"Rear Palace": "Arka Saray"},
            "style_notes": "Kısa cümleler."}
    base.update(kw)
    return base


class IntakeNormalize(unittest.TestCase):
    def test_known_series_high_confidence_uses_book_prefix(self):
        r = intake.normalize(raw(), CATALOG, None, [])
        self.assertEqual(r["series"], "kusuriya")
        self.assertEqual(r["book_slug"], "knh-2")
        self.assertEqual(r["memory"]["characters"], {"Maomao": "Maomao"})

    def test_known_series_without_prefix_uses_series_slug(self):
        r = intake.normalize(raw(series_slug="plain-series", volume=3), CATALOG, None, [])
        self.assertEqual(r["book_slug"], "plain-series-3")

    def test_known_series_medium_confidence_is_not_applied(self):
        r = intake.normalize(raw(confidence="medium"), CATALOG, None, [])
        self.assertIsNone(r["series"])
        self.assertIsNone(r["book_slug"])  # seri yoksa kısa ad de değişmez

    def test_new_series_uses_short_prefix(self):
        r = intake.normalize(raw(series_slug="mushoku-tensei", volume=3, short_prefix="mt",
                                 confidence="medium"), CATALOG, None, [])
        self.assertEqual(r["series"], "mushoku-tensei")
        self.assertEqual(r["book_slug"], "mt-3")

    def test_new_series_low_confidence_is_ignored(self):
        r = intake.normalize(raw(series_slug="mushoku-tensei", confidence="low"), CATALOG, None, [])
        self.assertIsNone(r["series"])

    def test_unknown_volume_keeps_original_name(self):
        r = intake.normalize(raw(volume=None), CATALOG, None, [])
        self.assertEqual(r["series"], "kusuriya")
        self.assertIsNone(r["book_slug"])

    def test_taken_slug_is_not_reused(self):
        r = intake.normalize(raw(), CATALOG, None, ["knh-2"])
        self.assertIsNone(r["book_slug"])

    def test_hint_series_wins_over_gemini(self):
        r = intake.normalize(raw(series_slug="mushoku-tensei", confidence="low"),
                             CATALOG, "kusuriya", [])
        self.assertEqual(r["series"], "kusuriya")
        self.assertEqual(r["book_slug"], "knh-2")

    def test_invalid_slug_and_volume_are_rejected(self):
        r = intake.normalize(raw(series_slug="Kusuriya No Hitorigoto!", volume=0), CATALOG, None, [])
        self.assertTrue(r is None or (r["series"] is None and r["book_slug"] is None))
        r = intake.normalize(raw(volume=True), CATALOG, None, [])
        self.assertIsNone(r["book_slug"])

    def test_memory_is_sanitized_and_capped(self):
        chars = {f"c{i}": f"C{i}" for i in range(100)}
        chars["bad"] = 5
        r = intake.normalize(raw(characters=chars, terms="nope"), CATALOG, None, [])
        self.assertEqual(len(r["memory"]["characters"]), intake.MAX_CHARACTERS)
        self.assertNotIn("bad", r["memory"]["characters"])
        self.assertEqual(r["memory"]["terms"], {})

    def test_nothing_useful_returns_none(self):
        self.assertIsNone(intake.normalize(raw(series_slug=None, volume=None, characters={}, terms={}),
                                           CATALOG, None, []))
        self.assertIsNone(intake.normalize("not a dict", CATALOG, None, []))


class IntakeRun(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.tmp = tempfile.mkdtemp()
        os.chdir(self.tmp)
        os.makedirs("series")
        with open("series/kusuriya.json", "w", encoding="utf-8") as f:
            json.dump({"series": "Kusuriya", "book_prefix": "knh", "aliases": ["Apothecary"]}, f)
        with open("series/kusuriya.suggested.json", "w", encoding="utf-8") as f:
            json.dump({"new_notes": []}, f)
        self.chapters = [{"title": "Prologue", "text": "word " * 800},
                         {"title": "Chapter 1", "text": "x" * 3000}]

    def tearDown(self):
        os.chdir(self.old)

    def test_run_with_fake_llm_applies_result(self):
        seen = {}

        def llm(system, user):
            seen["user"] = json.loads(user)
            return "```json\n" + json.dumps(raw()) + "\n```"
        r = intake.run(self.chapters, {"title": "The Apothecary Diaries 2"}, "x.epub", None, [], llm=llm)
        self.assertEqual(r["book_slug"], "knh-2")
        slugs = [c["slug"] for c in seen["user"]["bilinen_seriler"]]
        self.assertEqual(slugs, ["kusuriya"])  # .suggested.json katalogda olmamalı
        self.assertIn("Chapter 1", seen["user"]["bolum_basliklari"])

    def test_run_is_fail_soft(self):
        self.assertIsNone(intake.run(self.chapters, {}, "x.epub", None, [], llm=lambda s, u: None))
        self.assertIsNone(intake.run(self.chapters, {}, "x.epub", None, [], llm=lambda s, u: "not json"))


class Consistency(unittest.TestCase):
    CHAPTERS = [(1, "Bir", "Maomao kapıyı açtı. Jinshi gülümsedi ve Matron geldi."),
                (2, "İki", "Mao Mao odaya girdi. Jinshi sessizdi.")]

    def test_only_issues_with_real_quotes_are_kept(self):
        def llm(system, user):
            return json.dumps({"issues": [
                {"bolum": 2, "tur": "TUTARSIZ_AD", "alinti": "Mao Mao odaya girdi",
                 "sorun": "Ad farklı yazılmış", "oneri": "Maomao"},
                {"bolum": 1, "tur": "INGILIZCE_KALINTI", "alinti": "Matron geldi",
                 "sorun": "Çevrilmemiş", "oneri": "Matron'un"},
                {"bolum": 1, "tur": "ANLAM", "alinti": "böyle bir cümle yok", "sorun": "uydurma"},
                {"bolum": 9, "tur": "ANLAM", "alinti": "Maomao", "sorun": "olmayan bölüm"}]})
        issues, done, total, quota = cr.analyze(self.CHAPTERS, "", llm)
        self.assertEqual([(i["bolum"], i["tur"]) for i in issues],
                         [(1, "INGILIZCE_KALINTI"), (2, "TUTARSIZ_AD")])
        self.assertEqual((done, total, quota), (1, 1, False))

    def test_quota_exhaustion_gives_partial_report(self):
        calls = {"n": 0}

        def llm(system, user):
            calls["n"] += 1
            return json.dumps({"issues": []}) if calls["n"] == 1 else None
        big = [(i, f"B{i}", "a" * 50_000) for i in range(1, 5)]  # birden çok grup
        issues, done, total, quota = cr.analyze(big, "", llm)
        self.assertTrue(quota)
        self.assertEqual(done, 1)
        self.assertGreater(total, 1)
        out = cr.render("kitap", issues, done, total, quota)
        self.assertIn(cr.MARKER, out)
        self.assertIn("kısmi", out)

    def test_time_budget_stops_before_next_group_with_partial_report(self):
        calls = {"n": 0}

        def llm(system, user):
            calls["n"] += 1
            return json.dumps({"issues": []})
        big = [(i, f"B{i}", "a" * 50_000) for i in range(1, 5)]
        issues, done, total, stopped = cr.analyze(big, "", llm, budget=0)  # bütçe daha baştan dolu
        self.assertEqual((calls["n"], done, stopped), (0, 0, "time"))
        out = cr.render("kitap", issues, done, total, stopped)
        self.assertIn("Süre bütçesi doldu", out)
        self.assertNotIn("günlük kotası", out)

    def test_quota_reason_is_distinguished_from_time(self):
        issues, done, total, stopped = cr.analyze(self.CHAPTERS, "", lambda s, u: None)
        self.assertEqual(stopped, "quota")
        self.assertIn("günlük kotası", cr.render("k", issues, done, total, stopped))

    def test_group_count_is_bounded(self):
        many = [(i, f"B{i}", "a" * 30_000) for i in range(1, 60)]
        self.assertLessEqual(len(cr._groups(many)), cr.MAX_GROUPS + 1)

    def test_render_empty_and_with_issues(self):
        self.assertIn("bulgu çıkmadı", cr.render("k", [], 1, 1, False))
        txt = cr.render("k", [{"bolum": 3, "tur": "ANLAM", "alinti": "x", "sorun": "s", "oneri": "o"}], 1, 1, False)
        self.assertIn("Bölüm 3", txt)
        self.assertIn("hiçbir dosya değiştirilmedi", txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
