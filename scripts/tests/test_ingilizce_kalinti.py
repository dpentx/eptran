"""İngilizce kalıntı algısı (knh-10 review'u, Aralık 2026).

knh-10'un ham çevirisinde "Modest bir tuğla yapıydı" ve üç kez "Aparently" vardı; ikisi de ne review'da ne
kitap PR'ının denetiminde yakalanmıştı. Sebepler: "modest" öğrenilmiş sözlükte False kalmıştı (büyük sözlük
indirilemeyince ya da model kelimeyi yerinde bırakınca kalıcı yazılıyordu), "Aparently" ise yanlış yazıldığı
için sözlükte yoktu.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import dictionary, english_detector, review_fix  # noqa: E402


class SozlukOnbellekTest(unittest.TestCase):
    def test_buyuk_sozluk_yoksa_sonuc_kalici_yazilmaz(self):
        learned = {}
        with mock.patch.object(dictionary, "_load_learned", return_value=learned), \
                mock.patch.object(dictionary, "_load_big_wordlist", return_value=set()):
            self.assertFalse(dictionary.is_english_word("modest"))
        self.assertNotIn("modest", learned)

    def test_buyuk_sozluk_varsa_sonuc_yazilir(self):
        learned = {}
        with mock.patch.object(dictionary, "_load_learned", return_value=learned), \
                mock.patch.object(dictionary, "_load_big_wordlist", return_value={"modest"}):
            self.assertTrue(dictionary.is_english_word("modest"))
            self.assertFalse(dictionary.is_english_word("tuğla"))
        self.assertEqual(learned, {"modest": True, "tuğla": False})


class AlgilayiciTest(unittest.TestCase):
    def _find(self, text, english=()):
        with mock.patch.object(english_detector.dictionary, "is_english_word",
                               side_effect=lambda w: w.lower() in english):
            return english_detector.find(text)

    def test_ly_ile_biten_sozluk_disi_kelime(self):
        self.assertEqual(self._find("Aparently, Chue artık ona “Lahan’ın Kardeşi” diyordu."), ["Aparently"])
        self.assertEqual(self._find("Bu kolay bir iş değildi, alay ediyordu."), [])

    def test_tirnaktan_sonraki_parantez_aciklamasi(self):
        metin = "Son hâlinde bunu “yarıda kesmek” (interrupted) olarak değiştirdik."
        self.assertEqual(self._find(metin, english={"interrupted"}), [])
        # Tırnaksız parantez açıklama sayılmaz: kalıntı yine görünür.
        self.assertEqual(self._find("Bunu (interrupted) diye bıraktı.", english={"interrupted"}), ["interrupted"])

    def test_kesmeden_sonraki_ek(self):
        self.assertEqual(self._find("Ama Hokuaren’dense, işte o zaman sorun", english={"dense"}), [])
        self.assertEqual(self._find("“Modest bir yapıydı”", english={"modest"}), ["Modest"])


class OzelAdTest(unittest.TestCase):
    def test_cumle_ortasinda_buyuk_harf_ad_sayilir(self):
        self.assertTrue(review_fix._looks_like_name("Jupiter", "Gökte parlayan Jupiter’i gösterdi."))
        self.assertTrue(review_fix._looks_like_name("Charleston", "Adamın evi, Charleston yakınlarındaydı."))

    def test_cumle_basi_ya_da_kucuk_harf_ad_sayilmaz(self):
        self.assertFalse(review_fix._looks_like_name("Modest", "Modest bir tuğla yapıydı."))
        self.assertFalse(review_fix._looks_like_name("Modest", "“Modest bir tuğla yapıydı.”"))
        self.assertFalse(review_fix._looks_like_name("massa", "Evet, massa, dedi."))


if __name__ == "__main__":
    unittest.main()
