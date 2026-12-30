"""Türkçede de aynı yazılışla kullanılan sözcükler İngilizce kalıntı sayılmaz.

knh-8'in kitap PR'ında "Kitap Bütünlük Kontrolü" program, mazur, stabilize ve kudzu yüzünden
kırmızıya düşmüştü; dördü de metinde doğru kullanılmış Türkçe sözcüktü.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import dictionary  # noqa: E402


class OrtakSozcuklerTest(unittest.TestCase):
    def test_turkce_sozcukler_ingilizce_sayilmaz(self):
        # Ortak liste öğrenilmiş sözlükten ve büyük sözlükten ÖNCE bakılır: ağa çıkılmaz.
        for word in ("program", "Program", "mazur", "stabilize", "kudzu", "Kudzu", "minder", "albinos",
                     "alibi", "feodal", "malum", "steno", "ender", "ginseng", "Ginseng", "mahjong",
                     "dobra", "matara", "jeton", "burma", "villa", "amber", "pampas", "sesti", "boldu",
                     "galibi", "yirmilik", "tartar", "engin", "ultra", "zinober", "mordu"):
            self.assertFalse(dictionary.is_english_word(word), word)

    def test_ortak_liste_kucuk_harfli(self):
        self.assertTrue(all(w == w.lower() for w in dictionary._SHARED_TR_EN_WORDS))


if __name__ == "__main__":
    unittest.main()
