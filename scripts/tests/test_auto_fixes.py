"""Kotasız düzeltmeler (lib/auto_fixes.py), dar tuzak süzgeci (lib/pitfalls.py 'match') ve tuzak ölçümü
(lib/trap_check.py). Cümleler sınama için yazılmıştır; kitaplardan alıntı değildir."""
import json
import os
import sys
import tempfile
import unittest
from collections import Counter
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import library_normalize as ln  # noqa: E402
import translate  # noqa: E402
from lib import auto_fixes as af  # noqa: E402
from lib import fewshot, groq_client as gc, pitfalls, source_checks as sc, trap_check  # noqa: E402

UZUN_EN = "The market was already closed when they reached the square, and the rain had not stopped for a moment."
UZUN_TR = "Meydana vardıklarında pazar çoktan kapanmıştı, yağmur da bir an olsun dinmemişti, ortalık bomboştu."


class HeadShakeTest(unittest.TestCase):
    def fix(self, en, tr):
        out, n = af.head_shakes(en, tr)
        self.assertEqual(af.head_shakes(en, out), (out, 0), "ikinci uygulama bir şey değiştirmez")
        return out, n

    def test_hayir_hareketi_iki_yana(self):
        for en, tr, want in [
            ("Selin shook her head.", "Selin başını salladı.", "Selin başını iki yana salladı."),
            ("He slowly shook his head and left.", "Yavaşça kafasını sallayıp çıktı.", "Yavaşça kafasını iki yana sallayıp çıktı."),
            ("They were shaking their heads.", "Başlarını sallıyorlardı.", "Başlarını iki yana sallıyorlardı."),
            ("“No,” she said with a shake of her head.", "“Hayır,” dedi başını sallayarak.", "“Hayır,” dedi başını iki yana sallayarak."),
            ("Rıza’s sister shook her head sadly.", "Rıza’nın ablası başını üzgün üzgün salladı.",
             "Rıza’nın ablası başını üzgün üzgün iki yana salladı."),
        ]:
            self.assertEqual(self.fix(en, tr), (want, 1), en)

    def test_evet_hareketi_ve_dogru_ceviri_ellenmez(self):
        for en, tr in [("Selin nodded.", "Selin başını salladı."),
                       ("She shook her head.", "Başını iki yana salladı."),
                       ("She shook her head.", "Hayır anlamında bir işaret yaptı."),
                       ("She shook her head and waved her hand.", "Elini salladı."),
                       ("They shook hands.", "Başını salladı ve el sıkıştılar.")]:
            self.assertEqual(self.fix(en, tr), (tr, 0), en)

    def test_ayni_paragrafta_ikisi_de_varsa_siraya_bakilir(self):
        out, n = self.fix("Mina nodded, but Selin shook her head.", "Mina başını salladı, Selin ise başını salladı.")
        self.assertEqual((out, n), ("Mina başını salladı, Selin ise başını iki yana salladı.", 1))
        # çeviride hareketlerden biri düşmüş: hangisi olduğu belli değil, dokunulmaz
        tr = "Mina onayladı, Selin başını salladı."
        self.assertEqual(self.fix("Mina nodded, but Selin shook her head.", tr), (tr, 0))

    def test_paragraflar_hizalanir_bicim_korunur(self):
        en = f"{UZUN_EN}\n\nMina nodded.\n\n{UZUN_EN}\n\nSelin shook her head.\n\n[EPUB_IMAGE:img_001]\n\n{UZUN_EN}"
        tr = f"{UZUN_TR}\n\nMina başını salladı.\n\n{UZUN_TR}\n\nSelin başını salladı.\n\n[EPUB_IMAGE:img_001]\n\n{UZUN_TR}\n"
        out, n = self.fix(en, tr)
        self.assertEqual(n, 1)
        self.assertEqual(out, tr.replace("Selin başını salladı", "Selin başını iki yana salladı"))

    def test_bos_girdi(self):
        self.assertEqual(af.head_shakes(None, "Başını salladı."), ("Başını salladı.", 0))
        self.assertEqual(af.apply("x", None), (None, {}))


