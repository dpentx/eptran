"""İstek bütçesi ve gözden geçirme (Aralık 2026, knh-3 logları).

Groq bu modelde istemi ITPM 7.000 ile sınırlıyor; en büyük istek gözden geçirmeydi (bağlam + kaynak +
çeviri) ve çoğu parçada sessizce atlanıyordu. Buradaki testler: tuzak listesinin ve seri notlarının
parçaya göre süzülmesi, gözden geçirmenin hikâyesiz bağlamla ve yalnızca düzeltme çiftleriyle
çalışması, yanıt payının beklenen boyuta göre ayarlanması, parça hedefi ve 8 anahtar desteği.
"""
import json
import os
import re
import sys
import tempfile
import types
import unittest

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from groq import APIStatusError  # noqa: E402

from lib import groq_client as gc, memory as mem, pitfalls  # noqa: E402
import queue_worker as qw  # noqa: E402
import retranslate  # noqa: E402
import translate  # noqa: E402
from tests.test_groq_limits import FakeClient, FakeClock, ok, per_day  # noqa: E402

_REQ = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
ENTRIES = [
    {"pattern": "eunuch", "avoid": "sağır", "correct": "hadım"},
    {"pattern": "cleaver", "avoid": "balta", "correct": "satır"},
    {"pattern": "stole a glance", "avoid": "fısıltıyla bakış", "correct": "göz ucuyla baktı"},
    {"pattern": "let (oneself) go", "avoid": "kendine gelip gitmek", "correct": "kendini bırakmak"},
    {"pattern": "\"Boy!\" / \"Man!\" (şaşkınlık)", "correct": "Vay be!"},
    {"pattern": "lady-in-waiting / ladies-in-waiting", "avoid": "hazinedar", "correct": "nedime"},
]


def bucket_error(bucket, limit, requested):
    msg = (f"Error code: 413 - {{'error': {{'message': 'Request too large for model `qwen/qwen3.8-27b` in "
           f"organization `org_test` service tier `on_demand` on tokens per minute ({bucket}): "
           f"Limit {limit}, Requested {requested}, please reduce your message size and try again.'}}}}")
    return APIStatusError(msg, response=httpx.Response(413, request=_REQ), body=None)


class PitfallFilterTest(unittest.TestCase):
    def setUp(self):
        self._load = pitfalls._load_entries
        pitfalls._load_entries = lambda: [dict(e) for e in ENTRIES]

    def tearDown(self):
        pitfalls._load_entries = self._load

    def test_yalnizca_metinde_gecen_kaliplar(self):
        ctx = pitfalls.build_context(source_text="The eunuchs bowed. She glanced at the ladies-in-waiting.")
        self.assertIn('"eunuch"', ctx)                 # çoğul
        self.assertIn('"stole a glance"', ctx)         # "glanced": anlamlı sözcüklerden biri yeter
        self.assertIn("lady-in-waiting", ctx)          # seçeneklerden biri
        self.assertNotIn("cleaver", ctx)
        self.assertIn("let (oneself) go", ctx)         # süzülecek sözcüğü yok: her zaman
        self.assertIn('"Boy!"', ctx)

    def test_metin_verilmezse_hepsi(self):
        ctx = pitfalls.build_context()
        for e in ENTRIES:
            self.assertIn(e["correct"], ctx)


