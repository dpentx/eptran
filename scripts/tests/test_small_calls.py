"""Kısa yanıtlı çağrılar OTPM sınırına takılmamalı; yazılamayan bölüm özeti sonraki bölümde tamamlanmalı.

Arka plan (Aralık 2026): Groq'un OTPM denetiminde sınır 1000, "Requested" ise yanıt payını aşmıyor. Kodun
tabanı 1024'tü; bir çeviriden sonra on token'lık çağrılar bile reddedilip anahtarı kilitliyordu.
"""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from lib import groq_client as gc, memory as mem, review_fix  # noqa: E402
import queue_worker as qw  # noqa: E402
import translate  # noqa: E402
from test_budget_review import bucket_error  # noqa: E402
from test_groq_limits import FakeClock, ok  # noqa: E402

# Uzun çağrıların payı bu sınırın üstünde olabilir; kısa çağrılarınki olamaz.
OTPM_LIMIT = 1000


class BusyAccount:
    """Az önce çeviri üretmiş hesap: tahmini yanıt 1.723 token, OTPM'e çarpan isteği Groq gibi reddeder."""

    def __init__(self, log, estimate=1723):
        self.log, self.estimate = log, estimate
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.create))

    def create(self, **kw):
        requested = min(kw["max_completion_tokens"], self.estimate)
        self.log.append(requested)
        if requested > OTPM_LIMIT:
            raise bucket_error("OTPM", OTPM_LIMIT, requested)
        return ok("Tamam.")


class SmallCallTest(unittest.TestCase):
    def setUp(self):
        self.log = []
        clock = FakeClock()
        self.patch = mock.patch.object(gc, "time", types.SimpleNamespace(time=clock.time, sleep=clock.sleep))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.clients = [{"client": BusyAccount(self.log), "locked_until": 0, "id": 1}]

    def test_kisa_cagri_mesgul_hesapta_da_gecer(self):
        self.assertEqual(gc.call(self.clients, [0], "s", "u", max_out=gc.SMALL_OUT), "Tamam.")
        self.assertEqual(gc.call(self.clients, [0], "s", "u", max_out=128), "Tamam.")
        self.assertEqual(self.log, [960, 128])

    def test_uzun_cagri_hala_dinlenir(self):
        with self.assertRaises(gc.AllKeysLockedError):
            gc.call(self.clients, [0], "s", "u", max_out=2500)
        self.assertEqual(set(self.log), {1723})

    def test_hattin_kisa_cagrilari_sinirin_altinda(self):
        source = "Meanwhile Lo-en waited by the gate with Maomao. " * 30
        memory = {"characters": {"Maomao": "Maomao"}, "terms": {}, "summaries": []}
        with mock.patch.object(mem.time, "sleep"), mock.patch.object(review_fix.time, "sleep"), \
                mock.patch.object(mem.ner, "candidate_names", return_value={"Lo-en": "Lo-en waited."}):
            mem.learn_new_names(memory, source, self.clients, [0])
            mem.add_summary(memory, "Chapter 1: Rain", "Yağmur yağdı. " * 60, self.clients, [0])
            review_fix.fix_paragraph("Uzun bir paragraf. " * 60, {"Mina"}, ["paragraph"], self.clients, [0])
            qw._translate_subtitle(self.clients, [0], "Rain")
        self.assertEqual(len(self.log), 4)
        self.assertLessEqual(max(self.log), gc.SMALL_OUT)
        self.assertEqual(memory["summaries"], ["Chapter 1: Rain: Tamam."])

    def test_sigmayan_kisa_yanit_once_guvenli_paya_cikar(self):
        seen = []

        def create(**kw):
            seen.append(kw["max_completion_tokens"])
            return ok("Yarım", finish="length") if len(seen) < 3 else ok("Bitti.")
        client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
        self.assertEqual(gc.call([{"client": client, "locked_until": 0, "id": 1}], [0], "s", "u", max_out=400), "Bitti.")
        self.assertEqual(seen, [400, gc.SMALL_OUT, gc._DEFAULT_MAX_COMPLETION_TOKENS])

    def test_kisa_parcanin_payi_da_kucuk(self):
        self.assertLess(translate._expected_output_tokens("word " * 200), OTPM_LIMIT)
        self.assertEqual(translate._expected_output_tokens("word " * 5000), 3500)


