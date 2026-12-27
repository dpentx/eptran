"""Groq token hataları ve takılan parça (knh-3, Aralık 2026).

Zinciri koparan karışıklık: 429 "dakikalık pay doldu" iletisinde de "tokens per minute" geçtiği için
"istek çok büyük" (413) sayılıyordu; beklemek yerine dört anahtar saniyeler içinde tüketildi, yanıt
payı çevirinin sığmadığı 1024'e indi, parça atlandı ve işçi yeniden denemeden çıktı. Buradaki
iletiler Groq'un gerçek biçimindedir (kuruluş kimliği uydurma).
"""
import os
import sys
import types
import unittest

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from groq import APIStatusError, RateLimitError  # noqa: E402

from lib import groq_client as gc, queue_state  # noqa: E402
import queue_nudge as qn  # noqa: E402
import queue_worker as qw  # noqa: E402
import translate  # noqa: E402

_REQ = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
_MODEL = "Request too large for model `qwen/qwen3.8-27b` in organization `org_test` service tier `on_demand`"


def too_large(requested, limit=8000):
    msg = (f"Error code: 413 - {{'error': {{'message': '{_MODEL} on tokens per minute (TPM): "
           f"Limit {limit}, Requested {requested}, please reduce your message size and try again.', "
           f"'type': 'tokens', 'code': 'rate_limit_exceeded'}}}}")
    return APIStatusError(msg, response=httpx.Response(413, request=_REQ), body=None)


def per_minute(used=6830, requested=2520, wait="2.5s"):
    msg = ("Error code: 429 - {'error': {'message': 'Rate limit reached for model `qwen/qwen3.8-27b` in "
           "organization `org_test` service tier `on_demand` on tokens per minute (TPM): "
           f"Limit 8000, Used {used}, Requested {requested}. Please try again in {wait}.', "
           "'type': 'tokens', 'code': 'rate_limit_exceeded'}}")
    return RateLimitError(msg, response=httpx.Response(429, request=_REQ), body=None)


def per_day(wait="48m42.5s"):
    msg = ("Error code: 429 - {'error': {'message': 'Rate limit reached for model `qwen/qwen3.8-27b` in "
           "organization `org_test` service tier `on_demand` on tokens per day (TPD): "
           f"Limit 500000, Used 498765, Requested 4321. Please try again in {wait}.', "
           "'type': 'tokens', 'code': 'rate_limit_exceeded'}}")
    return RateLimitError(msg, response=httpx.Response(429, request=_REQ), body=None)


def ok(text="Merhaba dünya.", finish="stop"):
    return types.SimpleNamespace(choices=[types.SimpleNamespace(
        message=types.SimpleNamespace(content=text), finish_reason=finish)])


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, s):
        self.now += s


class ScriptExhausted(BaseException):
    """Senaryo bitti: call() bunu yakalamasın (Exception değil), test takılmadan düşsün."""