class NoteFilterTest(unittest.TestCase):
    MEMORY = {
        "characters": {"Consort Lihua": "Lihua Hanım", "Jinshi": "Jinshi"},
        "terms": {"consort": "eş", "The Apothecary Diaries": "Eczacı Günlükleri"},
        "series_notes": ["Lihua hiçbir ciltte imparatoriçe değildir: 'Consort Lihua' = 'Lihua Hanım'.",
                         "Seri adı her yerde 'Eczacı Günlükleri' ('The Apothecary Diaries').",
                         "consort (genel) = eş; 'Konsort' yalnızca dört yüksek eş için.",
                         "Klan adlarında 'klan' küçük harfle yazılır."],
        "summaries": ["Bölüm 1: özet"], "style_notes": "Üçüncü şahıs.",
        "onceki_cilt": {"slug": "knh-1", "ozet": "önceki"},
    }

    def ctx(self, text, **kw):
        return mem.build_context(self.MEMORY, source_text=text, **kw)

    def test_kucuk_harfli_genel_sozcuk_ad_parcasini_tetiklemez(self):
        # "apothecary" Maomao'nun mesleği: seri adı notu her parçaya giriyordu.
        ctx = self.ctx("The apothecary mixed herbs for Jinshi.")
        self.assertNotIn("Seri adı", ctx)
        self.assertNotIn("Lihua hiçbir", ctx)

    def test_ad_olarak_gecen_parca_ve_tam_terim_tetikler(self):
        ctx = self.ctx("Lihua’s maid bowed. Every consort was there. She read The Apothecary Diaries.")
        self.assertIn("Lihua hiçbir", ctx)              # parça büyük harfle (iyelikli) geçti
        self.assertIn("consort (genel)", ctx)           # tam terim: büyük/küçük harf duyarsız
        self.assertIn("Seri adı", ctx)                  # tam anahtar geçti
        self.assertIn("Klan adlarında", ctx)            # hiçbir ada bağlı olmayan not hep gelir

    def test_gozden_gecirme_baglaminda_hikaye_yok(self):
        full = self.ctx("Jinshi smiled.")
        review = self.ctx("Jinshi smiled.", include_story=False)
        for part in ("Önceki cilt", "Stil:", "Önceki bölümler"):
            self.assertIn(part, full)
            self.assertNotIn(part, review)
        self.assertIn("Jinshi → Jinshi", review)
        self.assertEqual(mem.build_context({"summaries": ["x"]}, source_text="a", include_story=False), "")

    def test_gozden_gecirme_baglaminda_seri_notu_yok(self):
        text = "Consort Lihua bowed. Every consort was there."
        self.assertIn("consort (genel)", self.ctx(text, include_story=False))
        lean = self.ctx(text, include_story=False, include_notes=False)
        self.assertNotIn("Seri notları", lean)
        self.assertIn("Lihua Hanım", lean)  # sözlük kalır


TRANSLATION = ("Maomao başını salladı. “Bunu yapmam,” dedi. Jinshi gülümsedi.\n\n"
               "Gaoshun kapıyı açtı. Kimse içeri girmedi.")


class ApplyReviewTest(unittest.TestCase):
    def test_tamam_degistirmez(self):
        self.assertEqual(translate.apply_review(TRANSLATION, "TAMAM"), (TRANSLATION, 0, 0, None))

    def test_duzeltme_uygulanir_digerine_dokunulmaz(self):
        reply = "ESKİ: Kimse içeri girmedi.\nYENİ: Herkes içeri girdi."
        text, applied, missed, problem = translate.apply_review(TRANSLATION, reply)
        self.assertIsNone(problem)
        self.assertEqual((applied, missed), (1, 0))
        self.assertEqual(text, TRANSLATION.replace("Kimse içeri girmedi.", "Herkes içeri girdi."))

    def test_duz_tirnakla_kopyalanan_cumle_de_bulunur(self):
        reply = 'ESKİ: "Bunu yapmam," dedi.\nYENİ: "Bunu yaparım," dedi.'
        text, applied, _, _ = translate.apply_review(TRANSLATION, reply)
        self.assertEqual(applied, 1)
        self.assertIn("Bunu yaparım", text)
        self.assertIn("Jinshi gülümsedi.", text)

    def test_kalin_numarali_ve_tirnakli_yazim(self):
        reply = ('1. **ESKİ:** "Kimse içeri girmedi."\n\n   **YENİ:** "Herkes içeri girdi."\n\n'
                 "- Eski: Gaoshun kapıyı açtı.\n- Yeni: Gaoshun kapıyı ardına kadar açtı.")
        text, applied, missed, problem = translate.apply_review(TRANSLATION, reply)
        self.assertIsNone(problem)
        self.assertEqual((applied, missed), (2, 0))
        self.assertTrue(text.endswith("Gaoshun kapıyı ardına kadar açtı. Herkes içeri girdi."), text)

    def test_silme_ve_bulunamayan(self):
        reply = ("ESKİ: Jinshi gülümsedi.\nYENİ:\n"
                 "ESKİ: Böyle bir cümle yok.\nYENİ: Olsun.")
        text, applied, missed, problem = translate.apply_review(TRANSLATION, reply)
        self.assertIsNone(problem)
        self.assertEqual((applied, missed), (1, 1))
        self.assertNotIn("Jinshi", text)
        self.assertIn("dedi.\n\nGaoshun", text)  # silinen cümlenin önündeki boşluk da gitti

    def test_bicim_disi_ve_asiri_yanitlar_reddedilir(self):
        for reply in ("Elbette! İşte düzeltilmiş tam çeviri: ...",
                      "\n".join(f"ESKİ: Maomao başını salladı.\nYENİ: {i}" for i in range(30))):
            text, applied, _, problem = translate.apply_review(TRANSLATION, reply)
            self.assertTrue(problem)
            self.assertEqual((text, applied), (TRANSLATION, 0))
        reply = "ESKİ: Maomao başını salladı. “Bunu yapmam,” dedi. Jinshi gülümsedi.\nYENİ:"
        self.assertTrue(translate.apply_review(TRANSLATION, reply)[3], "metnin çoğu silinmez")


class RequestShapeTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self._call, self._pit = gc.call, pitfalls.build_context

        def fake_call(clients, key_index, system_msg, user_msg, **kw):
            self.calls.append({"system": system_msg, "user": user_msg, **kw})
            return self.reply
        gc.call = fake_call
        pitfalls.build_context = lambda source_text=None, examples=False: f"TUZAKLAR[{(source_text or '')[:12]}]"

    def tearDown(self):
        gc.call, pitfalls.build_context = self._call, self._pit

    def test_ceviri_payi_kaynaga_gore_ve_tuzaklar_parcaya_gore(self):
        self.reply = "Çeviri."
        text = "word " * 900
        translate.translate_chapter({"title": "Ch", "text": text}, [], [0], "", "", 0, 1)
        call = self.calls[0]
        self.assertEqual(call["max_out"], translate._expected_output_tokens(text))
        self.assertTrue(1024 <= call["max_out"] < 3500)
        self.assertIn("TUZAKLAR[word word wo]", call["system"])

    def test_gozden_gecirme_kucuk_payla_ve_duzeltme_bicimiyle(self):
        self.reply = "ESKİ: Kimse içeri girmedi.\nYENİ: Herkes içeri girdi."
        out = translate.refine_translation("Nobody came in.", TRANSLATION, [], [0], "Ch",
                                           memory_ctx="HAFIZA", protected_str="")
        call = self.calls[0]
        self.assertEqual(call["max_out"], translate.REVIEW_MAX_OUT)
        self.assertEqual(call["reasoning_effort"], "none")  # "low" bütün payı düşünmeye harcadı
        self.assertIn("YANIT BİÇİMİ", call["system"])
        self.assertIn("TUZAKLAR[Nobody came ]", call["system"])
        self.assertIn("Herkes içeri girdi.", out)

    def test_gozden_gecirme_yaniti_bozuksa_orijinal_kalir(self):
        self.reply = "İşte tam metin: bambaşka bir çeviri"
        self.assertEqual(translate.refine_translation("x", TRANSLATION, [], [0], "Ch"), TRANSLATION)