class EgerTest(unittest.TestCase):
    def test_kosul_eki_varsa_silinir(self):
        for tr, want in [
            ("Eğer gelirsen haber ver.", "Gelirsen haber ver."),
            ("“Eğer istersen kal,” dedi.", "“İstersen kal,” dedi."),
            ("Ama eğer ki yağmur yağarsa gitmeyiz.", "Ama yağmur yağarsa gitmeyiz."),
            ("Eğer ılık olsaydı içerdim.", "Ilık olsaydı içerdim."),
            ("Eğer haber vermeselerdi bilmezdik, eğer bilseydik gelirdik.", "Haber vermeselerdi bilmezdik, bilseydik gelirdik."),
            ("Eğer bu Selin’inse geri ver.", "Bu Selin’inse geri ver."),
        ]:
            out, _ = af.drop_eger(tr)
            self.assertEqual(out, want)
            self.assertEqual(af.drop_eger(out), (out, 0))

    def test_emin_olunamayan_yer_kalir(self):
        for tr in ["Eğer… yani belki.", "Eğer, dedi, gelirsen.", "Eğer insan herkese kısa kısa bakar.",
                   "Eğer Dr. Rıza gelirse.", "Eğer sen kimse yokken masa başında otur.", "Değer verirse gelir."]:
            self.assertEqual(af.drop_eger(tr), (tr, 0))

    def test_kosul_eki_sonraki_cumledeyse_sayilmaz(self):
        tr = "Eğer o gün. Gelirse görürüz."
        self.assertEqual(af.drop_eger(tr), (tr, 0))


class AdverbTest(unittest.TestCase):
    def fix(self, tr):
        out, n = af.adverbs(tr)
        self.assertEqual(af.adverbs(out), (out, 0), "ikinci uygulama bir şey değiştirmez")
        return out, n

    def test_yerlesik_zarf_yazilir(self):
        for tr, want in [
            ("Selin sakin bir şekilde oturdu.", "Selin sakince oturdu."),
            ("Şaşkın bir şekilde etrafına bakındı.", "Şaşkınlıkla etrafına bakındı."),
            ("İtaatkâr bir şekilde bekledi.", "Uysalca bekledi."),
            ("Rıza çenesini düşünceli bir şekilde kaşıdı.", "Rıza çenesini düşünceli düşünceli kaşıdı."),
            ("“Bunu açık bir biçimde söyle,” dedi.", "“Bunu açıkça söyle,” dedi."),
            ("Oturdu ve sakin bir şekilde bekledi.", "Oturdu ve sakince bekledi."),
            ("Sonra, nazik bir şekilde eğildi.", "Sonra, nazikçe eğildi."),
            ("Ama sakin bir şekilde bekledi.", "Ama sakince bekledi."),
            ("Mina, tedirgin bir şekilde ona baktı.", "Mina, tedirginlikle ona baktı."),
            ("“Nasıl?” diye sordu Rıza, şaşkın bir şekilde.", "“Nasıl?” diye sordu Rıza, şaşkınlıkla."),
            ("Kafasını gürültülü bir şekilde kaşıdı.", "Kafasını gürültüyle kaşıdı."),
        ]:
            self.assertEqual(self.fix(tr), (want, 1), tr)

    def test_anlami_eyleme_bagli_olanlar(self):
        self.assertEqual(self.fix("Derin bir şekilde iç çekti.")[0], "Derin derin iç çekti.")
        self.assertEqual(self.fix("Boş bir şekilde duvara baktı."), ("Boş bir şekilde duvara baktı.", 0))
        self.assertEqual(self.fix("Boş bir şekilde bakıyordu.")[0], "Boş boş bakıyordu.")
        self.assertEqual(self.fix("Ciddi bir şekilde yaralandı."), ("Ciddi bir şekilde yaralandı.", 0))
        self.assertEqual(self.fix("Sıkı bir şekilde çalıştı."), ("Sıkı bir şekilde çalıştı.", 0))

    def test_emin_olunamayan_yer_kalir(self):
        for tr in ["Çok sakin bir şekilde oturdu.", "Olabildiğince açık ve sakin bir şekilde anlattı.",
                   "Kısa, net bir şekilde yanıtladı.", "Son derece nazik bir şekilde eğildi.", "Bir şekilde kurtuldu.",
                   "Ama bir şekilde anlamıştı.", "Tuhaf bir şekilde sessizdi.", "Belirgin bir şekilde yoruldu.",
                   "Selin sakin, bir şekilde başaracak.", "Kararlı ama sakin bir şekilde konuştu.",
                   "Kısa ama açık bir şekilde anlattı.", "Gerçekten üzgün bir şekilde gülümsedi.",
                   "Şiddetli bir şekilde zehirlenmiş.", "Ağızları açık bir şekilde ona baktılar.",
                   "Kapı açık bir şekilde duruyordu.", "Yüzü ifadesiz bir şekilde oturdu.",
                   "Neredeyse mahcup bir şekilde güldü.", "Boş dalgın bir şekilde oturuyordu."]:
            self.assertEqual(self.fix(tr), (tr, 0), tr)

    def test_her_karsilik_duzgun(self):
        for adjective, zarf in af._ZARF.items():
            self.assertRegex(adjective, r"^[a-zçğıöşüâ]+$")
            self.assertRegex(zarf, r"^[a-zçğıöşüâ]+( [a-zçğıöşüâ]+)?$")
            self.assertEqual(self.fix(f"Selin {adjective} bir şekilde davrandı."), (f"Selin {zarf} davrandı.", 1))


