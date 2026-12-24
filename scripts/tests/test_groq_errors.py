"""Kalıcı ve geçici API hataları (Aralık 2026).

Eskiden 413/429 dışındaki her hata 30 sn arayla sonsuza dek AYNI key'de yeniden deneniyordu:
iptal edilmiş bir anahtar (401) ya da var olmayan model (404) işi 20 dakikalık zaman aşımına kadar
kilitler, kendini yeniden tetikleyemeyen işçi zinciri koparırdı.
"""
import os
import sys
import types
import unittest

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from groq import APIStatusError  # noqa: E402

from lib import groq_client as gc  # noqa: E402
from tests.test_groq_limits import FakeClient, FakeClock, ok  # noqa: E402

_REQ = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def status_error(code, message):
    return APIStatusError(f"Error code: {code} - {{'error': {{'message': '{message}'}}}}",
                          response=httpx.Response(code, request=_REQ), body=None)


class PermanentErrorTest(unittest.TestCase):
    def setUp(self):
        self._time = gc.time
        self.clock = FakeClock()
        gc.time = types.SimpleNamespace(time=self.clock.time, sleep=self.clock.sleep)
        self.log = []

    def tearDown(self):
        gc.time = self._time

    def clients(self, *scripts):
        return [{"client": FakeClient(s, self.log, i + 1), "locked_until": 0, "id": i + 1}
                for i, s in enumerate(scripts)]

    def test_gecersiz_anahtar_uzun_kilitlenir_digerine_gecilir(self):
        cl = self.clients([status_error(401, "Invalid API Key")], [ok()])
        self.assertEqual(gc.call(cl, [0], "s", "u"), "Merhaba dünya.")
        self.assertEqual([k for k, _ in self.log], [1, 2])
        self.assertEqual(cl[0]["locked_until"], 1000.0 + gc.AUTH_LOCK)

    def test_butun_anahtarlar_gecersizse_sonraya_kalir(self):
        bad = status_error(401, "Invalid API Key")
        cl = self.clients([bad], [bad])
        with self.assertRaises(gc.AllKeysLockedError):
            gc.call(cl, [0], "s", "u")
        self.assertEqual(len(self.log), 2)

    def test_gecersiz_model_ya_da_istek_hemen_birakilir(self):
        for code in (400, 404, 422):
            self.log.clear()
            cl = self.clients([status_error(code, "The model `x` does not exist in organization `org_ABC123`")],
                              [ok()])
            self.assertIsNone(gc.call(cl, [0], "s", "u"), code)
            self.assertEqual(len(self.log), 1, "aynı istek başka hesapta da reddedilir")

    def test_gecici_hata_sinirli_denenir_sonra_sonraya_kalir(self):
        boom = ConnectionError("Connection reset by peer")
        cl = self.clients([boom] * 3, [boom] * 3)
        with self.assertRaises(gc.AllKeysLockedError) as ctx:
            gc.call(cl, [0], "s", "u")
        self.assertEqual(len(self.log), gc.MAX_TRANSIENT_ERRORS + 1)
        self.assertEqual(ctx.exception.wait_seconds, gc.TRANSIENT_RETRY_SECONDS)
        self.assertEqual([k for k, _ in self.log], [1, 2, 1, 2, 1, 2], "hesaplar dönüşümlü")

    def test_gecici_hatadan_sonra_gelen_yanit_alinir(self):
        cl = self.clients([ConnectionError("reset")], [ok()])
        self.assertEqual(gc.call(cl, [0], "s", "u"), "Merhaba dünya.")


if __name__ == "__main__":
    unittest.main()
