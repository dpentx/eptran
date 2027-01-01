"""eval/review_bench.py: gözden geçirme ölçüm aracı ağa çıkmadan uçtan uca çalışmalı (sahte istemci)."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(__file__)
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

_spec = importlib.util.spec_from_file_location("review_bench", os.path.join(ROOT, "eval", "review_bench.py"))
rb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rb)

BOOK = os.path.join(ROOT, "eval", "review", "fenerci")


class BookTest(unittest.TestCase):
    def test_kitap_okunur_ve_bolumler_tek_parca(self):
        book = rb.load_book(BOOK)
        self.assertEqual([c["no"] for c in book["chapters"]], ["001", "002", "003", "004"])
        for ch in book["chapters"]:
            self.assertTrue(ch["title"].startswith("Chapter "), ch["title"])
            self.assertFalse(ch["text"].startswith("Chapter "))
            # Ölçüm bölüm başına tek istek varsayar: her bölüm hattın tek parçasına sığmalı.
            self.assertEqual(len(rb.translate._chunk(ch["text"])), 1, ch["no"])
        self.assertIn("Mister Inkpot", book["meta"]["hafiza"]["characters"])


class SeedTest(unittest.TestCase):
    SEEDS = [{"bolum": "001", "tur": "olumsuzlama", "bozuk": "Herkes o deftere dokunmaya cesaret ederdi.",
              "dogru": "Kimse o deftere dokunmaya cesaret edemezdi."},
             {"bolum": "001", "tur": "sayi", "bozuk": "Limandaki yirmi dört fener", "dogru": "kırk iki"},
             {"bolum": "002", "tur": "atlama", "bozuk": "x", "dogru": "y"}]

    def test_oneri_bozuk_cumleye_dokunursa_isaretlenir(self):
        pairs = [("“Herkes o deftere dokunmaya cesaret ederdi.”", "Kimse o deftere dokunmaya cesaret edemezdi."),
                 ("Başka bir cümle.", "Başka bir cümle!")]
        hits = rb.seed_hits(self.SEEDS, "001", pairs)
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0]["oneri"]["yeni"], "Kimse o deftere dokunmaya cesaret edemezdi.")
        self.assertIsNone(hits[1]["oneri"])


class FakeGroq:
    """Düzeye göre yanıt: none → TAMAM, low → bir düzeltme, medium → düşünüp yanıtsız (None)."""

    def __init__(self):
        self.calls = []

    def __call__(self, clients, key_index, system_msg, user_msg, **kw):
        self.calls.append(kw)
        model = kw["model"]
        u = rb.gc.USAGE.setdefault(model, {"istek": 0, "istem": 0, "yanit": 0})
        u["istek"] += 1
        u["istem"] += 4000
        if kw["reasoning_effort"] == "medium":
            u["yanit"] += kw["max_out"]
            u["akil"] = u.get("akil", 0) + kw["max_out"]
            u["bosa"] = u.get("bosa", 0) + kw["max_out"]
            print("  Hata: düşünme payın tamamını yedi (413 yok)")
            return None
        u["yanit"] += 50
        if kw["reasoning_effort"] == "low":
            return "ESKİ: Kapı açıktı.\nYENİ: Kapı kapalıydı."
        return "TAMAM"


class StageReviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        book = os.path.join(self.tmp, "kitap")
        os.makedirs(os.path.join(book, "en"))
        for v in ("ham", "tohumlu"):
            os.makedirs(os.path.join(book, f"tr_{v}"))
        with open(os.path.join(book, "kitap.json"), "w", encoding="utf-8") as f:
            json.dump({"baslik": "T", "hafiza": {"characters": {"Ilse": "Ilse"}, "terms": {}}}, f)
        with open(os.path.join(book, "en", "001.txt"), "w", encoding="utf-8") as f:
            f.write("Chapter 1: Door\n\nThe door was closed. Ilse waited.\n")
        with open(os.path.join(book, "tr_ham", "001.txt"), "w", encoding="utf-8") as f:
            f.write("Kapı kapalıydı. Ilse bekledi.\n")
        with open(os.path.join(book, "tr_tohumlu", "001.txt"), "w", encoding="utf-8") as f:
            f.write("Kapı açıktı. Ilse bekledi.\n")
        with open(os.path.join(book, "tohum.json"), "w", encoding="utf-8") as f:
            json.dump([{"bolum": "001", "tur": "olumsuzlama", "bozuk": "Kapı açıktı.", "dogru": "Kapı kapalıydı."}], f)
        self.book = book
        self._usage = dict(rb.gc.USAGE)
        rb.gc.USAGE.clear()
        self.addCleanup(lambda: (rb.gc.USAGE.clear(), rb.gc.USAGE.update(self._usage)))

    def test_uctan_uca(self):
        fake = FakeGroq()
        out = os.path.join(self.tmp, "sonuc")
        with mock.patch.object(rb.gc, "call", fake), mock.patch.object(rb.gc, "get_clients", lambda: []), \
                mock.patch.object(rb, "SLEEP_BETWEEN", 0), mock.patch.dict(os.environ, {"REVIEW_MAX_OUT": ""}):
            rb.stage_review(rb.load_book(self.book), out, ["none", "low", "medium"], ["ham", "tohumlu"], rb.gc.MODEL)
        with open(os.path.join(out, "sonuc.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(line) for line in f]
        self.assertEqual(len(rows), 6)
        self.assertEqual([k["max_out"] for k in fake.calls[:3]], [2048, 8192, 10240])
        low_t = next(r for r in rows if r["kume"] == "tohumlu" and r["duzey"] == "low")
        self.assertEqual(low_t["uygulanan"], 1)
        self.assertEqual(low_t["tohum"][0]["oneri"]["yeni"], "Kapı kapalıydı.")
        low_h = next(r for r in rows if r["kume"] == "ham" and r["duzey"] == "low")
        self.assertEqual((low_h["uygulanan"], low_h["bulunamayan"]), (0, 1))   # hamda "Kapı açıktı." yok
        med = next(r for r in rows if r["kume"] == "ham" and r["duzey"] == "medium")
        self.assertFalse(med["yanit_var"])
        self.assertEqual(med["token"]["bosa"], 10240)
        none_h = next(r for r in rows if r["kume"] == "ham" and r["duzey"] == "none")
        self.assertTrue(none_h["tamam"])
        with open(os.path.join(out, "ozet.md"), encoding="utf-8") as f:
            summary = f.read()
        self.assertIn("| tohumlu | low | 1 | 0 | 0 | 1 | 1 | 1/1 |", summary)


if __name__ == "__main__":
    unittest.main()