class ApparentlyTest(unittest.TestCase):
    def test_anlasilan(self):
        for tr, want in [
            ("Görünüşe göre kimse gelmemişti.", "Anlaşılan kimse gelmemişti."),
            ("Görünüşe göre, kimse gelmemişti.", "Anlaşılan kimse gelmemişti."),
            ("“Görünüşe göre geç kaldık,” dedi.", "“Anlaşılan geç kaldık,” dedi."),
            ("Kapı, görünüşe göre, kilitliydi.", "Kapı, anlaşılan, kilitliydi."),
            ("Ama görünüşe göre haklıydı.", "Ama anlaşılan haklıydı."),
        ]:
            out, n = af.apparently(tr)
            self.assertEqual((out, n), (want, 1))
            self.assertEqual(af.apparently(out), (out, 0))

    def test_gercekten_gorunusten_soz_ediyorsa_kalir(self):
        for tr in ["Dış görünüşe göre yargılama.", "Görünüşe göre karar verme.", "Görünüşe göre değil.",
                   "Onun görünüşüne göre davrandı."]:
            self.assertEqual(af.apparently(tr), (tr, 0), tr)


class PipelineTest(unittest.TestCase):
    def test_ceviriden_hemen_sonra_uygulanir(self):
        with mock.patch.object(gc, "call", return_value="Selin başını salladı. “Eğer istersen git.”"):
            out = translate.translate_chapter({"title": "Ch", "text": "Selin shook her head. “If you want, go.”"}, [], [0], "", "", 0, 1)
        self.assertEqual(out, "Selin başını iki yana salladı. “İstersen git.”")
        with mock.patch.object(gc, "call", return_value=None):
            self.assertIsNone(translate.translate_chapter({"title": "Ch", "text": "x"}, [], [0], "", "", 0, 1))

    def test_kitabin_tamami(self):
        en = [{"title": "Chapter 1", "text": f"{UZUN_EN}\n\nSelin shook her head."}, {"title": "Copyright", "text": "x"}]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sc, "source_chapters", return_value=en):
            for name, text in {"001_Chapter_1.txt": f"# Chapter 1\n\n{UZUN_TR}\n\nSelin başını salladı.\n",
                               "002.txt": "# Copyright\n\nEğer çoğaltılırsa izin gerekir.\n",
                               "003.txt": "# Extra\n\nEğer gelirse sevinirim.\n"}.items():
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write(text)
            done = af.fix_book("deneme-1", d)
            self.assertEqual(dict(done), {"baş sallama": 1, "eğer": 1})
            with open(os.path.join(d, "001_Chapter_1.txt"), encoding="utf-8") as f:
                self.assertTrue(f.read().endswith("Selin başını iki yana salladı.\n"))
            with open(os.path.join(d, "002.txt"), encoding="utf-8") as f:
                self.assertIn("Eğer çoğaltılırsa", f.read(), "telif sayfasına dokunulmaz")
        self.assertEqual(af.describe(done), "1 baş sallama, 1 eğer")

    def test_uslup_yalnizca_adi_verilen_cilde(self):
        text = "Bölüm 1: Ad\n\nGörünüşe göre Selin sakin bir şekilde başını salladı. “Eğer istersen git.”\n"
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sc, "source_chapters", return_value=[
                {"title": "Chapter 1: Name", "text": "Apparently Selin calmly shook her head. “If you want, go.”"}]):
            for path, body in {"seri/index.json": "{}", "seri/a-1/001.txt": text, "seri/a-2/001.txt": text}.items():
                os.makedirs(os.path.dirname(os.path.join(d, path)), exist_ok=True)
                with open(os.path.join(d, path), "w", encoding="utf-8") as f:
                    f.write(body)
            done = Counter()
            changes = {p: new for p, _, new in ln.normalize_library(d, style={"a-2"}, done=done)}
        self.assertIn("Görünüşe göre Selin sakin bir şekilde başını iki yana salladı. “Eğer istersen", changes["seri/a-1/001.txt"])
        self.assertIn("Anlaşılan Selin sakince başını iki yana salladı. “İstersen git.”", changes["seri/a-2/001.txt"])
        self.assertEqual(done, {"baş sallama": 2, "eğer": 1, "zarf": 1, "görünüşe göre": 1})

    def test_yayimli_metinde_yalnizca_bas_sallama(self):
        out = ln.normalize_text("Bölüm 1: Ad\n\nSelin başını salladı. “Eğer istersen git.”\n", "Chapter 1: Name",
                                {}, "Selin shook her head. “If you want, go.”")
        self.assertEqual(out, "Bölüm 1: Ad\n\nSelin başını iki yana salladı. “Eğer istersen git.”\n")


