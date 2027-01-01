"""Düşünme (akıl yürütme) açık çağrılar: düşünme metni yanıta sızmamalı, pay düşünmeye giderse istek
yeniden gönderilmemeli, harcanan "hayalet" token'lar sayılmalı.

Arka plan (knh-3, 24 Aralık 2026): gözden geçirme "low" ile denendi. Model 2048 ve 3500 token'lık payın
tamamını görünmez düşünmeye harcadı, tek satır yanıt yazamadı; kod payı büyütüp yeniden gönderdiği için
kayıp ikiye katlandı (~14 bin token). Qwen'in varsayılan "raw" biçiminde düşünme <think> etiketleriyle
yanıtın içine yazılıyor; kapanmamış ya da açılışı şablonda kalmış blok temizlenmiyordu.
"""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import groq_client as gc  # noqa: E402
import translate  # noqa: E402

GPT_OSS = "openai/gpt-oss-120b"


def resp(content, finish="stop", completion=None, reasoning=None, reasoning_tokens=None):
    usage = None
    if completion is not None:
        details = types.SimpleNamespace(reasoning_tokens=reasoning_tokens) if reasoning_tokens is not None else None
        usage = types.SimpleNamespace(prompt_tokens=4000, completion_tokens=completion,
                                      completion_tokens_details=details)
    msg = types.SimpleNamespace(content=content, reasoning=reasoning)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, finish_reason=finish)], usage=usage)


class Scripted:
    """Sırayla verilen yanıtları döner, her isteğin parametrelerini saklar."""

    def __init__(self, replies):
        self.replies, self.sent = list(replies), []
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.sent.append(kw)
        if not self.replies:
            raise AssertionError("beklenmeyen fazladan istek")
        return self.replies.pop(0)


def clients(replies):
    fake = Scripted(replies)
    return fake, [{"client": fake, "locked_until": 0, "id": 1}]


class StripReasoningTest(unittest.TestCase):
    def test_tam_blok(self):
        self.assertEqual(gc.clean_output("<think>önce düşünelim</think>\nTAMAM"), "TAMAM")

    def test_acilisi_sablonda_kalmis_blok(self):
        # Yalnızca kapanış gelir; öncesindeki taslak çiftler yanıt sanılmamalı.
        raw = "Bakalım.\nESKİ: Kapı açıktı.\nYENİ: Kapı kapalıydı.\nHayır, doğru.</think>\n\nTAMAM"
        self.assertEqual(gc.clean_output(raw), "TAMAM")

    def test_kapanmamis_blok(self):
        self.assertEqual(gc.strip_reasoning("<think>ESKİ: a\nYENİ: b"), "")
        self.assertEqual(gc.clean_output("<think>ESKİ: a\nYENİ: b"), "")

    def test_etiketsiz_metin_degismez(self):
        self.assertEqual(gc.clean_output("Kapı açıktı."), "Kapı açıktı.")


