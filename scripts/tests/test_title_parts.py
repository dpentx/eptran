"""Çok parçalı bölüm başlıkları: parça işareti ve parçalar arası başlık tutarlılığı."""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import chapter_titles as ct  # noqa: E402


class TitlePartsTest(unittest.TestCase):
    """Bu testler eskiden yalın pytest fonksiyonlarıydı; CI `unittest discover` ile koştuğu için
    hiç çalışmıyorlardı (bkz. test_ci_toplama.py)."""

    def test_split_english_part(self):
        assert ct.split_part_en("The Bandit Village (Part Two)") == ("The Bandit Village", 2)
        assert ct.split_part_en("Honey (Part III)") == ("Honey", 3)
        assert ct.split_part_en("The Garden Party, Part 1") == ("The Garden Party", 1)
        assert ct.split_part_en("Department of Rites") == ("Department of Rites", None)

    def test_split_turkish_part_variants(self):
        assert ct.split_part_tr("Haydut Köyü (İkinci Bölüm)") == ("Haydut Köyü", 2)
        assert ct.split_part_tr("Ağlayan Rüzgar (Bölüm Bir)") == ("Ağlayan Rüzgar", 1)
        assert ct.split_part_tr("Bal (Üçüncü Kısım)") == ("Bal", 3)
        assert ct.split_part_tr("Bal (2. Bölüm)") == ("Bal", 2)
        assert ct.split_part_tr("Ruhun Meselesi") == ("Ruhun Meselesi", None)

    def test_fix_part_marker_canonical_form(self):
        assert ct.fix_part_marker("Ağlayan Rüzgar (Bölüm Bir)", "The Weeping Wind (Part One)") == \
            "Ağlayan Rüzgar (Birinci Kısım)"
        assert ct.fix_part_marker("Bal", "Honey (Part Two)") == "Bal (İkinci Kısım)"
        # kaynakta parça yoksa dokunulmaz
        assert ct.fix_part_marker("Bahçe (İkinci Bölüm)", "The Garden") == "Bahçe (İkinci Bölüm)"

    def test_known_keeps_parts_consistent(self):
        known = {}
        a = ct.fix_part_marker("Haydut Köyü (Birinci Kısım)", "The Bandit Village (Part One)", known)
        b = ct.fix_part_marker("Bantı Köyü (İkinci Bölüm)", "The Bandit Village (Part Two)", known)
        assert (a, b) == ("Haydut Köyü (Birinci Kısım)", "Haydut Köyü (İkinci Kısım)")
        assert known == {"the bandit village": "Haydut Köyü"}

    def test_enforce_title_line_applies_rule(self):
        known = {}
        out, _ = ct.enforce_title_line("Chapter 20: The Bandit Village (Part Two)",
                                       "Bölüm 20: Bantı Köyü (İkinci Bölüm)\n\nMetin.", known={"the bandit village": "Haydut Köyü"})
        assert out.startswith("Bölüm 20: Haydut Köyü (İkinci Kısım)\n\nMetin.")
        # model başlığı yazmamış: çevrilen alt başlığa da uygulanır
        out, warn = ct.enforce_title_line("Chapter 3: Honey (Part One)", "Gövde metni burada.",
                                          translate_fn=lambda sub: "Bal (Bölüm Bir)", known=known)
        assert out.startswith("Bölüm 3: Bal (Birinci Kısım)\n\n") and warn
        assert known["honey"] == "Bal"
