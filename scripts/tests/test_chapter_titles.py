"""lib/chapter_titles.py başlık şablonu: tür kaynaktan gelir, Türkçe numara biçimleri, ön/arka sayfa
önekleri, gövde satırının başlığa çekilmemesi ve yeniden çeviride parça başlıklarının korunması.
pr_check'in "İngilizce kalmış başlık" sezgisi de burada (aynı başlık hattı)."""
import contextlib
import io
import os
import runpy
import sys
import unittest

SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, SCRIPTS)

from lib import chapter_titles as ct  # noqa: E402


def first(source_title, translation, **kw):
    return ct.enforce_title_line(source_title, translation, **kw)[0]


class KindComesFromSourceTest(unittest.TestCase):
    """Numara gibi tür de kaynaktan gelir (knh-6 ve knh-7'de "Prologue" için model "Önsöz" yazdı)."""

    def test_prologue_written_as_foreword(self):
        self.assertEqual(first("Prologue", "Önsöz\n\nMetin."), "Prolog\n\nMetin.")

    def test_wrong_kind_with_subtitle(self):
        self.assertEqual(ct.normalize_title("Prolog: Tilki", "Chapter 5: The Fox"), "Bölüm 5: Tilki")
        self.assertEqual(ct.normalize_title("Bölüm 1: Başlangıç", "Prologue"), "Prolog: Başlangıç")

    def test_subtitle_repeating_the_kind_is_dropped(self):
        self.assertEqual(first("Epilogue", "Epilog: Epilog\n\nMetin."), "Epilog\n\nMetin.")
        self.assertEqual(ct.normalize_title("Prolog: Önsöz", "Prologue"), "Prolog")

    def test_spaced_spellings(self):
        self.assertEqual(first("Epilogue", "Son Söz\n\nMetin."), "Epilog\n\nMetin.")
        self.assertEqual(ct.normalize_title("Ön Söz"), "Önsöz")
        self.assertEqual(ct.normalize_title("Son Söz"), "Sonsöz")

    def test_source_without_kind_leaves_line_alone(self):
        # ön/arka sayfa ya da tanınmayan kaynak başlığı: modelin satırına dokunulmaz
        self.assertEqual(ct.normalize_title("Bölüm 3: Sis", ""), "Bölüm 3: Sis")


class TurkishNumberingTest(unittest.TestCase):
    """"7. Bölüm" / "Yedinci Bölüm" tanınmadığında başa ikinci bir başlık ekleniyordu."""

    def test_numbered_forms_become_template(self):
        for line in ("7. Bölüm: Tilki", "Yedinci Bölüm: Tilki", "YEDİNCİ BÖLÜM – Tilki"):
            with self.subTest(line=line):
                self.assertEqual(first("Chapter 7: The Fox", line + "\n\nMetin."), "Bölüm 7: Tilki\n\nMetin.")

    def test_bare_numbered_forms(self):
        self.assertEqual(ct.parse("7. Bölüm"), ("chapter", 7, ""))
        self.assertEqual(ct.parse("İkinci Bölüm"), ("chapter", 2, ""))

    def test_body_sentence_is_not_a_title(self):
        self.assertIsNone(ct.parse("İkinci bölüm başladığında Maomao uyudu."))
        self.assertIsNone(ct.parse("7. bölümün sonunda her şey değişti."))
        out, warn = ct.enforce_title_line("Chapter 7: The Fox", "İkinci bölüm başladığında Maomao uyudu.",
                                          translate_fn=lambda s: "Tilki")
        self.assertEqual(out, "Bölüm 7: Tilki\n\nİkinci bölüm başladığında Maomao uyudu.")
        self.assertTrue(warn)


