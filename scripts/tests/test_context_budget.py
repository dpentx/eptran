"""İstek bağlamının parçaya göre süzülmesi ve "çevirme" listesinin yalnızca gerçek adları
içermesi (knh-02'de 8 bin karakterlik bağlam Groq'un TPM sınırına sığmadığı için çeviri durdu;
"Empress", "Consort", "Crystal Pavilion" gibi çevrilmesi gereken unvanlar "çevirme" deniyordu)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import memory as mem, ner  # noqa: E402

MEMORY = {
    "characters": {"Jinshi": "Jinshi", "Maomao": "Maomao", "Gaoshun": "Gaoshun",
                   "Consort Lishu": "Lishu Hanım", "Empress Gyokuyou": "İmparatoriçe Gyokuyou",
                   "Dr. You": "Dr. You", "Lahan": "Lahan", "Lahan's Brother": "Lahan'ın Kardeşi"},
    "terms": {"Crystal Pavilion": "Kristal Köşkü", "Empress Dowager": "Ana İmparatoriçe",
              "eunuch": "hadım", "rear palace": "Arka Saray", "zacha": "zacha"},
    "series_notes": ["Gaoshun, Jinshi'nin baş yardımcısıdır.",
                     "Luomen, Maomao'yu yetiştiren kişidir.",
                     "Diyaloglarda doğal bir Türkçe kullan."],
}


class ProtectedNamesTest(unittest.TestCase):
    ENTITIES = {"jinshi", "consort", "empress", "dowager", "lady", "xiaomao", "you", "dr. you",
                "crystal pavilion", "pavilion", "lishu", "imperial"}

    def test_only_real_names(self):
        names = {n.casefold() for n in ner.protected_names(MEMORY, self.ENTITIES)}
        for keep in ("jinshi", "lishu", "gyokuyou", "dr. you", "lahan", "zacha", "xiaomao"):
            self.assertIn(keep, names)
        for drop in ("consort", "empress", "dowager", "lady", "crystal pavilion", "pavilion",
                     "you", "consort lishu", "empress gyokuyou", "lahan's brother", "imperial",
                     "empress dowager", "eunuch", "rear palace"):
            self.assertNotIn(drop, names)

    def test_filtered_by_source_with_source_casing(self):
        names = ner.protected_names(MEMORY, self.ENTITIES, source_text="Jinshi met Xiaomao. You see?")
        self.assertEqual(names, ["Jinshi", "Xiaomao"])
        self.assertEqual(ner.build_protected_str(MEMORY, self.ENTITIES, source_text="Nobody here."), "")

    def test_parse_legacy_protected_str(self):
        old = ner.build_protected_str({"characters": {"Jinshi": "Jinshi", "Maomao": "Maomao"}})
        self.assertEqual(ner.parse_protected_str(old), {"Jinshi", "Maomao"})
        self.assertEqual(ner.parse_protected_str(""), set())


class ContextFilterTest(unittest.TestCase):
    def test_only_entries_and_notes_in_chunk(self):
        ctx = mem.build_context(MEMORY, "The eunuchs bowed to Jinshi in the rear palace.")
        self.assertIn("Jinshi → Jinshi", ctx)
        self.assertIn("eunuch → hadım", ctx)  # çoğul biçim de sayılır
        self.assertIn("rear palace → Arka Saray", ctx)
        self.assertNotIn("Maomao → Maomao", ctx)
        self.assertNotIn("Kristal Köşkü", ctx)
        self.assertIn("Gaoshun, Jinshi'nin", ctx)       # Jinshi geçiyor
        self.assertNotIn("Luomen", ctx)                  # ne Luomen ne Maomao geçiyor
        self.assertIn("Diyaloglarda doğal", ctx)         # hiçbir ada bağlı olmayan not hep gelir

    def test_possessive_and_title_name_part(self):
        memory = {"characters": {"Consort Lihua": "Lihua Hanım"},
                  "series_notes": ["Lihua hiçbir ciltte imparatoriçe değildir."]}
        ctx = mem.build_context(memory, "Lihua’s ladies smiled.")
        self.assertIn("Lihua hiçbir", ctx)
        self.assertNotIn("Consort Lihua →", ctx)  # anahtarın tamamı metinde yok

    def test_typographic_apostrophe_matches_straight_key(self):
        # Kaynak ’ kullanıyor, anahtar ' ile yazılmış: ikisi de eşleşmeli (eskiden hiç eşleşmiyordu).
        memory = {"characters": {"Lahan's Brother": "Lahan'ın Kardeşi", "En'en": "En'en"},
                  "terms": {"Kada’s Book": "Kada’nın Kitabı"}}
        ctx = mem.build_context(memory, "Lahan’s brother waved. En’en read Kada's Book.")
        self.assertIn("Lahan's Brother → Lahan'ın Kardeşi", ctx)
        self.assertIn("En'en → En'en", ctx)
        self.assertIn("Kada’s Book → Kada’nın Kitabı", ctx)

    def test_hitap_names_match_whole_words(self):
        memory = {"hitap": [{"kim": "Hao", "kime": "İmparator", "bicim": "siz", "kime_en": "Emperor"},
                            {"kim": "Maomao", "kime": "Lahan'ın Kardeşi", "bicim": "sen",
                             "kime_en": "Lahan's Brother"}]}
        self.assertEqual(mem.hitap_lines(memory, "The Emperor feared chaos."), [])  # "chaos" ≠ Hao
        self.assertEqual(mem.hitap_lines(memory, "Hao bowed to the Emperor."),
                         ["Hao → İmparator: siz"])
        self.assertEqual(mem.hitap_lines(memory, "Maomao glared at Lahan’s brother."),
                         ["Maomao → Lahan'ın Kardeşi: sen"])

    def test_without_source_everything(self):
        ctx = mem.build_context(MEMORY)
        self.assertIn("Maomao → Maomao", ctx)
        self.assertIn("Luomen", ctx)


if __name__ == "__main__":
    unittest.main()
