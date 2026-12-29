"""knh-9 review'unda bulunan üç kod hatası için testler.

1. Kaynakta geçen Latin dışı karakterler (kitap kodu 二—1—I, 一-2-II) çeviride korunur:
   unicode_cleaner.clean() onları kırpmaz, find_foreign_words() onları yabancı kelime saymaz.
2. Gövdenin ilk satırında yinelenen başlık ("**Bölüm 16: ...**") yayın biçiminde atılır.
3. Kaynak karşılaştırması kaybolan kaynak karakterlerini (KARAKTER) ve ikilenmiş paragrafları (TEKRAR) bildirir.

Çalıştır (repo kökünden):  python -m unittest discover -s scripts/tests -p test_kaynak_karakterleri.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import source_checks as sc  # noqa: E402
from lib import unicode_cleaner  # noqa: E402
from lib.chapter_format import parse_chapter, to_published  # noqa: E402

EN_KOD = "The label on the box read: 二—1—I."


class KaynakKarakterleriTest(unittest.TestCase):
    def test_kaynaktaki_karakterler_listelenir(self):
        self.assertEqual(unicode_cleaner.non_latin_letters(EN_KOD), {"二"})
        self.assertEqual(unicode_cleaner.non_latin_letters(None), set())
        # Türkçe harfler Latin sayılır.
        self.assertEqual(unicode_cleaner.non_latin_letters("Çığ öşü İĞ"), set())

    def test_kaynakta_gecen_karakter_kirpilmaz(self):
        tr = "Kutunun etiketinde şu yazıyordu: 二—1—I."
        self.assertEqual(unicode_cleaner.clean(tr, keep={"二"}), tr)

    def test_kaynakta_olmayan_karisik_belirtec_yine_temizlenir(self):
        self.assertEqual(unicode_cleaner.clean("unutسام gitti"), "unut gitti")
        self.assertEqual(unicode_cleaner.clean("unutسام gitti", keep={"二"}), "unut gitti")
        # keep verilmezse eski davranış: karışık belirteçteki Latin dışı harf atılır.
        self.assertEqual(unicode_cleaner.clean("二—1—I."), "—1—I.")

    def test_kaynakta_gecen_kod_yabanci_kelime_sayilmaz(self):
        tr = "Kayıp cilt hariç, 一-2 kodlu sekiz kitap var."
        self.assertEqual(unicode_cleaner.find_foreign_words(tr), ["一-2"])
        self.assertEqual(unicode_cleaner.find_foreign_words(tr, allowed={"一"}), [])
        # Kaynakta olmayan yabancı kelime yine bulunur.
        self.assertEqual(unicode_cleaner.find_foreign_words("Kitap привет dedi", allowed={"一"}), ["привет"])


class BaslikTekrariTest(unittest.TestCase):
    def test_yayin_bicimi_kalin_tekrar_atilir(self):
        src = "Bölüm 16: Deniz Yolculuğu\n\n**Bölüm 16: Deniz Yolculuğu**\n\nYola çıkacakları gün.\n"
        self.assertEqual(parse_chapter("018.txt", src), ("Bölüm 16: Deniz Yolculuğu", "Yola çıkacakları gün."))

    def test_calisma_bicimi_tekrar_atilir_ve_idempotent(self):
        src = ("# Chapter 16: A Voyage by Sea\n\nBölüm 16: Deniz Yolculuğu\n\n"
               "**Bölüm 16: Deniz Yolculuğu**\n\nYola çıkacakları gün.\n")
        once = to_published("018.txt", src)
        self.assertEqual(once, "Bölüm 16: Deniz Yolculuğu\n\nYola çıkacakları gün.\n")
        self.assertEqual(to_published("018.txt", once), once)

    def test_basliga_benzeyen_mesru_ilk_paragraf_kalir(self):
        src = "Bölüm 16: Deniz Yolculuğu\n\nDeniz yolculuğu uzun sürdü.\n"
        self.assertEqual(parse_chapter("018.txt", src)[1], "Deniz yolculuğu uzun sürdü.")


def _en(*paras):
    return "\n\n".join(paras)


UZUN = "Eczacı kız sabah erkenden kalktı, bahçedeki şifalı otları topladı ve hepsini tek tek kuruttu."
UZUN_EN = "The apothecary girl rose early, gathered the medicinal herbs in the garden and dried each one."
DIGER = "Öğleden sonra pazara inip tuz, sabun ve birkaç kavanoz bal almayı düşünüyordu."
DIGER_EN = "In the afternoon she meant to go down to the market for salt, soap and a few jars of honey."


class KarsilastirmaTest(unittest.TestCase):
    def _kinds(self, en, tr):
        return [f[0] for f in sc.check_chapter(1, en, tr)]

    def test_kaybolan_kaynak_karakteri_bildirilir(self):
        en = _en("“What is the code on the box?” she asked.", "“一-2-II,” he said. “Let me check.”")
        tr_kayip = _en("“Kutudaki kod ne?” diye sordu.", "“Bir-İki-İki,” dedi. “Bir bakayım.”")
        tr_dogru = _en("“Kutudaki kod ne?” diye sordu.", "“一-2-II,” dedi. “Bir bakayım.”")
        self.assertIn("KARAKTER", self._kinds(en, tr_kayip))
        self.assertNotIn("KARAKTER", self._kinds(en, tr_dogru))

    def test_ikilenen_paragraf_ve_parca_bildirilir(self):
        en = _en(UZUN_EN, DIGER_EN, "Then he went to the medical office.")
        tr = _en(UZUN, DIGER, "Bahçedeki şifalı otları topladı ve hepsini tek tek kuruttu.", DIGER,
                 "Sonra tıp dairesine gitti.")
        rows = [f for f in sc.check_chapter(1, en, tr) if f[0] == "TEKRAR"]
        self.assertEqual(len(rows), 2)   # parça tekrarı + tam paragraf tekrarı

    def test_kaynakta_da_olan_tekrar_bildirilmez(self):
        en = _en(UZUN_EN, DIGER_EN, UZUN_EN)
        tr = _en(UZUN, DIGER, UZUN)
        self.assertNotIn("TEKRAR", self._kinds(en, tr))

    def test_kisa_satir_tekrari_sayilmaz(self):
        en = _en("“Yes.”", DIGER_EN, "“Yes.”")
        tr = _en("“Evet.”", DIGER, "“Evet.”")
        self.assertNotIn("TEKRAR", self._kinds(en, tr))


if __name__ == "__main__":
    unittest.main()
