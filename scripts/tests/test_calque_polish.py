"""Kalıp cilası (lib/calque_polish.py): cümle bulma, öneri denetimi, uygulama. Cümleler özgündür."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import review  # noqa: E402
from lib import calque_polish as cp, groq_client as gc  # noqa: E402


class FindTest(unittest.TestCase):
    def test_yalnizca_kalipli_cumleler(self):
        text = ("# Bölüm 1\n\nMina geldi. Kapı bekçi tarafından açıldı! Sonra oturdu.\n\n"
                "“Haydutlar tarafından soyulduk!” dedi Rıza. Selin sustu.\n\n[EPUB_IMAGE:img_001]\n")
        self.assertEqual([text[a:b] for a, b in cp.find(text)],
                         ["Kapı bekçi tarafından açıldı!", "“Haydutlar tarafından soyulduk!” dedi Rıza."])

    def test_kisaltma_cumleyi_bolmez(self):
        text = "Kitap Dr. Rıza tarafından yazılmıştı. Bitti."
        self.assertEqual([text[a:b] for a, b in cp.find(text)], ["Kitap Dr. Rıza tarafından yazılmıştı."])

    def test_dogal_kullanim_secilmez(self):
        self.assertEqual(cp.find("Tuhaf bir şekilde sessizdi. Adam öbür tarafından geldi. Kızına sahip çıktı."), [])


class CheckTest(unittest.TestCase):
    def test_iyi_oneriler(self):
        for old, new in [
            ("Kapı bekçi tarafından açıldı.", "Kapıyı bekçi açtı."),
            ("“Zaten haydutlar tarafından soyulduk,” dedi Rıza.", "“Zaten haydutlar bizi soydu,” dedi Rıza."),
            ("Adam çenesini düşünceli bir şekilde kaşıdı.", "Adam çenesini düşünceli düşünceli kaşıdı."),
            ("Görünüşe göre Selin bu kez haklıydı.", "Anlaşılan Selin bu kez haklıydı."),
            ("Güçlü bir sese sahipti.", "Güçlü bir sesi vardı."),
        ]:
            self.assertIsNone(cp.check(old, new), new)

    def test_supheli_oneriler_reddedilir(self):
        old = "Selin’in mektubu 3 gün önce Rıza tarafından komşuya bırakılmıştı."
        for new, why in [
            (old, "değişmedi"),
            ("Selin’in mektubu 3 gün önce Rıza tarafından komşuya verildi.", "kalıp duruyor"),
            ("Rıza bıraktı.", "uzunluk"),
            ("Mektubu 3 gün önce komşuya bırakmıştı, kendisi gitmişti.", "ad"),
            ("Selin’in mektubunu 3 gün önce Rıza Mina’ya, komşuya bırakmıştı.", "ad"),
            ("Selin’in mektubunu 5 gün önce Rıza komşuya bırakmıştı.", "sayı"),
            ("“Selin’in mektubunu 3 gün önce Rıza komşuya bırakmıştı.”", "tırnak ya da işaret"),
            ("Selin’in mektubunu 3 gün önce Rıza komşuya bırakmıştı!", "noktalama"),
            ("Selin’in mektubunu 3 gün önce Rıza komşuya hiç bırakmamıştı.", "olumsuzluk"),
            ("Selin’in o eski zarfını 3 gün evvel Rıza yandaki eve atmıştı.", "yeni sözcük"),
            ("Selin’in mektubunu Rıza bırakmıştı 3 gün.", "eksik sözcük"),
            ("Selin’in bir mektubunu 3 gün önce Rıza komşuya bırakmıştı.", '"bir" sayısı'),
        ]:
            self.assertEqual(cp.check(old, new), why, new)
        self.assertEqual(cp.check("Bu soru hiç kimse tarafından sorulmadı.", "Bu soruyu herkes sordu."), "olumsuzluk")

    def test_uydurma_zarf_ve_ikileme(self):
        # Modelin ilk denemede gerçekten yazdıkları: Türkçede "netçe", "parlakça", "düzenli düzenli" denmez.
        for old, new, why in [
            ("Sorusuna net bir şekilde cevap verdi.", "Sorusuna netçe cevap verdi.", "zarf listede yok"),
            ("Mumlar parlak bir şekilde yanıyordu.", "Mumlar parlakça yanıyordu.", "zarf listede yok"),
            ("Mumlar parlak bir şekilde yanıyordu.", "Mumlar pırıl pırıl yanıyordu.", None),
            ("Çocuklar düzenli bir şekilde sıraya girdi.", "Çocuklar düzenli düzenli sıraya girdi.", "ikileme"),
            ("Kapı sessiz bir şekilde açıldı.", "Kapı sessizce açıldı.", None),
            ("Kaptan dümeni kararlı bir şekilde çevirdi.", "Kaptan dümeni kararlılıkla çevirdi.", None),
        ]:
            self.assertEqual(cp.check(old, new), why, new)

    def test_bicimde_yalnizca_zarfi_olmayan_sifatta(self):
        for old, new, why in [
            ("Belirgin bir şekilde yoruldu.", "Belirgin biçimde yoruldu.", None),
            ("Kardeşine şaşırtıcı bir şekilde benziyordu.", "Kardeşine şaşırtıcı derecede benziyordu.", None),
            ("Mumlar parlak bir şekilde yanıyordu.", "Mumlar parlak biçimde yanıyordu.", "yeni sözcük"),
        ]:
            self.assertEqual(cp.check(old, new), why, new)

    def test_iki_harf_ancak_eylem_kokuyse_yeter(self):
        for a, b in [("alındı", "aldı"), ("açılıyordu", "açıyordu"), ("edilmişti", "etmişti"), ("yenildi", "yedi")]:
            self.assertTrue(cp._variant(a, b), (a, b))
        for a, b in [("biçimde", "bir"), ("kısa", "kız"), ("sarı", "satıldı")]:
            self.assertFalse(cp._variant(a, b), (a, b))

    def test_zaman_ve_nesne_korunur(self):
        for old, new, why in [
            ("Hayvan muhafızlar tarafından durduruluyordu.", "Hayvanı muhafızlar durdurmuştu.", "zaman"),
            ("Hayvan muhafızlar tarafından durduruluyordu.", "Hayvanı muhafızlar durduruyordu.", None),
            ("Rıza korsanlar tarafından kaçırıldığını anlatırdı.", "Rıza korsanların kaçırdığını anlatırdı.", "nesne"),
            ("Rıza korsanlar tarafından kaçırıldığını anlatırdı.", "Rıza korsanların onu kaçırdığını anlatırdı.", None),
            ("Yangının kim tarafından çıkarıldığı bilinmiyor.", "Yangını kimin çıkardığı bilinmiyor.", None),
            ("Yangının kim tarafından çıkarıldığı bilinmiyor.", "Yangının kimin çıkardığı bilinmiyor.", "nesne"),
            ("Bu cesarete sahip olmasaydı gelmezdi.", "Bu cesareti olmasaydı gelmezdi.", None),
            ("Kral tarafından gönderilen kâğıt yandı.", "Kralın gönderdiği kâğıt yandı.", None),
        ]:
            self.assertEqual(cp.check(old, new), why, new)

    def test_iki_sifatli_kalip_sorulmaz(self):
        self.assertEqual(cp.find("Sakin ve nazik bir şekilde konuştu. Kısa, soğuk bir şekilde güldü."), [])


class PolishTest(unittest.TestCase):
    TEXT = ("Mina geldi. Kapı bekçi tarafından açıldı.\n\nAdam çenesini düşünceli bir şekilde kaşıdı. Sustu.\n\n"
            "“Haydutlar tarafından soyulduk,” dedi Rıza.")

    def run_with(self, reply, text=None):
        with mock.patch.object(gc, "call", return_value=reply) as call:
            return (*cp.polish(text or self.TEXT, [], [0]), call)

    def test_uygular_ve_reddeder(self):
        # Aynı kalıp yan yana sorulur: önce iki "tarafından", sonra "bir şekilde".
        out, done, call = self.run_with("1. Kapıyı bekçi açtı.\n2) \"Haydutlar bizi hiç soymadı,\" dedi Rıza.\n"
                                        "3. Adam düşünceli düşünceli çenesini kaşıdı.")
        self.assertEqual(out, "Mina geldi. Kapıyı bekçi açtı.\n\nAdam düşünceli düşünceli çenesini kaşıdı. Sustu.\n\n"
                              "“Haydutlar tarafından soyulduk,” dedi Rıza.")
        self.assertEqual(done, {"cila": 2, "kaldı": 1})
        self.assertEqual(call.call_count, 1, "bütün cümleler tek istekte")

    def test_bozuk_ya_da_bos_yanit_metni_degistirmez(self):
        for reply in (None, "", "Elbette, işte cümleler:", "9. Kapıyı bekçi açtı."):
            out, done, _ = self.run_with(reply)
            self.assertEqual((out, done["cila"]), (self.TEXT, 0))

    def test_kalip_yoksa_istek_yok(self):
        out, done, call = self.run_with("x", "Mina geldi. Oturdu.")
        self.assertEqual((out, sum(done.values()), call.call_count), ("Mina geldi. Oturdu.", 0, 0))

    def test_yalnizca_gecen_kalibin_kurali_gider(self):
        _, _, call = self.run_with("", "Kapı bekçi tarafından açıldı.")
        system = call.call_args.args[2]
        self.assertIn("tarafından", system)
        self.assertNotIn("görünüşe göre", system)
        self.assertLess(call.call_args.kwargs["max_out"], 1000, "OTPM sınırının altında")

    def test_uzun_cumleler_yanit_payini_asmaz(self):
        long = "Kapı " + "çok eski ve paslı " * 18 + "bekçi tarafından açıldı."
        _, done, call = self.run_with("", "\n\n".join([long] * 10))
        self.assertEqual(done["kaldı"], 10)
        for c in call.call_args_list:
            asked = sum(len(x) for x in c.args[3].splitlines())
            self.assertLessEqual(asked, cp.BATCH_CHARS + 40)
            self.assertGreaterEqual(c.kwargs["max_out"], asked / 2.5)

    def test_uzun_bolum_parcalanir(self):
        text = "\n\n".join(f"Kapı {i} bekçi tarafından açıldı." for i in range(cp.BATCH + 3))
        _, done, call = self.run_with("", text)
        self.assertEqual((call.call_count, done["kaldı"]), (2, cp.BATCH + 3))

    def test_kilit_cagirana_gider(self):
        with mock.patch.object(gc, "call", side_effect=gc.AllKeysLockedError(60)):
            with self.assertRaises(gc.AllKeysLockedError):
                cp.polish(self.TEXT, [], [0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