class BareFirstLineTest(unittest.TestCase):
    """Kısa ilk satır yalnızca kaynakta alt başlık varsa alt başlık sayılır."""

    def test_source_with_subtitle(self):
        out, warn = ct.enforce_title_line("Epilogue: Autumn", "Sonbahar\n\nYapraklar döküldü.")
        self.assertEqual(out, "Epilog: Sonbahar\n\nYapraklar döküldü.")
        self.assertIsNone(warn)

    def test_source_without_subtitle_keeps_body_line(self):
        out, warn = ct.enforce_title_line("Epilogue", "Bir yıl sonra\n\nMaomao uyandı.")
        self.assertEqual(out, "Epilog\n\nBir yıl sonra\n\nMaomao uyandı.")
        self.assertTrue(warn)


class GenericTitleTest(unittest.TestCase):
    def test_bonus_prefix(self):
        # knh-10: "Bonus Editor’s Notes" ön/arka sayfa olarak tanınmıyordu
        self.assertEqual(ct.generic_title("Bonus Editor’s Notes"), "Editörün Notları")
        self.assertEqual(ct.generic_title("Bonus: Editor's Notes"), "Editörün Notları")
        self.assertEqual(ct.generic_title("Bonus Translator’s Notes"), "Çevirmen Notları")

    def test_story_titles_are_not_generic(self):
        self.assertIsNone(ct.generic_title("Chapter 4: The Fox"))
        self.assertIsNone(ct.generic_title("Prologue"))


class KnownSubtitlesTest(unittest.TestCase):
    """retranslate.py: yeniden çevrilen parça, yayımlanmış öteki parçaların Türkçe başlığını alır."""

    def test_built_from_published_titles(self):
        known = ct.known_subtitles([
            ("Chapter 19: The Bandit Village (Part One)", "Bölüm 19: Haydut Köyü (Birinci Kısım)"),
            ("Chapter 20: The Bandit Village (Part Two)", "Bölüm 20: Bantı Köyü (İkinci Kısım)"),
            ("Chapter 21: Honey", "Bölüm 21: Bal"),
            ("Copyright", "Telif Hakkı"),
        ])
        self.assertEqual(known, {"the bandit village": "Haydut Köyü"})

    def test_used_by_enforce_title_line(self):
        known = ct.known_subtitles([("Chapter 19: The Bandit Village (Part One)",
                                     "Bölüm 19: Haydut Köyü (Birinci Kısım)")])
        out = first("Chapter 20: The Bandit Village (Part Two)", "Bölüm 20: Bantı Köyü\n\nMetin.", known=known)
        self.assertEqual(out, "Bölüm 20: Haydut Köyü (İkinci Kısım)\n\nMetin.")

    def test_bad_input_is_ignored(self):
        self.assertEqual(ct.known_subtitles([("", ""), (None, None), ("Chapter 3: X (Part One)", "")]), {})


class ModuleSelfTestTest(unittest.TestCase):
    def test_module_self_test_passes(self):
        # chapter_titles.py'nin kendi örnekleri yalnızca doğrudan çalıştırılınca koşuyordu; CI'da da koşsun.
        with contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(os.path.join(SCRIPTS, "lib", "chapter_titles.py"), run_name="__main__")


class EnglishLookingTitleTest(unittest.TestCase):
    """pr_check: kesmeden sonraki Türkçe ekler İngilizce sözcük sayılmaz."""

    @classmethod
    def setUpClass(cls):
        from pr_check import _english_looking_title
        cls.check = staticmethod(_english_looking_title)

    def test_turkish_titles_are_not_flagged(self):
        for title in ("Bölüm 7: Aylin’in Niyetleri", "Bölüm 2: Lahan'ın Planı", "Bölüm 5: Basen'in Eli",
                      "Her Gece", "Epilog"):
            with self.subTest(title=title):
                self.assertFalse(self.check(title))

    def test_english_titles_are_flagged(self):
        for title in ("Bölüm 4: Lahan and the Dangling Corpse", "Bölüm 3: Maomao’s Day", "Chapter 3: Fog",
                      "Bölüm 8: In the Garden"):
            with self.subTest(title=title):
                self.assertTrue(self.check(title))


if __name__ == "__main__":
    unittest.main()