class BucketAwareCallTest(unittest.TestCase):
    def setUp(self):
        self._time = gc.time
        self.clock = FakeClock()
        gc.time = types.SimpleNamespace(time=self.clock.time, sleep=self.clock.sleep)
        self.log = []

    def tearDown(self):
        gc.time = self._time

    def clients(self, *scripts):
        return [{"client": FakeClient(s, self.log, i + 1), "locked_until": 0, "id": i + 1}
                for i, s in enumerate(scripts)]

    def test_itpm_anahtar_gezmeden_hemen_vazgecer(self):
        cl = self.clients([bucket_error("ITPM", 7000, 7453)], [ok()], [ok()])
        self.assertIsNone(gc.call(cl, [0], "s", "u"))
        self.assertEqual(len(self.log), 1, "aynı sınırdaki diğer hesaplarda boşa istek yok")

    def test_otpm_anahtar_dinlendirilir_pay_degismez(self):
        # knh-3, 24 Aralık: aynı key 3500 ve 1750 payla ikisinde de "Requested 1123" verdi; pay
        # küçültmek işe yaramıyor. Key dinlenir, sıradaki hesap aynı payla dener.
        cl = self.clients([bucket_error("OTPM", 1000, 1123)], [ok()])
        self.assertEqual(gc.call(cl, [0], "s", "u"), "Merhaba dünya.")
        self.assertEqual(self.log, [(1, 3500), (2, 3500)])
        self.assertEqual(cl[0]["locked_until"], 1000.0 + gc.OTPM_COOLDOWN)

    def test_otpm_dinlenince_gecerse_devam(self):
        busy = bucket_error("OTPM", 1000, 1768)
        cl = self.clients([busy, ok()], [busy])
        self.assertEqual(gc.call(cl, [0], "s", "u"), "Merhaba dünya.")
        self.assertEqual(self.log, [(1, 3500), (2, 3500), (1, 3500)])
        self.assertNotIn("otpm_strikes", cl[0], "başarı sayacı sıfırlar")

    def test_ayni_keyde_ikinci_otpm_uzun_kilit_pay_kuculmez(self):
        # 09:47: key 3 üç dakika boyunca aynı "Requested 2938"i verdi, diğer üç hesap günlük payda.
        busy = bucket_error("OTPM", 1000, 2938)
        cl = self.clients([busy, busy], [per_day()])
        with self.assertRaises(gc.AllKeysLockedError) as ctx:
            gc.call(cl, [0], "s", "u", max_out=2938)
        self.assertEqual(self.log, [(1, 2938), (2, 2938), (1, 2938)])
        self.assertEqual(ctx.exception.wait_seconds, gc.OTPM_LONG_LOCK)

    def test_istenen_pay_ilk_istekte_kullanilir_sigmazsa_tam_payla_bir_kez(self):
        cl = self.clients([ok("Yarım", finish="length"), ok()])
        self.assertEqual(gc.call(cl, [0], "s", "u", max_out=1500), "Merhaba dünya.")
        self.assertEqual(self.log, [(1, 1500), (1, 3500)])


class RefineSwitchTest(unittest.TestCase):
    def test_varsayilan_acik_repo_degiskeniyle_kapanir(self):
        self.assertTrue(translate.refine_enabled({}))
        self.assertTrue(translate.refine_enabled({"REFINE": ""}))  # tanımsız repo değişkeni
        self.assertTrue(translate.refine_enabled({"REFINE": "1"}))
        for off in ("0", "off", "false", "kapalı"):
            self.assertFalse(translate.refine_enabled({"REFINE": off}), off)

    def test_yeniden_ceviri_kapaliysa_gozden_gecirmez(self):
        saved = os.environ.get("REFINE")
        os.environ["REFINE"] = "0"
        try:
            t = retranslate.Translator([], [0], deadline=float("inf"))
        finally:
            os.environ.pop("REFINE") if saved is None else os.environ.__setitem__("REFINE", saved)
        t._translate = lambda *a, **k: "çeviri"

        def no_refine(*a, **k):
            raise AssertionError("gözden geçirme çağrılmamalı")
        t._refine = no_refine
        self.assertEqual(t.chunk("Ch", "text", "", "", 0, 1, ""), "çeviri")


