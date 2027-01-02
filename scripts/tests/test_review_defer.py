"""Gözden geçirme anahtarlar kilitliyken atlanmaz: çeviri taslak olarak saklanır, kilit açılınca çeviri
isteği atılmadan yalnızca gözden geçirme yapılır. Sonsuz ertelemeye karşı sınır var.

Arka plan (Ocak 2027): düşünme açık gözden geçirme (REVIEW_REASONING=medium) uzun yanıtlarıyla OTPM'e sık
çarpıyor; ölçümde 24 istekte 18 OTPM 413 ve bir kez ~14 dk tüm anahtarlar kilitli. Eskiden gözden geçirme
o parçada sessizce atlanıyordu (eval/README.md).
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import groq_client as gc, memory as mem  # noqa: E402
import queue_worker as qw  # noqa: E402

SOURCE = "The door was closed. Mina did not knock."
DRAFT = "Kapı açıktı. Mina kapıyı çalmadı."


class ReviewDeferTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        cwd = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, cwd)
        self.out = "output/deneme"
        os.makedirs(f"{self.out}/.originals")
        self._write(f"{self.out}/.originals/000_00.txt", SOURCE)
        self._write(f"{self.out}/.originals/000_meta.json", json.dumps({"title": "Chapter 1: Door", "total_parts": 1}))
        self._write(f"{self.out}/{mem.MEMORY_FILE}",
                    json.dumps({"characters": {"Mina": "Mina"}, "terms": {}, "style_notes": "", "summaries": []}))
        self._write("status.json", json.dumps({"book": "deneme", "total": 1, "completed": 0,
                                               "status": "running", "queue_mode": True}))
        self.review_locked = True
        self.translations, self.reviews, self.triggers, self.labels = 0, [], [], []

        def write_status(status, label=""):
            self.labels.append(label)
            self._write("status.json", json.dumps(status))

        for target, name, value in [
            (qw, "write_status", write_status),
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
        env = mock.patch.dict(os.environ, {"REFINE": "1", "REVIEW_REASONING": "medium",
                                           "REVIEW_MODEL": "", "REVIEW_MAX_OUT": ""})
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
            return "Mina kapıyı çalmadı."
        if "çeviri editörüsün" in system:
            self.reviews.append(kw)
            if self.review_locked:
                raise gc.AllKeysLockedError(900)
            return "ESKİ: Kapı açıktı.\nYENİ: Kapı kapalıydı."
        self.translations += 1
        return "Bölüm 1: Kapı\n\n" + DRAFT

    @property
    def draft(self):
        return f"{self.out}/.translated/000_00.taslak.json"

    @property
    def done(self):
        return f"{self.out}/.translated/000_00.txt"

    def test_kilitliyken_taslak_saklanir_acilinca_yalnizca_gozden_gecirilir(self):
        qw.main()
        self.assertEqual(self.translations, 1)
        self.assertEqual(self.triggers, ["queue-retry.yml"])
        self.assertTrue(os.path.exists(self.draft))
        self.assertFalse(os.path.exists(self.done), "parça gözden geçirilmeden bitmiş sayılmaz")
        with open(self.draft, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["erteleme"], 1)
        self.assertIn("gözden geçirme bekliyor (1/3)", self.labels[-1])
        self.assertEqual(self.reviews[0]["reasoning_effort"], "medium")

        self.review_locked = False
        qw.main()
        self.assertEqual(self.translations, 1, "taslak varken çeviri isteği yeniden atılmaz")
        self.assertFalse(os.path.exists(self.draft))
        with open(f"{self.out}/001_deneme.txt", encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Kapı kapalıydı.", text)
        self.assertNotIn("Kapı açıktı.", text)
        self.assertEqual(self._status()["completed"], 1)

    def test_erteleme_siniri_dolunca_gozden_gecirilmeden_yazilir(self):
        for _ in range(qw.MAX_REVIEW_DEFERRALS):
            qw.main()
        self.assertFalse(os.path.exists(self.done))
        qw.main()   # sınır doldu: kilit sürse de kitap ilerler
        self.assertEqual(self.translations, 1)
        self.assertFalse(os.path.exists(self.draft))
        with open(f"{self.out}/001_deneme.txt", encoding="utf-8") as f:
            self.assertIn("Kapı açıktı.", f.read())
        self.assertEqual(self._status()["completed"], 1)
        self.assertEqual(self.triggers.count("queue-retry.yml"), qw.MAX_REVIEW_DEFERRALS)

    def test_kaynak_degistiyse_taslak_yok_sayilir(self):
        os.makedirs(f"{self.out}/.translated", exist_ok=True)
        self._write(self.draft, json.dumps({"kaynak": "baska", "erteleme": 1, "ceviri": "Eski taslak."}))
        self.review_locked = False
        qw.main()
        self.assertEqual(self.translations, 1, "başka parçanın taslağı kullanılmaz, parça yeniden çevrilir")
        with open(f"{self.out}/001_deneme.txt", encoding="utf-8") as f:
            self.assertNotIn("Eski taslak.", f.read())

    def test_kuru_ve_kapali_kipte_ertelenmez(self):
        for refine in ("dry", "0"):
            with self.subTest(refine=refine):
                self.setUp()   # her kip temiz bir kitapla; setUp'ın REFINE=1'ini aşağıda ez
                with mock.patch.dict(os.environ, {"REFINE": refine}):
                    qw.main()
                self.assertFalse(os.path.exists(self.draft))
                self.assertEqual(self._status()["completed"], 1)
                self.assertNotIn("queue-retry.yml", self.triggers)
                self.assertEqual(self.translations, 1)


if __name__ == "__main__":
    unittest.main()
