"""Bölünen parçada paragraf/cümle sırası korunmalı (kısa satırlar öne kaçmamalı)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import queue_worker as qw  # noqa: E402


class SplitOrderTest(unittest.TestCase):
    def setUp(self):
        self._run = qw.subprocess.run
        qw.subprocess.run = lambda *a, **k: None  # git çağrıları yok
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        qw.subprocess.run = self._run

    def _split(self, text):
        meta = {"total_parts": 1, "title": "t"}
        with open(os.path.join(self.d, "000_00.txt"), "w", encoding="utf-8") as f:
            f.write(text)
        self.assertTrue(qw._split_and_requeue(self.d, 0, 0, 1, text, meta))
        read = lambda n: open(os.path.join(self.d, f"000_0{n}.txt"), encoding="utf-8").read()
        return read(0), read(1), meta

    def test_paragraphs_keep_order(self):
        long = lambda tag: " ".join([tag] * 400)
        paras = [long("a"), long("b"), long("c"), "Yes?", long("d"), "Small Lin?", "F-Four...hours..."]
        first, second, meta = self._split("\n\n".join(paras))
        self.assertEqual((first + "\n\n" + second).split("\n\n"), paras)  # sıra aynen korunur
        self.assertNotIn("Yes?", first)
        self.assertEqual(meta["total_parts"], 2)

    def test_sentences_keep_order(self):
        sents = ["Uzun bir cümle " * 200 + "bitti.", "Kısa.", "Yine uzun bir cümle " * 200 + "bitti.",
                 "Evet?", "Son."]
        first, second, _ = self._split(" ".join(sents))
        self.assertEqual(first + " " + second, " ".join(sents))


if __name__ == "__main__":
    unittest.main()
