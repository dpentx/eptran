"""Kitap düzeyi review anahtarlar kilitliyken (Aralık 2026).

knh-3'ün review'u 394 sn'lik bir kilit yüzünden durdu ve translate.yml'in 6 saatlik taramasını
beklemeye başladı; sıradaki kitap da onunla birlikte bekledi. Artık kısa kilitte iş içinde
beklenir, uzun kilitte durum "paused" olur ve queue-retry.yml review'u kilit açılınca sürdürür.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import review  # noqa: E402
from lib import groq_client as gc  # noqa: E402
from lib import review_fix  # noqa: E402


class ReviewLockWaitTest(unittest.TestCase):
    def setUp(self):
        self.now, self.slept = 1000.0, []

    def clock(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s

    def runner(self, waits, result=True):
        waits = list(waits)

        def run():
            if waits:
                raise gc.AllKeysLockedError(waits.pop(0))
            return result
        return run

    def test_kisa_kilitte_bekleyip_surer(self):
        out = review._review_waiting_for_locks(self.runner([394]), deadline=1000 + 3000,
                                               fname="004.txt", sleep=self.sleep, now=self.clock)
        self.assertTrue(out)
        self.assertEqual(self.slept, [399])

    def test_uzun_kilit_cagirana_kalir(self):
        with self.assertRaises(gc.AllKeysLockedError):
            review._review_waiting_for_locks(self.runner([review.INLINE_LOCK_WAIT + 1]), deadline=10 ** 9,
                                             fname="x", sleep=self.sleep, now=self.clock)
        self.assertEqual(self.slept, [])

    def test_zaman_butcesi_yetmezse_beklemez(self):
        with self.assertRaises(gc.AllKeysLockedError):
            review._review_waiting_for_locks(self.runner([600]), deadline=1000 + 700,
                                             fname="x", sleep=self.sleep, now=self.clock)
        self.assertEqual(self.slept, [])

    def test_is_akisi_review_icin_yeniden_tetikleyebilir(self):
        path = os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows", "queue-retry.yml")
        with open(path, encoding="utf-8") as f:
            wf = f.read()
        self.assertIn("queue-worker.yml|review.yml) ;;", wf)
        self.assertIn('gh workflow run "$WORKFLOW"', wf)


if __name__ == "__main__":
    unittest.main()


class ReviewCheckpointOnLockTest(unittest.TestCase):
    """Kilit beklemesinden sonra dosya BAŞTAN taranmasın (knh-3, 24 Aralık: 8. dosya iki kez 0. paragraftan
    başladı, düzeltilmiş paragraflar yeniden modele gitti)."""

    PARAS = ["Bir ENG.", "İki ENG.", "Üç ENG.", "Dört."]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ckpt = os.path.join(self.tmp.name, ".review_checkpoint_008.txt.json")
        self.sent = []
        patches = [
            mock.patch.object(review_fix.english_detector, "find",
                              side_effect=lambda t: ["ENG"] if "ENG" in t else []),
            mock.patch.object(review_fix, "_flush_and_commit"),
            mock.patch.object(review_fix.dictionary, "flush"),
            mock.patch.object(review_fix.dictionary, "mark_known"),
            mock.patch("subprocess.run"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def fixer(self, fail_on=None):
        calls = {"n": 0}

        def fix(paragraph, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == fail_on:
                raise gc.AllKeysLockedError(300)
            self.sent.append(paragraph)
            return paragraph.replace("ENG", "düzeltildi")
        return fix

    def run_fix(self, fixer):
        with mock.patch.object(review_fix, "fix_paragraph", side_effect=fixer):
            return review_fix.fix_text("\n\n".join(self.PARAS), [], [0], {"characters": {}, "terms": {}},
                                       checkpoint_path=self.ckpt)

    def test_kilitte_checkpoint_yazilir_ve_kaldigi_yerden_surer(self):
        with self.assertRaises(gc.AllKeysLockedError):
            self.run_fix(self.fixer(fail_on=2))
        with open(self.ckpt, encoding="utf-8") as f:
            ckpt = json.load(f)
        self.assertEqual(ckpt["done_idx"], 1)
        self.assertEqual(ckpt["result"], ["Bir düzeltildi."])

        self.sent.clear()
        text, done = self.run_fix(self.fixer())
        self.assertTrue(done)
        self.assertEqual(self.sent, ["İki ENG.", "Üç ENG."])   # ilk paragraf yeniden gitmedi
        self.assertEqual(text, "Bir düzeltildi.\n\nİki düzeltildi.\n\nÜç düzeltildi.\n\nDört.")
        self.assertFalse(os.path.exists(self.ckpt))

    def test_bekleyip_yeniden_deneme_ayni_dosyayi_bastan_taramaz(self):
        fixers = [self.fixer(fail_on=3), self.fixer()]
        now = [0.0]
        out = review._review_waiting_for_locks(lambda: self.run_fix(fixers.pop(0)), deadline=10 ** 6,
                                               fname="008.txt", sleep=lambda s: None, now=lambda: now[0])
        self.assertTrue(out[1])
        self.assertEqual(self.sent, ["Bir ENG.", "İki ENG.", "Üç ENG."])   # her paragraf bir kez