class LateSummaryTest(unittest.TestCase):
    """İşçinin kendisi (main) sahte modelle iki kez çalışır: ilkinde özet sırasında anahtarlar kilitli."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        cwd = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, cwd)
        self.out = "output/deneme"
        os.makedirs(f"{self.out}/.originals")
        for n, title, text in [(0, "Chapter 1: Rain", "It rained."), (1, "Chapter 2: Sun", "The sun came out.")]:
            self._write(f"{self.out}/.originals/{n:03d}_00.txt", text)
            self._write(f"{self.out}/.originals/{n:03d}_meta.json", json.dumps({"title": title, "total_parts": 1}))
        self._write(f"{self.out}/{mem.MEMORY_FILE}",
                    json.dumps({"characters": {"Mina": "Mina"}, "terms": {}, "style_notes": "", "summaries": []}))
        self._write("status.json", json.dumps({"book": "deneme", "total": 2, "completed": 0,
                                               "status": "running", "queue_mode": True}))
        self.locked, self.summary_inputs, self.contexts, self.triggers = True, [], [], []
        for target, name, value in [
            (qw, "write_status", lambda status, label="": self._write("status.json", json.dumps(status))),
            (qw, "trigger_workflow", lambda wf, **kw: self.triggers.append(wf)),
            (qw, "current_branch", lambda: "book/deneme"),
            (qw.subprocess, "run", lambda *a, **k: None),
            (gc, "get_clients", lambda quiet=False: []),
            (gc, "call", self._call),
            (mem.time, "sleep", lambda s: None),
        ]:
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ, {"REFINE": "off"})
        env.start()
        self.addCleanup(env.stop)

    def _write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def _status(self):
        with open("status.json", encoding="utf-8") as f:
            return json.load(f)

    def _call(self, clients, key_index, system, user, **kw):
        if system == mem._SUMMARY_SYSTEM:
            if self.locked:
                raise gc.AllKeysLockedError(600)
            self.summary_inputs.append(user)
            return "Mina yağmurda kaldı."
        self.contexts.append(system)
        return "Bölüm 1: Yağmur\n\n" + "Yağmur yağdı ve Mina ıslandı. " * 20

    def test_ozet_sonraki_bolum_baslarken_tamamlanir(self):
        qw.main()
        self.assertEqual(self._status()["ozeti_eksik"], {"no": 1, "baslik": "Chapter 1: Rain"})
        self.assertEqual(self._status()["completed"], 1, "özet yazılamasa da bölüm biter")

        qw.main()   # anahtarlar hâlâ kilitli: çeviri de yapılamaz, işaret kalır
        self.assertEqual(self.triggers[-1], "queue-retry.yml")
        self.assertEqual(self._status()["completed"], 1)
        self.assertIn("ozeti_eksik", self._status())

        self.locked = False
        qw.main()
        self.assertNotIn("ozeti_eksik", self._status())
        self.assertIn("Yağmur yağdı", self.summary_inputs[0])
        self.assertNotIn("# Chapter 1", self.summary_inputs[0], "dosyanın başlık satırı özete girmez")
        self.assertIn("Chapter 1: Rain: Mina yağmurda kaldı.", self.contexts[-1],
                      "ikinci bölüm birincide ne olduğunu bilerek çevrilir")
        with open(f"{self.out}/{mem.MEMORY_FILE}", encoding="utf-8") as f:
            titles = [s.split(":")[0] for s in json.load(f)["summaries"]]
        self.assertEqual(titles, ["Chapter 1", "Chapter 2"])

    def test_dosya_yoksa_isaret_silinir_ceviri_durmaz(self):
        status = {"ozeti_eksik": {"no": 9, "baslik": "Chapter 9"}}
        memory = {"summaries": []}
        self.assertEqual(qw._late_summary(status, memory, self.out, "deneme", [], [0]), {"summaries": []})
        self.assertEqual(status, {})


if __name__ == "__main__":
    unittest.main()
