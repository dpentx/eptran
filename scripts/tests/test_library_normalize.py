import os, sys
import unittest
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
import library_normalize as ln  # noqa: E402


class LibraryNormalizeTest(unittest.TestCase):
    """Bu testler eskiden yalın pytest fonksiyonlarıydı; CI `unittest discover` ile koştuğu için
    hiç çalışmıyorlardı (bkz. test_ci_toplama.py)."""

    def test_copyright_title_keeps_old_line_as_body(self):
        out = ln.normalize_text("Eczacı Günlükleri: Cilt 1\n\nYazar: X\n", "Copyright")
        assert out == "Telif Hakkı\n\nEczacı Günlükleri: Cilt 1\n\nYazar: X\n"

    def test_alias_title_is_replaced_not_duplicated(self):
        out = ln.normalize_text("Karakter Profilleri\n\nMaomao\n", "Character Profiles")
        assert out == "Karakter Tanımları\n\nMaomao\n"

    def test_story_chapter_only_typography_and_idempotent(self):
        src = "Bölüm 2: Ad\n\n\"Gel,\" dedi... Jinshi'nin -- sesi.\n"
        once = ln.normalize_text(src, "Chapter 2: Name")
        assert once == "Bölüm 2: Ad\n\n“Gel,” dedi… Jinshi’nin — sesi.\n"
        assert ln.normalize_text(once, "Chapter 2: Name") == once