class ReasoningCallTest(unittest.TestCase):
    def setUp(self):
        self._saved = dict(gc.USAGE)
        gc.USAGE.clear()
        self.addCleanup(lambda: (gc.USAGE.clear(), gc.USAGE.update(self._saved)))
        self.sleep = mock.patch.object(gc.time, "sleep")
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def test_qwen_dusunurken_parsed_bicim_ister(self):
        fake, cl = clients([resp("TAMAM")])
        self.assertEqual(gc.call(cl, [0], "s", "u", reasoning_effort="low", max_out=6144), "TAMAM")
        kw = fake.sent[0]
        self.assertEqual(kw["extra_body"], {"reasoning_format": "parsed"})
        self.assertEqual(kw["max_completion_tokens"], 6144)   # 3500 tavanına kırpılmaz
        self.assertEqual(kw["reasoning_effort"], "low")

    def test_dusunmesiz_cagri_degismez(self):
        fake, cl = clients([resp("Merhaba.")])
        gc.call(cl, [0], "s", "u", max_out=6144)
        self.assertNotIn("extra_body", fake.sent[0])
        self.assertEqual(fake.sent[0]["max_completion_tokens"], gc._DEFAULT_MAX_COMPLETION_TOKENS)

    def test_gpt_oss_bicim_parametresi_almaz(self):
        fake, cl = clients([resp("TAMAM")])
        gc.call(cl, [0], "s", "u", reasoning_effort="low", max_out=3072, model=GPT_OSS)
        self.assertNotIn("extra_body", fake.sent[0])

    def test_pay_dusunmeye_giderse_yeniden_gonderilmez(self):
        fake, cl = clients([resp("", finish="length", completion=6144, reasoning="x" * 20000,
                                 reasoning_tokens=6144)])
        self.assertIsNone(gc.call(cl, [0], "s", "u", reasoning_effort="low", max_out=6144, retries=3))
        self.assertEqual(len(fake.sent), 1)
        self.assertEqual(gc.USAGE[gc.MODEL]["bosa"], 6144)
        self.assertEqual(gc.USAGE[gc.MODEL]["akil"], 6144)

    def test_dusunup_bos_yanit_yeniden_gonderilmez(self):
        fake, cl = clients([resp("", completion=900, reasoning="düşündüm")])
        self.assertIsNone(gc.call(cl, [0], "s", "u", reasoning_effort="medium", max_out=8192, retries=3))
        self.assertEqual(len(fake.sent), 1)
        self.assertEqual(gc.USAGE[gc.MODEL]["bosa"], 900)

    def test_dusunmesizde_kapanmamis_blok_gorunmez_sayilir(self):
        # raw biçimde yalnızca kapanmamış düşünme geldiyse görünür yanıt yoktur: /no_think ile bir kez daha.
        fake, cl = clients([resp("<think>uzun uzun düşünme", finish="length", completion=3500),
                            resp("Kapı açıktı.")])
        self.assertEqual(gc.call(cl, [0], "s", "u"), "Kapı açıktı.")
        self.assertEqual(len(fake.sent), 2)
        self.assertTrue(fake.sent[1]["messages"][1]["content"].endswith("/no_think"))

    def test_ozet_akil_yurutmeyi_ve_bosa_gideni_yazar(self):
        _, cl = clients([resp("TAMAM", completion=1500, reasoning_tokens=1200),
                         resp("", finish="length", completion=900, reasoning="y" * 3600)])
        gc.call(cl, [0], "s", "u", reasoning_effort="low", max_out=6144)
        gc.call(cl, [0], "s", "u", reasoning_effort="low", max_out=6144)
        line = gc.usage_summary()
        self.assertIn("2 istek, 8.000 istem + 2.400 yanıt token", line)
        self.assertIn("akıl yürütme", line)
        self.assertIn("900 boşa giden", line)

    def test_tahmini_akil_yurutme_isaretlenir(self):
        _, cl = clients([resp("TAMAM", completion=500, reasoning="z" * 400)])
        gc.call(cl, [0], "s", "u", reasoning_effort="low", max_out=6144)
        self.assertEqual(gc.USAGE[gc.MODEL]["akil"], 100)
        self.assertIn("~100 akıl yürütme", gc.usage_summary())


class ReviewSettingsTest(unittest.TestCase):
    def test_duzey(self):
        self.assertEqual(translate.review_reasoning(env={}), "none")
        self.assertEqual(translate.review_reasoning(env={"REVIEW_REASONING": " Medium "}), "medium")
        self.assertEqual(translate.review_reasoning(env={"REVIEW_REASONING": "çok"}), "none")
        self.assertEqual(translate.review_reasoning(GPT_OSS, env={}), "low")
        self.assertEqual(translate.review_reasoning(GPT_OSS, env={"REVIEW_REASONING": "none"}), "low")

    def test_pay(self):
        self.assertEqual(translate.review_max_out("none", env={"REVIEW_MAX_OUT": "5000"}), translate.REVIEW_MAX_OUT)
        self.assertEqual(translate.review_max_out("low", env={}), 8192)
        self.assertEqual(translate.review_max_out("medium", env={}), 10240)
        self.assertEqual(translate.review_max_out("low", env={"REVIEW_MAX_OUT": "5000"}), 5000)
        self.assertEqual(translate.review_max_out("low", env={"REVIEW_MAX_OUT": "99999"}),
                         gc.REASONING_MAX_COMPLETION_TOKENS)
        self.assertEqual(translate.review_max_out("low", GPT_OSS, env={}), translate.REVIEW_MAX_OUT_REASONING)

    def test_gozden_gecirme_duzeyi_cagriya_gider(self):
        seen = []
        with mock.patch.object(translate.gc, "call", side_effect=lambda *a, **kw: seen.append(kw) or "TAMAM"), \
                mock.patch.dict(os.environ, {"REVIEW_REASONING": "", "REVIEW_MAX_OUT": ""}):
            translate.refine_translation("x", "y", [], [0], "Ch", reasoning_effort="low")
            translate.refine_translation("x", "y", [], [0], "Ch")
            translate.refine_translation("x", "y", [], [0], "Ch", model=GPT_OSS, reasoning_effort="none")
        self.assertEqual([(k["reasoning_effort"], k["max_out"]) for k in seen],
                         [("low", 8192), ("none", translate.REVIEW_MAX_OUT), ("low", translate.REVIEW_MAX_OUT_REASONING)])

    def test_istem_tek_yerde_kurulur(self):
        system, user = translate.review_messages("Nobody came.", "Kimse gelmedi.", "Ch")
        self.assertIn("TAMAM", system)
        self.assertEqual(user, "KAYNAK:\nNobody came.\n\nİLK ÇEVİRİ:\nKimse gelmedi.")


if __name__ == "__main__":
    unittest.main()