class PitfallMatchTest(unittest.TestCase):
    def shown(self, text):
        with mock.patch.object(pitfalls, "_load_entries", return_value=self.entries):
            return pitfalls._build_pitfalls_block(text)

    entries = [{"pattern": "by all rights", "match": r"(?i)\bby (?:all )?rights\b", "avoid": "hakları gereği", "correct": "aslında"},
               {"pattern": "restless", "avoid": "restleşmiş", "correct": "huzursuz"},
               {"pattern": "restless night", "match": "(bozuk", "avoid": "a", "correct": "b"}]

    def test_dar_suzgec(self):
        self.assertEqual(self.shown("You are right, all right."), "")
        self.assertIn("aslında", self.shown("By all rights he should win."))
        self.assertIn("huzursuz", self.shown("He was restless."), "match yoksa eski gevşek süzgeç")
        self.assertIn('"b"', self.shown("He was restless."), "bozuk ifade kaydı saklamaz")

    def test_gercek_dosya(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..", "common_pitfalls.json")
        with open(root, encoding="utf-8") as f:
            real = json.load(f)["entries"]
        rules = {n: (m, b) for n, m, b in trap_check._rules(real)}
        self.assertEqual(len(rules), sum(1 for e in real if e.get("match") and e.get("bad")), "ifadeler derleniyor")
        for name, en, bad, good in [
            ("sympathy / sympathetic", "She gave him a sympathetic look.", "Ona sempatiyle baktı.", "Ona anlayışla baktı."),
            ("nervous / nervously", "He laughed nervously.", "Sinirli sinirli güldü.", "Tedirgin tedirgin güldü."),
            ("the other day / the other night", "I saw him the other day.", "Onu diğer gün gördüm.", "Onu geçen gün gördüm."),
            ("cocked / tilted her head", "Mina cocked her head.", "Mina başını eğdi.", "Mina başını yana eğdi."),
            ("than usual", "It was colder than usual.", "Normalden soğuktu.", "Her zamankinden soğuktu."),
            ("snorted", "Rıza snorted.", "Rıza horladı.", "Rıza burnundan soludu."),
            ('"…," she observed / commented / remarked (konuşma etiketi)', "“It's late,” Mina observed.", "diye gözlemledi Mina", "dedi Mina"),
        ]:
            m, b = rules[name]
            self.assertTrue(m.search(en), name)
            self.assertTrue(b.search(trap_check._lower(bad)), name)
            self.assertFalse(b.search(trap_check._lower(good)), name)
        boy = next(e["match"] for e in real if e["pattern"].startswith('"Boy!"'))
        self.assertRegex("“Man, it's cold.”", boy)
        self.assertNotRegex("He saw the old man, and the boy, too.", boy)

    def test_veri_dosyalari_mainden(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"EPTRAN_SERIES_DIR": os.path.join(d, "series")}):
            self.assertEqual(fewshot.main_file("common_pitfalls.json"), "common_pitfalls.json", "kopya yoksa daldaki")
            path = os.path.join(d, "common_pitfalls.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"entries": [{"pattern": "x", "correct": "y"}]}, f)
            self.assertEqual(pitfalls._load_entries(), [{"pattern": "x", "correct": "y"}])


class TrapCheckTest(unittest.TestCase):
    entries = [{"pattern": "goldfish", "match": r"(?i)\bgoldfish", "bad": "altın balı", "avoid": "altın balık", "correct": "japon balığı"},
               {"pattern": "yalnız istem", "match": "x", "correct": "y"}]

    def test_sayar_ve_metin_alintilamaz(self):
        pairs = [(3, f"{UZUN_EN}\n\nThe goldfish slept.", f"{UZUN_TR}\n\nAltın balık uyudu."),
                 (4, f"{UZUN_EN}\n\nA goldfish!", f"{UZUN_TR}\n\nBir japon balığı!")]
        rows = trap_check.count(pairs, self.entries)
        self.assertEqual(rows, [("goldfish", 2, 1, [3])])
        text = trap_check.render(rows)
        self.assertIn("- goldfish: 2 yerin 1'inde (bölüm 3)", text)
        self.assertNotIn("uyudu", text)
        self.assertEqual(trap_check.render([]), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