class ReviewModelTest(unittest.TestCase):
    """Gözden geçirme başka bir modelle (ayrı günlük pay) ve kuru modda (yalnızca log) çalışabilir."""

    def setUp(self):
        self.calls = []
        self._call = gc.call

        def fake_call(clients, key_index, system_msg, user_msg, **kw):
            self.calls.append(kw)
            return "ESKİ: Kimse içeri girmedi.\nYENİ: Herkes içeri girdi."
        gc.call = fake_call

    def tearDown(self):
        gc.call = self._call

    def test_mod_ve_model_degiskenleri(self):
        self.assertEqual(translate.refine_mode({}), "apply")
        self.assertEqual(translate.refine_mode({"REFINE": "0"}), "off")
        self.assertEqual(translate.refine_mode({"REFINE": "dry"}), "dry")
        self.assertEqual(translate.review_model({}), gc.MODEL)
        self.assertEqual(translate.review_model({"REVIEW_MODEL": " openai/gpt-oss-120b "}),
                         "openai/gpt-oss-120b")

    def test_kuru_mod_uygulamaz_loga_yazar(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out = translate.refine_translation("Nobody came in.", TRANSLATION, [], [0], "Ch",
                                               dry_run=True)
        self.assertEqual(out, TRANSLATION)
        self.assertIn("UYGULANMADI", buf.getvalue())
        self.assertIn("YENİ: Herkes içeri girdi.", buf.getvalue())

    def test_akil_yurutmesi_kapanmayan_model_icin_ayar(self):
        translate.refine_translation("x", TRANSLATION, [], [0], "Ch", model="openai/gpt-oss-120b")
        kw = self.calls[-1]
        self.assertEqual(kw["model"], "openai/gpt-oss-120b")
        self.assertEqual(kw["reasoning_effort"], "low")
        self.assertEqual(kw["max_out"], translate.REVIEW_MAX_OUT_REASONING)
        translate.refine_translation("x", TRANSLATION, [], [0], "Ch")
        self.assertEqual((self.calls[-1]["model"], self.calls[-1]["reasoning_effort"]), (gc.MODEL, "none"))

    def test_model_istege_gider(self):
        log = []
        cl = [{"client": FakeClient([ok()], log, 1), "locked_until": 0, "id": 1}]
        gc.call = self._call
        sent = []
        orig_create = cl[0]["client"].create
        cl[0]["client"].chat.completions.create = lambda **kw: sent.append(kw["model"]) or orig_create(**kw)
        gc.call(cl, [0], "s", "u", model="openai/gpt-oss-120b")
        self.assertEqual(sent, ["openai/gpt-oss-120b"])


class UsageSummaryTest(unittest.TestCase):
    def setUp(self):
        self._saved = dict(gc.USAGE)
        gc.USAGE.clear()

    def tearDown(self):
        gc.USAGE.clear()
        gc.USAGE.update(self._saved)

    def test_basarili_yanitlarin_tokenlari_model_basina_toplanir(self):
        def resp(p, c):
            r = ok()
            r.usage = types.SimpleNamespace(prompt_tokens=p, completion_tokens=c)
            return r
        log = []
        cl = [{"client": FakeClient([resp(4600, 1800), resp(4300, 40)], log, 1), "locked_until": 0, "id": 1}]
        gc.call(cl, [0], "s", "u")
        gc.call(cl, [0], "s", "u", model="openai/gpt-oss-120b")
        self.assertEqual(gc.USAGE[gc.MODEL], {"istek": 1, "istem": 4600, "yanit": 1800})
        self.assertIn("openai/gpt-oss-120b 1 istek, 4.300 istem + 40 yanıt token", gc.usage_summary())
        gc.USAGE.clear()
        self.assertEqual(gc.usage_summary(), "")


class ResplitTest(unittest.TestCase):
    def setUp(self):
        self._run = qw.subprocess.run
        qw.subprocess.run = lambda *a, **k: None  # git yok
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        qw.subprocess.run = self._run

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return f.read()

    def test_eski_hedefli_buyuk_parca_istek_atmadan_bolunur(self):
        big = "\n\n".join(f"Paragraf {i}. " + " ".join(["kelime"] * 99) for i in range(30))  # ~3.000 kelime
        self.write("000_00.txt", "önceki")
        self.write("000_01.txt", big)
        self.write("000_02.txt", "sonraki parça")
        meta = {"title": "Ch", "total_parts": 3}
        self.write("000_meta.json", json.dumps(meta))
        n = qw._resplit_oversized(self.dir, 0, 1, 3, big, meta)
        self.assertEqual(n, 3)
        self.assertEqual(meta["total_parts"], 5)
        self.assertEqual(json.loads(self.read("000_meta.json"))["total_parts"], 5)
        self.assertEqual(self.read("000_00.txt"), "önceki")
        self.assertEqual(self.read("000_04.txt"), "sonraki parça")
        pieces = [self.read(f"000_0{i}.txt") for i in (1, 2, 3)]
        self.assertEqual("\n\n".join(pieces), big)  # metin ve sıra aynen korunur
        self.assertTrue(all(len(p.split()) <= 1300 for p in pieces))

    def test_hedefe_yakin_parcaya_dokunulmaz(self):
        text = "kelime " * 1200
        self.assertEqual(qw._resplit_oversized(self.dir, 0, 0, 1, text, {"total_parts": 1}), 0)


class RecordingClient(FakeClient):
    """FakeClient + gönderilen kullanıcı mesajlarını kaydeder."""

    def __init__(self, script, log, kid, users):
        super().__init__(script, log, kid)
        self.users = users

    def create(self, **kw):
        self.users.append(kw["messages"][1]["content"])
        return super().create(**kw)


class HiddenThinkingTest(unittest.TestCase):
    """knh-3, 24 Aralık 09:43: aynı parça iki hesapta görünür tek kelime olmadan payı bitirdi."""

    def setUp(self):
        self._time = gc.time
        self.clock = FakeClock()
        gc.time = types.SimpleNamespace(time=self.clock.time, sleep=self.clock.sleep)
        self.log, self.users = [], []

    def tearDown(self):
        gc.time = self._time

    def clients(self, *scripts):
        return [{"client": RecordingClient(s, self.log, i + 1, self.users), "locked_until": 0, "id": i + 1}
                for i, s in enumerate(scripts)]

    def test_bos_kesilme_no_think_ile_ayni_payla_bir_kez(self):
        cl = self.clients([ok("", finish="length")], [ok()])
        self.assertEqual(gc.call(cl, [0], "s", "metin", max_out=2000), "Merhaba dünya.")
        self.assertEqual(self.log, [(1, 2000), (2, 2000)])
        self.assertEqual(self.users[0], "metin")
        self.assertTrue(self.users[1].endswith("/no_think"))

    def test_no_think_de_bos_donerse_hemen_vazgecilir(self):
        cl = self.clients([ok("", finish="length")], [ok("", finish="length")], [ok()])
        self.assertIsNone(gc.call(cl, [0], "s", "metin"))
        self.assertEqual(len(self.log), 2, "eskiden aynı parça 4-5 kez 3.500 token yakıyordu")

    def test_dolu_ama_kesik_yanit_tam_payla_denenir(self):
        cl = self.clients([ok("Yarım", finish="length")], [ok()])
        self.assertEqual(gc.call(cl, [0], "s", "metin", max_out=1500), "Merhaba dünya.")
        self.assertEqual(self.log, [(1, 1500), (2, 3500)])
        self.assertNotIn("/no_think", self.users[1])

    def test_dusunme_acikken_kesilen_yanit_yeniden_gonderilmez(self):
        # Eskiden pay 3500'e büyütülüp bir kez daha gönderiliyordu: düşünme aynı payı yine yiyor, kayıp
        # ikiye katlanıyordu (knh-3, 24 Aralık 2026). Bkz. test_akil_yurutme.py.
        cl = self.clients([ok("", finish="length")], [ok("", finish="length")], [ok()])
        self.assertIsNone(gc.call(cl, [0], "s", "u", reasoning_effort="low", max_out=2048, retries=0))
        self.assertEqual(self.log, [(1, 2048)])

    def test_anahtar_yansirsa_temizlenir(self):
        self.assertEqual(gc.clean_output("Merhaba.\n\n/no_think"), "Merhaba.")


class ChunkAndKeysTest(unittest.TestCase):
    def test_parca_hedefi_bin_kelime(self):
        paras = ["kelime " * 100] * 25  # 2.500 kelime
        chunks = translate._chunk("\n\n".join(paras))
        self.assertGreaterEqual(len(chunks), 2)
        self.assertTrue(all(len(c.split()) <= 1300 for c in chunks), [len(c.split()) for c in chunks])
        self.assertEqual(len(translate._chunk("kelime " * 1100)), 1)  # %15 pay içinde tek parça

    def test_sekiz_anahtara_kadar(self):
        saved = {k: os.environ.get(k) for k in [f"GROQ_API_KEY_{i}" for i in range(1, 9)] + ["GROQ_API_KEY"]}
        try:
            for k in saved:
                os.environ.pop(k, None)
            os.environ.update({"GROQ_API_KEY_1": "a", "GROQ_API_KEY_5": "b", "GROQ_API_KEY_6": "c"})
            self.assertEqual([c["id"] for c in gc.get_clients()], [1, 5, 6])
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_is_akislari_yeni_anahtarlari_aktarir(self):
        wf_dir = os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows")
        for name in sorted(os.listdir(wf_dir)):
            with open(os.path.join(wf_dir, name), encoding="utf-8") as f:
                src = f.read()
            if "GROQ_API_KEY_4" in src:
                for i in (5, 6):
                    self.assertRegex(src, rf"GROQ_API_KEY_{i}: \$\{{\{{ secrets\.GROQ_API_KEY_{i} \}}\}}", name)


if __name__ == "__main__":
    unittest.main()
