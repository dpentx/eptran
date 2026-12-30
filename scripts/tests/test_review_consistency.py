"""Review'daki terim tutarlılığı bayrağı: yalnızca hizalanan İngilizce paragrafta kanıtı olan ve çapası tek bir
terime ait bulgular modele gider (lib/review_fix.source_windows). Eski kural knh-8'de 52, knh-7'de 33 paragrafı
kanıtsız bayraklıyordu; model metne kaynakta olmayan "mantarlı", "süs", "orta rütbeli hekim" ekledi."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib import review_fix as rf  # noqa: E402

MEMORY = {"characters": {}, "terms": {
    "Red Plum Village": "Kızıl Erik Köyü",
    "silver hair stick": "gümüş saç çubuğu",
    "decorative hair stick": "süs saç çubuğu",
    "mushroom congee": "mantarlı pirinç lapası",
    "high consort": "yüksek rütbeli eş",
    "upper consort": "yüksek rütbeli eş",
}}

# Hizalayıcı uzunluğa bakar: paragraflar iki dilde de benzer uzunlukta, sırası aynı.
EN = [
    "The next morning they set out for Red Plum Village, carrying little more than a bag of herbs.",
    "Maomao blew on the hot congee before eating it, though it had already gone a little cold.",
    "She held the silver hair stick up to the light and studied the engraving along its side.",
    "The road was long, the air was cold, and nobody said a word until the sun came up.",
]
TR = [
    "Ertesi sabah, yanlarına bir torba ottan başka pek bir şey almadan Kırmızı Erik Köyü'ne doğru yola çıktılar.",
    "Maomao sıcak pirinç lapasını yemeden önce üfledi, gerçi lapa çoktan biraz soğumuştu bile.",
    "Elindeki süs saç çubuğunu ışığa tuttu ve kenarı boyunca uzanan oymaları dikkatle inceledi.",
    "Yol uzundu, hava soğuktu ve güneş doğana kadar kimse ağzını açıp tek bir kelime etmedi.",
]


def issues(idx, tr=TR, en=EN, memory=MEMORY):
    windows = rf.source_windows(tr, "\n".join(en))
    raw = rf._term_consistency_issues(tr[idx], memory)
    return rf._evidenced_issues(raw, windows[idx] if windows else None, rf._shared_anchors(memory))


class SourceEvidenceTest(unittest.TestCase):
    def test_hizalanan_paragrafta_gecen_terimin_varyanti_yakalanir(self):
        self.assertEqual(issues(0), {"Kızıl Erik Köyü": "Red Plum Village"})

    def test_kaynakta_gecmeyen_terim_bayraklanmaz(self):
        # knh-8: "mushroom congee" önceki ciltlerden kalmaydı, bu ciltte hiç geçmiyordu.
        self.assertEqual(rf._term_consistency_issues(TR[1], MEMORY), {"mantarlı pirinç lapası": "mushroom congee"})
        self.assertEqual(issues(1), {})

    def test_komsu_paragraftaki_terim_kanit_sayilmaz(self):
        # knh-7: terim bir önceki İngilizce paragraftaydı; komşuya bakmak yanlış alarm getirdi.
        en = ["The next morning they set out for Red Plum Village.",
              "They walked for hours, and the road never seemed to end at all, not even once.",
              EN[3]]
        tr = ["Ertesi sabah Kırmızı Erik Köyü'ne doğru yola çıktılar, hep birlikte.",
              "Saatlerce yürüdüler; Erik Köyü yolu bir türlü bitmek bilmedi, bir kez bile.",
              TR[3]]
        windows = rf.source_windows(tr, "\n".join(en))
        self.assertIn("red plum village", windows[0])
        self.assertNotIn("red plum village", windows[1])
        self.assertEqual(rf._evidenced_issues(rf._term_consistency_issues(tr[1], MEMORY), windows[1],
                                              rf._shared_anchors(MEMORY)), {})

    def test_capayi_paylasan_kardes_terimler_bayraklanmaz(self):
        # Kaynakta "silver hair stick" var, çeviride "süs saç çubuğu": gerçek bir fark olsa bile çapa
        # (saç çubuğu) iki ayrı terime ait; model "orta rütbeli eş"i "yüksek"e çevirebildiği gibi bunu da bozar.
        self.assertIn("saç çubuğu", rf._shared_anchors(MEMORY))
        self.assertEqual(issues(2), {})

    def test_ayni_karsiligi_tasiyan_anahtarlar_kardes_sayilmaz(self):
        self.assertNotIn("rütbeli eş", rf._shared_anchors(MEMORY))   # high/upper consort → aynı Türkçe

    def test_kaynak_yoksa_ya_da_hizalanamazsa_denetim_yok(self):
        self.assertIsNone(rf.source_windows(TR, None))
        self.assertIsNone(rf.source_windows(TR, "Too short."))   # oran tutmuyor: bölümler eşleşmiyor
        self.assertEqual(rf._evidenced_issues({"Kızıl Erik Köyü": "Red Plum Village"}, None, set()), {})

    def test_ingilizce_esleme_tire_ek_ve_sozcuk_sinirina_bakar(self):
        self.assertTrue(rf._en_has("hair stick", rf._norm_en("Two silver hair-sticks lay there.")))
        self.assertTrue(rf._en_has("face-whitening powder", rf._norm_en("the face whitening powder's ban")))
        self.assertTrue(rf._en_has("Red Plum Village", rf._norm_en("to RED PLUM\nVILLAGE.")))
        self.assertFalse(rf._en_has("hair stick", rf._norm_en("a hair sticker")))
        self.assertFalse(rf._en_has("consort", rf._norm_en("the consortium")))


class FixTextConsistencyTest(unittest.TestCase):
    """fix_text uçtan uca: kanıtsız varyant modele gitmez; giden yanıtta resmi terim yoksa paragraf korunur."""

    def setUp(self):
        for p in (mock.patch.object(rf.english_detector, "find", return_value=[]),
                  mock.patch.object(rf, "_flush_and_commit"),
                  mock.patch.object(rf.dictionary, "flush"),
                  mock.patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)
        self.sent = []

    def run_fix(self, source_text, answer):
        def fake(paragraph, whitelist, bad, clients, key_index, term_map=None, consistency_issues=None):
            self.sent.append(dict(consistency_issues or {}))
            return answer(paragraph)
        with mock.patch.object(rf, "fix_paragraph", side_effect=fake):
            text, done = rf.fix_text("\n\n".join(TR), [], [0], MEMORY, source_text=source_text)
        self.assertTrue(done)
        return text.split("\n\n")

    def test_kaynak_yoksa_varyant_icin_istek_gitmez(self):
        out = self.run_fix(None, lambda p: p)
        self.assertEqual(self.sent, [])
        self.assertEqual(out, TR)

    def test_yalnizca_kanitli_paragraf_gider_ve_duzeltme_uygulanir(self):
        out = self.run_fix("\n".join(EN), lambda p: p.replace("Kırmızı Erik Köyü", "Kızıl Erik Köyü"))
        self.assertEqual(self.sent, [{"Kızıl Erik Köyü": "Red Plum Village"}])
        self.assertIn("Kızıl Erik Köyü'ne", out[0])
        self.assertEqual(out[1:], TR[1:])   # lapa ve saç çubuğu paragraflarına dokunulmadı

    def test_resmi_terimi_yazmayan_yanit_reddedilir(self):
        out = self.run_fix("\n".join(EN), lambda p: p.replace("Ertesi sabah", "Sabahleyin"))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(out, TR)


if __name__ == "__main__":
    unittest.main()
