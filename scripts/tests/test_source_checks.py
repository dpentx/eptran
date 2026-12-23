"""lib/source_checks.py: İngilizce aslıyla kotasız karşılaştırma (sayı, tırnak, kayan diyalog, eksik paragraf)."""
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import source_checks as sc  # noqa: E402


def kinds(findings):
    return sorted(k for k, _, _ in findings)


EN = [
    "“Where were you?” Jinshi asked, looking up from the scrolls on his desk.",
    "“In the garden,” Maomao said. “Picking herbs, as you told me to.”",
    "She set the basket down. It held twelve bundles, each tied with red string, and three jars of honey.",
    "Gaoshun cleared his throat. The meeting would begin at the fourth bell, and the ministers were already waiting outside.",
    "Jinshi sighed and rose. Whatever the herbs were for, it would have to wait until the evening.",
]
TR_OK = [
    "“Neredeydin?” diye sordu Jinshi, masasındaki tomarlardan başını kaldırarak.",
    "“Bahçedeydim,” dedi Maomao. “Bana söylediğiniz gibi ot topluyordum.”",
    "Sepeti yere bıraktı. İçinde her biri kırmızı iple bağlanmış on iki demet ve üç kavanoz bal vardı.",
    "Gaoshun boğazını temizledi. Toplantı dördüncü çanda başlayacaktı ve bakanlar şimdiden dışarıda bekliyordu.",
    "Jinshi iç çekip ayağa kalktı. Otlar ne için olursa olsun, akşama kadar beklemesi gerekecekti.",
]


class NumberTest(unittest.TestCase):
    def test_ingilizce(self):
        cases = {"twelve hundred": {1200}, "three out of five": {3, 5}, "one in ten": {10},
                 "thirty-two": {32}, "a hundred and twenty": {120}, "2,026 coins": {2026},
                 "twenty-one": {21}, "fifty, sixty, seventy": {50, 60, 70}, "a third party": set(),
                 "the third day": {3}, "one or two": set()}
        for text, want in cases.items():
            self.assertEqual(sc.en_numbers(text), want, text)

    def test_turkce(self):
        cases = {"Bin iki yüz o zaman?": {1200}, "on altısında evlenmiş": {16}, "beşte üç, dörtte iki": {3, 4, 5},
                 "onda birdi": {10}, "otuzlu yaşlarında": {30}, "altında kaldı": set(), "altın": set(),
                 "yüzüne baktı": set(), "yüzde on": {10}, "yetmiş iki": {72}, "düzinelerce kutu": {12},
                 "yirmi bir": {21}, "2.026 sikke": {2026}, "Dörder kişilik dokuz masa": {4, 9},
                 "on bine yetişemese de": {10000}, "yarım saat": {30}, "bina": set()}
        for text, want in cases.items():
            self.assertEqual(sc.tr_numbers(text), want, text)


class AlignTest(unittest.TestCase):
    def test_bire_bir_ve_birlesme(self):
        groups = sc.align(EN, TR_OK)
        self.assertEqual(groups, [([i], [i]) for i in range(5)])
        merged = TR_OK[:3] + [TR_OK[3] + " " + TR_OK[4]]
        self.assertEqual(sc.align(EN, merged)[-1], ([3, 4], [3]))

    def test_bos_taraf(self):
        self.assertEqual(sc.align(["a"], []), [([0], [])])


class ChapterTest(unittest.TestCase):
    def test_temiz_ceviri_bulgu_vermez(self):
        self.assertEqual(sc.check_chapter(3, "\n\n".join(EN), "\n\n".join(TR_OK)), [])

    def test_dusen_sayi(self):
        tr = list(TR_OK)
        tr[2] = "Sepeti yere bıraktı. İçinde her biri kırmızı iple bağlanmış demetler ve üç kavanoz bal vardı."
        found = sc.check_chapter(3, "\n\n".join(EN), "\n\n".join(tr))
        self.assertEqual(kinds(found), ["SAYI"])
        self.assertIn("12", found[0][2])

    def test_tirnagi_dusmus_konusma(self):
        tr = list(TR_OK)
        tr[0] = "Jinshi masasındaki tomarlardan başını kaldırıp nerede olduğunu sordu."
        tr[1] = "Maomao bahçede olduğunu, ona söylendiği gibi ot topladığını söyledi."
        self.assertIn("TIRNAK", kinds(sc.check_chapter(3, "\n\n".join(EN), "\n\n".join(tr))))

    def test_kayan_diyalog(self):
        # Konuşmanın bir parçası ayrı paragrafa kopup ikilenmiş.
        tr = TR_OK[:2] + ["“Bana söylediğiniz gibi.”"] + TR_OK[2:]
        self.assertIn("KAYAN_DIYALOG", kinds(sc.check_chapter(3, "\n\n".join(EN), "\n\n".join(tr))))

    def test_eksik_paragraf(self):
        tr = TR_OK[:3] + TR_OK[4:]
        found = sc.check_chapter(3, "\n\n".join(EN), "\n\n".join(tr))
        self.assertIn("EKSIK_PARAGRAF", kinds(found))

    def test_bolumler_eslesmiyorsa_ayrintiya_girmez(self):
        found = sc.check_chapter(3, "\n\n".join(EN * 6), TR_OK[0])
        self.assertEqual(kinds(found), ["HIZALANAMADI", "UZUNLUK"])

    def test_rapor_ingilizce_kaynak_alintilamaz(self):
        tr = list(TR_OK)
        tr[2] = "Sepeti yere bıraktı."
        tr[0] = "Jinshi nerede olduğunu sordu."
        report = sc.render(sc.check_chapter(3, "\n\n".join(EN), "\n\n".join(tr)), 1)
        for sentence in EN:
            self.assertNotIn(sentence[:30], report)
        self.assertIn("Bölüm 3", report)


class SectionTest(unittest.TestCase):
    """section(): kaynak epub'dan bölümler sıra numarasıyla eşleşir, ön/arka sayfalar atlanır."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        with open(os.path.join(self.tmp, "kitap.epub"), "wb") as f:
            f.write(b"sahte")
        self._translate = sys.modules.get("translate")
        en_chapters = [
            {"title": "Chapter 1: Herbs", "text": "Chapter 1: Herbs\n\n" + "\n\n".join(EN)},
            {"title": "Translator’s Notes", "text": "Hello! Three things about this volume."},
        ]
        sys.modules["translate"] = types.SimpleNamespace(extract_epub=lambda path: (en_chapters, {}, {}))

    def tearDown(self):
        if self._translate is None:
            sys.modules.pop("translate", None)
        else:
            sys.modules["translate"] = self._translate

    def test_eslesme_ve_atlama(self):
        tr_ok = "# kitap\n\nBölüm 1: Otlar\n\n" + "\n\n".join(TR_OK)
        tr_notes = "# kitap\n\nÇevirmen Notları\n\nMerhaba! Bu cilt hakkında birkaç şey."
        report = sc.section("kitap", [(1, "Bölüm 1: Otlar", tr_ok), (2, "Çevirmen Notları", tr_notes)],
                            originals_dir=self.tmp)
        self.assertIn("1 bölüm", report)       # notlar sayfası denetim dışı
        self.assertIn("Bulgu yok.", report)    # başlık satırı İngilizce gövdeden ayıklandı

    def test_kaynak_yoksa_bos(self):
        self.assertEqual(sc.section("yok", [], originals_dir=self.tmp), "")


if __name__ == "__main__":
    unittest.main()
