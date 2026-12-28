"""Bölüm başında yeni ad taraması (Aralık 2026).

Eskiden bölüm başı NER (~4 bin token) ve bölüm sonu "yeni adları bul" (~3 bin token) çağrıları
vardı; knh-3'ün 14-22. bölümlerinde ikisi ~57 bin token tuttu. Artık adaylar LLM'siz bulunur,
modele yalnızca onlar gider (aynı bölümlerde ~4 bin token).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import dictionary, groq_client as gc, memory as mem, ner  # noqa: E402

TEXT = ("Frankly, Maomao was tired. Meanwhile Lo-en waited by the gate.\n\n"
        "“Wh-What?” said Jinshi. I’m sure Rose would come, said Gaoshun.\n\n"
        "Beating the drum, she sang. They met at Amber Hall. Ka-shu laughed; Ka-shu’s brother "
        "did not. Pardon me.")
MEMORY = {"characters": {"Maomao": "Maomao", "Jinshi": "Jinshi", "Gaoshun": "Gaoshun"},
          "terms": {"rear palace": "Arka Saray"}, "summaries": []}


class _OfflineDictionary(unittest.TestCase):
    """Büyük İngilizce sözlük indirilmesin: küçük bir sözcük kümesiyle çalış."""

    def setUp(self):
        self._saved = (dictionary._big_wordlist_set, dictionary._learned_cache)
        dictionary._big_wordlist_set = {"frankly", "meanwhile", "pardon", "beating", "rose", "white",
                                        "amber", "they", "said", "the", "she", "drum", "hall"}
        dictionary._learned_cache = {}

    def tearDown(self):
        dictionary._big_wordlist_set, dictionary._learned_cache = self._saved


class CandidateNamesTest(_OfflineDictionary):
    def test_yeni_adlar_bulunur_siradan_sozcukler_elenir(self):
        cands = ner.candidate_names(TEXT, MEMORY)
        # Tireli ad, iyelikli ad, cümle ortasında büyük harfle yazılmış İngilizce sözcükler
        self.assertEqual(list(cands), ["Lo-en", "Rose", "Amber", "Ka-shu"])
        # Cümle başı zarf/ünlem, kekeleme, kısaltma, bilinen adlar ve unvan sözcükleri yok
        for word in ("Frankly", "Meanwhile", "Wh-What", "I’m", "Beating", "Pardon", "They",
                     "Maomao", "Jinshi", "Gaoshun", "Hall"):
            self.assertNotIn(word, cands)

    def test_aday_gectigi_cumleyle_gelir(self):
        cands = ner.candidate_names(TEXT, MEMORY)
        self.assertEqual(cands["Lo-en"], "Meanwhile Lo-en waited by the gate.")
        self.assertEqual(cands["Amber"], "They met at Amber Hall.")

    def test_sozlukteki_adin_parcasi_bilinir(self):
        memory = {"characters": {"Lo-en": "Lo-en"}, "terms": {"Amber Hall": "Kehribar Salonu"}}
        self.assertNotIn("Lo-en", ner.candidate_names(TEXT, memory))
        self.assertNotIn("Amber", ner.candidate_names(TEXT, memory))

    def test_metinde_kucuk_harfle_de_gecen_sozcuk_ad_degildir(self):
        cands = ner.candidate_names("Xiaolan smiled. The xiaolan flower bloomed.", {})
        self.assertNotIn("Xiaolan", cands)

    def test_ust_sinir_ve_bos_metin(self):
        many = " ".join(f"and Qz{chr(97 + i)}{chr(97 + j)}x" for i in range(10) for j in range(10))
        self.assertEqual(len(ner.candidate_names(many, {}, limit=5)), 5)
        self.assertEqual(ner.candidate_names("", {}), {})


class LearnNewNamesTest(_OfflineDictionary):
    def setUp(self):
        super().setUp()
        self._call, self._sleep = gc.call, mem.time.sleep
        mem.time.sleep = lambda s: None
        self.calls = []

    def tearDown(self):
        gc.call, mem.time.sleep = self._call, self._sleep
        super().tearDown()

    def fake(self, reply):
        def call(clients, key_index, system_msg, user_msg, **kw):
            self.calls.append((system_msg, user_msg, kw))
            return reply
        gc.call = call

    def test_aday_yoksa_istek_atilmaz(self):
        self.fake("hiç çağrılmamalı")
        memory = {"characters": dict(MEMORY["characters"]), "terms": {}}
        out, added = mem.learn_new_names(memory, "Maomao was tired. Jinshi smiled.", [], [0])
        self.assertEqual((self.calls, added), ([], set()))
        self.assertEqual(out["characters"], MEMORY["characters"])

    def test_yalnizca_adaylar_gider_var_olan_kayit_degismez(self):
        self.fake('Elbette:\n```json\n{"characters": {"Lo-en": "Lo-en", "Maomao": "BAŞKA"}, '
                  '"terms": {"Amber Hall": "Kehribar Salonu"}}\n```')
        memory = {"characters": dict(MEMORY["characters"]), "terms": dict(MEMORY["terms"])}
        out, added = mem.learn_new_names(memory, TEXT, [], [0])
        self.assertEqual(len(self.calls), 1)
        system_msg, user_msg, kw = self.calls[0]
        self.assertIn("- Lo-en: «Meanwhile Lo-en waited by the gate.»", user_msg)
        self.assertNotIn("Frankly", user_msg)
        self.assertLess(len(user_msg), 600, "bölümün tamamı ya da sözlük gönderilmez")
        self.assertLess(kw.get("max_out"), 1000, "OTPM sınırının altında (bkz. groq_client.SMALL_OUT)")
        self.assertEqual(added, {"Lo-en", "Amber Hall"})
        self.assertEqual(out["characters"]["Maomao"], "Maomao")
        self.assertEqual(out["terms"]["Amber Hall"], "Kehribar Salonu")

    def test_oyku_disi_sayfada_istek_atilmaz(self):
        # knh-7: çevirmen notlarından "God" -> "Tanrı", "European" -> "Avrupalı" hafızaya girip
        # hafiza.json'la sonraki cilde taşındı; telif sayfasından da çevirmen/editör adları.
        self.fake('{"characters": {"Lo-en": "Lo-en"}, "terms": {}}')
        for title in ("Bonus Translator’s Notes", "Copyright", "Editor’s Notes", "Acknowledgments"):
            memory = {"characters": dict(MEMORY["characters"]), "terms": {}}
            out, added = mem.learn_new_names(memory, TEXT, [], [0], source_title=title)
            self.assertEqual((self.calls, added), ([], set()), title)
            self.assertEqual(out["characters"], MEMORY["characters"])

    def test_karakter_sayfasi_ve_hikaye_bolumu_taranir(self):
        for title in ("Character Profiles", "Chapter 3: The Fog", "Prologue"):
            self.calls = []
            self.fake('{"characters": {"Lo-en": "Lo-en"}, "terms": {}}')
            memory = {"characters": dict(MEMORY["characters"]), "terms": {}}
            out, added = mem.learn_new_names(memory, TEXT, [], [0], source_title=title)
            self.assertEqual(len(self.calls), 1, title)
            self.assertEqual(added, {"Lo-en"}, title)

    def test_bozuk_ya_da_bos_yanit_hafizayi_bozmaz(self):
        for reply in ("JSON değil", None, '{"characters": ["liste"], "terms": {"x": 3}}'):
            self.fake(reply)
            memory = {"characters": dict(MEMORY["characters"]), "terms": {}}
            out, added = mem.learn_new_names(memory, TEXT, [], [0])
            self.assertEqual(added, set(), reply)
            self.assertEqual(out["characters"], MEMORY["characters"])
            self.assertEqual(out["terms"], {})


class SummarySampleTest(unittest.TestCase):
    def test_ozet_bolumun_sonunu_da_gorur(self):
        sent = []
        saved, saved_sleep = gc.call, mem.time.sleep
        gc.call = lambda c, k, system_msg, user_msg, **kw: sent.append(user_msg) or "Özet."
        mem.time.sleep = lambda s: None
        try:
            text = "Başta olanlar anlatılıyor. " * 400 + "Sonunda Maomao zehri buldu."
            memory = mem.add_summary({"summaries": []}, "Bölüm 3", text, [], [0])
        finally:
            gc.call, mem.time.sleep = saved, saved_sleep
        self.assertIn("Sonunda Maomao zehri buldu.", sent[0])
        self.assertLessEqual(len(sent[0]), 3100)
        self.assertEqual(memory["summaries"], ["Bölüm 3: Özet."])


if __name__ == "__main__":
    unittest.main()
