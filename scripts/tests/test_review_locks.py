"""Kitap düzeyi review anahtarlar kilitliyken (Aralık 2026).

knh-3'ün review'u 394 sn'lik bir kilit yüzünden durdu ve translate.yml'in 6 saatlik taramasını
beklemeye başladı; sıradaki kitap da onunla birlikte bekledi. Artık kısa kilitte iş içinde
beklenir, uzun kilitte durum "paused" olur ve queue-retry.yml review'u kilit açılınca sürdürür.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import review  # noqa: E402
from lib import groq_client as gc  # noqa: E402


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
