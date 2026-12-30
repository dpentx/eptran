"""review_fix._build_whitelist: İngilizce kalıntı denetiminin beyaz listesi (review ve pr_check ortak).

Karakter kaydının İngilizce sözcükleri yalnızca Türkçe karşılıkta da aynen geçiyorsa beyaz listeye
girer. Eskiden "Empress Gyokuyou" kaydı "empress"i, "Mom" -> "Anne" kaydı "mom"u beyaz listeye
sokuyor, metinde İngilizce kalan unvanlar kalıntı sayılmıyordu.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import review_fix  # noqa: E402

MEMORY = {
    "characters": {
        "Maomao": "Maomao",
        "Ah-Duo": "Ah-Duo",
        "Empress Gyokuyou": "İmparatoriçe Gyokuyou",
        "Medical Officer Kan": "Tıp Memuru Kan",
        "Mom": "Anne",
        "The Madam": "Sahibe",
        "Lahan's Brother": "Lahan'ın Kardeşi",
    },
    "terms": {"Red Plum Village": "Kızıl Erik Köyü", "rear palace": "Arka Saray"},
}


class WhitelistTest(unittest.TestCase):
    def setUp(self):
        self.wl = review_fix._build_whitelist(MEMORY)

    def test_names_kept_as_is_are_whitelisted(self):
        for w in ("maomao", "ah-duo", "gyokuyou", "kan"):
            with self.subTest(w=w):
                self.assertIn(w, self.wl)

    def test_turkish_side_is_whitelisted(self):
        for w in ("İmparatoriçe Gyokuyou", "Anne", "Sahibe", "Memuru", "Kızıl", "Köyü"):
            with self.subTest(w=w):
                self.assertIn(w.lower(), self.wl)

    def test_english_only_words_are_not_whitelisted(self):
        # metinde İngilizce kalırlarsa kalıntı sayılmalılar
        for w in ("empress", "medical", "officer", "mom", "madam", "brother", "village", "rear", "palace"):
            with self.subTest(w=w):
                self.assertNotIn(w, self.wl)


if __name__ == "__main__":
    unittest.main()