class FakeClient:
    """Sırayla senaryodaki sonucu döndürür ya da istisnayı fırlatır; gelen max_completion_tokens'ı kaydeder."""

    def __init__(self, script, log, kid):
        self.script, self.log, self.kid = list(script), log, kid
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.log.append((self.kid, kw["max_completion_tokens"]))
        if not self.script:
            raise ScriptExhausted(f"key {self.kid}: senaryo bitti")
        outcome = self.script.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class ClassificationTest(unittest.TestCase):
    def test_gercek_413_cok_buyuk(self):
        self.assertTrue(gc._is_too_large_error(too_large(9734)))

    def test_dakikalik_429_cok_buyuk_degil(self):
        # Eski denetim "tokens per minute" yüzünden bunu da "çok büyük" sayıyordu.
        self.assertFalse(gc._is_too_large_error(per_minute()))

    def test_gunluk_429_cok_buyuk_degil(self):
        self.assertFalse(gc._is_too_large_error(per_day()))

    def test_eski_bicim_429_sinirdan_buyukse_cok_buyuk(self):
        e = RateLimitError("Error code: 429 - on tokens per minute (TPM): Limit 7000, Used 1607, Requested ~47333.",
                           response=httpx.Response(429, request=_REQ), body=None)
        self.assertTrue(gc._is_too_large_error(e))

    def test_sayisiz_413_ve_429(self):
        self.assertTrue(gc._is_too_large_error(
            APIStatusError("Error code: 413 - Request Entity Too Large", response=httpx.Response(413, request=_REQ), body=None)))
        self.assertFalse(gc._is_too_large_error(
            RateLimitError("Error code: 429 - tokens per minute", response=httpx.Response(429, request=_REQ), body=None)))

    def test_log_notu_sayilari_verir_kurulus_kimligini_vermez(self):
        self.assertEqual(gc._numbers_note(too_large(9734)), " (TPM: Limit 8000, Requested 9734)")
        self.assertEqual(gc._numbers_note(per_minute()), " (TPM: Limit 8000, Used 6830, Requested 2520)")
        self.assertEqual(gc._numbers_note(per_day()), " (TPD: Limit 500000, Used 498765, Requested 4321)")
        bare = Exception("Limit 1000, Requested 1868")  # pay adı yoksa yalnızca sayılar
        self.assertEqual(gc._numbers_note(bare), " (Limit 1000, Requested 1868)")
        self.assertNotIn("org_", gc._numbers_note(per_minute()))

    def test_yeni_pay_istemin_gercek_boyutundan(self):
        # istem = 9734 - 3500 = 6234; pay = 8000 - 6234 - 64
        self.assertEqual(gc._shrunk_max_out(too_large(9734), 3500), 1702)
        self.assertEqual(gc._shrunk_max_out(too_large(11000), 3500), 0)  # istem 7500: 1024 bile sığmaz
        self.assertEqual(gc._shrunk_max_out(Exception("413"), 3500), 1750)  # sayı yoksa eskisi gibi yarı
        self.assertEqual(gc._shrunk_max_out(Exception("413"), 1024), 0)


class CallTest(unittest.TestCase):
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

    def test_knh3_dakikalik_pay_dolunca_beklenir_kuculmez(self):
        cl = self.clients([per_minute(), ok()], [per_minute()])
        self.assertEqual(gc.call(cl, [0], "sistem", "metin"), "Merhaba dünya.")
        self.assertEqual(self.log, [(1, 3500), (2, 3500), (1, 3500)], "yanıt payı küçülmemeli")
        self.assertGreater(self.clock.now, 1000.0, "kilit açılana kadar beklendi")

    def test_gercek_413te_pay_istemden_hesaplanir(self):
        cl = self.clients([too_large(9734)], [too_large(9734), ok()])
        self.assertEqual(gc.call(cl, [0], "sistem", "metin"), "Merhaba dünya.")
        self.assertEqual(self.log, [(1, 3500), (2, 3500), (2, 1702)])

    def test_istem_sinira_dayaniyorsa_hemen_atlanir(self):
        cl = self.clients([too_large(11000)], [too_large(11000)])
        self.assertIsNone(gc.call(cl, [0], "sistem", "metin"))
        self.assertEqual(len(self.log), 2, "1024'e kadar boşuna denenmemeli")

    def test_kucultulmus_payda_kesik_yanit_tekrar_denenmez(self):
        cl = self.clients([too_large(9734)], [too_large(9734), ok("Yarım", finish="length")])
        self.assertIsNone(gc.call(cl, [0], "sistem", "metin"))
        self.assertEqual(len(self.log), 3)

    def test_gunluk_pay_bitince_tum_anahtarlar_kilitli(self):
        cl = self.clients([per_day()], [per_day()])
        with self.assertRaises(gc.AllKeysLockedError) as cm:
            gc.call(cl, [0], "sistem", "metin")
        self.assertGreater(cm.exception.wait_seconds, gc.MAX_ACCEPTABLE_WAIT)


class StuckPartTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.statuses, self.notes = [], [], []
        self._saved = (qw.trigger_workflow, qw.current_branch, qw.write_status, qw.notify.send)
        qw.trigger_workflow = lambda wf, **inputs: self.calls.append((wf, inputs))
        qw.current_branch = lambda: "book/knh-3"
        qw.write_status = lambda status, label="": self.statuses.append(label)
        qw.notify.send = lambda title, message, **kw: self.notes.append(title) or True

    def tearDown(self):
        qw.trigger_workflow, qw.current_branch, qw.write_status, qw.notify.send = self._saved

    def test_gecikmeli_yeniden_deneme_sonra_durur_ve_haber_verir(self):
        status = {"book": "knh-3", "status": "running", "queue_mode": True}
        wait = str(queue_state.FAILED_RETRY_SECONDS)
        for _ in range(queue_state.MAX_FAILED_RETRIES):
            qw._retry_failed_part(status, "009_01")
        self.assertEqual(self.calls, [("queue-retry.yml", {"branch": "book/knh-3", "wait_seconds": wait})]
                         * queue_state.MAX_FAILED_RETRIES)
        self.assertFalse(queue_state.halted(status))
        qw._retry_failed_part(status, "009_01")
        self.assertTrue(queue_state.halted(status))
        self.assertEqual(len(self.calls), queue_state.MAX_FAILED_RETRIES, "durunca tetikleme yok")
        self.assertEqual(self.notes, ["eptran: çeviri durdu"])
        self.assertIn("kuyruk durdu", self.statuses[-1])

    def test_baska_parca_sayaci_sifirlar_basari_temizler(self):
        status = {}
        self.assertEqual(queue_state.note_failure(status, "009_01"), 1)
        self.assertEqual(queue_state.note_failure(status, "009_01"), 2)
        self.assertEqual(queue_state.note_failure(status, "010_00"), 1)
        queue_state.clear(status)
        self.assertNotIn(queue_state.KEY, status)
        self.assertFalse(queue_state.halted(None))

    def test_basarisizlik_yolu_yeniden_denemeye_bagli(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "queue_worker.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('_retry_failed_part(status, f"{chapter_idx:03d}_{part_idx:02d}")', src)
        self.assertNotIn("Self-trigger yapılmıyor", src)
        self.assertIn("queue_state.clear(status)", src)

    def test_883_kelimelik_parca_bolunur(self):
        import tempfile
        d = tempfile.mkdtemp()
        run = qw.subprocess.run
        qw.subprocess.run = lambda *a, **k: None
        try:
            text = "\n\n".join(" ".join(["kelime"] * 98) + "." for _ in range(9))  # 882 kelime + 9
            with open(os.path.join(d, "000_00.txt"), "w", encoding="utf-8") as f:
                f.write(text)
            self.assertTrue(qw._split_and_requeue(d, 0, 0, 1, text, {"total_parts": 1, "title": "t"}))
        finally:
            qw.subprocess.run = run


class HaltedNotNudgedTest(unittest.TestCase):
    HALTED = {"status": "running", "queue_mode": True,
              "takilan_parca": {"parca": "009_01", "deneme": 5, "durdu": True}}

    def test_saatlik_durtme_durmus_kuyrugu_baslatmaz(self):
        self.assertFalse(qn.translation_running(self.HALTED))
        self.assertTrue(qn.translation_running({"status": "running", "queue_mode": True,
                                                "takilan_parca": {"parca": "009_01", "deneme": 2}}))

    def test_alti_saatlik_tarama_durmus_kuyrugu_baslatmaz(self):
        import json
        saved = (translate.list_active_book_branches, translate.peek_remote_file, translate.trigger_workflow)
        calls = []
        translate.list_active_book_branches = lambda: ["book/knh-3", "book/knh-4"]
        translate.peek_remote_file = lambda branch, path: json.dumps(
            self.HALTED if branch == "book/knh-3" else {"status": "running", "queue_mode": True})
        translate.trigger_workflow = lambda wf, **inputs: calls.append((wf, inputs.get("branch")))
        try:
            translate._scan_and_nudge_active_books()
        finally:
            translate.list_active_book_branches, translate.peek_remote_file, translate.trigger_workflow = saved
        self.assertEqual(calls, [("queue-worker.yml", "book/knh-4")])

    def test_isci_bildirim_sirrini_alir(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows", "queue-worker.yml"),
                  encoding="utf-8") as f:
            wf = f.read()
        self.assertIn("NTFY_TOPIC: ${{ secrets.NTFY_TOPIC }}", wf)


if __name__ == "__main__":
    unittest.main()
