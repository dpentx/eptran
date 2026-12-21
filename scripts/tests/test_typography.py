import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import suggestions as sg  # noqa: E402
from lib.chapter_format import parse_chapter, to_published  # noqa: E402
from lib.typography import canonical, tolerant_pattern, turkish  # noqa: E402

CASES = {
    '"Erdemli Konsort muydu o?"\n\n"Evet, o."': "“Erdemli Konsort muydu o?”\n\n“Evet, o.”",
    "Lishu Hanım'ın, yani Erdemli Konsort'un": "Lishu Hanım’ın, yani Erdemli Konsort’un",
    "Böyle bir 'ama' yok.": "Böyle bir ‘ama’ yok.",
    '"\'Merkezinizi\' taşımayı reddedemez misiniz?"': "“‘Merkezinizi’ taşımayı reddedemez misiniz?”",
    "Aslında... Maomao": "Aslında… Maomao",
    "besleyici --ve pahalı-- malzemelerdi": "besleyici —ve pahalı— malzemelerdi",
    'dedi. "Teşekkür ederim." Saç': "dedi. “Teşekkür ederim.” Saç",
    "Gyoku-ou ve En'en'in": "Gyoku-ou ve En’en’in",
    '"...Evet"': "“…Evet”",
}


class TypographyTest(unittest.TestCase):
    def test_cases_and_idempotent(self):
        for src, want in CASES.items():
            got = turkish(src)
            self.assertEqual(got, want, src)
            self.assertEqual(turkish(got), got, src)

    def test_parse_chapter_applies_typography_and_published_is_stable(self):
        working = "# Chapter 1: Lahan's Day\n\nBölüm 1: Lahan'ın Günü\n\n\"Merhaba...\" dedi.\n"
        title, body = parse_chapter("001.txt", working)
        self.assertEqual(title, "Bölüm 1: Lahan’ın Günü")
        self.assertEqual(body, "“Merhaba…” dedi.")
        once = to_published("001.txt", working)
        self.assertEqual(to_published("001.txt", once), once)

    def test_tolerant_matching(self):
        import re
        text = "“Böyle bir ‘ama’ yok…” dedi Maomao’ya."
        for needle in ('"Böyle bir \'ama\' yok..."', "Maomao'ya", "‘ama’"):
            self.assertTrue(re.search(tolerant_pattern(needle), text), needle)
        self.assertEqual(canonical("“a … b”"), canonical('"a ... b"'))

    def test_old_straight_quote_suggestion_finds_curly_library_text(self):
        text = "Bölüm 1\n\n“Böyle bir ‘ama’ yok,” dedi.\n"
        s = {"id": "1", "selectedText": "\"Böyle bir 'ama' yok,\"", "suggestedText": "\"Böyle bir şey yok,\"",
             "contextBefore": "", "contextAfter": "", "note": "", "sourceKey": "x", "chapterIndex": 0}
        new, applied, rejected = sg.apply_to_text(text, [s])
        self.assertEqual(len(applied), 1, rejected)
        self.assertIn("“Böyle bir şey yok,” dedi.", new)


if __name__ == "__main__":
    unittest.main()
