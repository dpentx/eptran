"""Uzun tekrar modele kısaltılarak gider, çeviride asıl sayısına açılır (lib/repetition).

Neden (2 Ocak 2027): Nekomonogatari (Kara) 12. bölümde bir parça 573 kez tekrarlanan iki sözcükten
oluşan tek bir cümleydi. Model sayıyı tutturamayıp yanıt payı bitene dek yazıyor, beş anahtarda beş
kez kesik yanıt dönüyor, parça bölünemediği için dört denemede kuyruk duracaktı. Testler kitabın
metnini değil uydurma öbekleri kullanır.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import groq_client as gc, memory as mem, repetition  # noqa: E402
import queue_worker as qw  # noqa: E402


def run_of(unit, n, sep=", "):
    return sep.join([unit] * n)


class CollapseTest(unittest.TestCase):
    def test_uzun_tekrar_uc_kopyaya_iner_sayisi_kaydedilir(self):
        text = "“" + run_of("Go away", 1) + ", " + run_of("go away", 199) + " ─ she said.”"
        short, runs = repetition.collapse(text)
        self.assertEqual(short, "“Go away, go away, go away ─ she said.”")
        self.assertEqual(runs, [{"birim": "Go away", "ayrac": ", ", "sayi": 200}])

    def test_kisa_tekrara_ve_duz_metne_dokunulmaz(self):
        for text in ("No, no, no, no. I said no.", "The door was closed. Mina did not knock.",
                     run_of("go away", repetition.MIN_REPEATS - 1)):
            with self.subTest(text=text[:20]):
                self.assertEqual(repetition.collapse(text), (text, []))

    def test_cumle_tekrari_ve_birden_cok_tekrar(self):
        text = (run_of("I love you", 12, ". ") + ". Then silence. "
                + run_of("tick", 30, " ") + " and the clock stopped.")
        short, runs = repetition.collapse(text)
        self.assertEqual(short, "I love you. I love you. I love you. Then silence. tick tick tick and the clock stopped.")
        self.assertEqual([(r["birim"], r["ayrac"], r["sayi"]) for r in runs],
                         [("I love you", ". ", 12), ("tick", " ", 30)])

    def test_sozcuk_ortasindan_baslamaz(self):
        text = "adjust die, " + run_of("just die", 20) + "."
        short, runs = repetition.collapse(text)
        self.assertEqual(runs[0]["sayi"], 20)
        self.assertTrue(short.startswith("adjust die, just die, just die, just die."))


class ExpandTest(unittest.TestCase):
    RUNS = [{"birim": "Go away", "ayrac": ", ", "sayi": 200}]

    def test_uc_kopya_asil_sayiya_acilir(self):
        out = repetition.expand("“Git buradan, git buradan, git buradan ─ dedi.”", self.RUNS)
        self.assertTrue(out.startswith("“Git buradan, git buradan,"))
        self.assertTrue(out.endswith("git buradan ─ dedi.”"))
        self.assertEqual(out.lower().count("git buradan"), 200)

    def test_fazla_ya_da_eksik_kopya_da_duzelir(self):
        for copies in (2, 3, 7):
            with self.subTest(copies=copies):
                out = repetition.expand(run_of("Defol", copies) + ". Sonra sustu.", self.RUNS)
                self.assertEqual(out.count("Defol"), 200)
                self.assertTrue(out.endswith("Defol. Sonra sustu."))

    def test_birden_cok_tekrar_sirayla_acilir(self):
        runs = [{"birim": "I love you", "ayrac": ". ", "sayi": 12}, {"birim": "tick", "ayrac": " ", "sayi": 30}]
        out = repetition.expand("Seni seviyorum. Seni seviyorum. Seni seviyorum. Sonra sessizlik. "
                                "tik tik tik ve saat durdu.", runs)
        self.assertEqual(out.count("Seni seviyorum"), 12)
        self.assertEqual(out.count("tik"), 30)
        self.assertTrue(out.endswith("tik ve saat durdu."))

    def test_kopya_yoksa_none(self):
        self.assertIsNone(repetition.expand("Bir kez gitmesini söyledi.", self.RUNS))


class WorkerTest(unittest.TestCase):
    """İşçi tekrarı modele kısaltılmış gönderir, gözden geçirme de kısaltılmışı görür, dosyaya açılmış hâli yazılır."""

    UNITS = 200

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        cwd = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, cwd)
        self.out = "output/deneme"
        os.makedirs(f"{self.out}/.originals")
        source = "“" + run_of("Go away", self.UNITS) + ".”"
        self._write(f"{self.out}/.originals/000_00.txt", source)
        self._write(f"{self.out}/.originals/000_meta.json", json.dumps({"title": "Chapter 1: Door", "total_parts": 1}))
        self._write(f"{self.out}/{mem.MEMORY_FILE}",
                    json.dumps({"characters": {"Mina": "Mina"}, "terms": {}, "style_notes": "", "summaries": []}))
        self._write("status.json", json.dumps({"book": "deneme", "total": 1, "completed": 0,
                                               "status": "running", "queue_mode": True}))
        self.prompts, self.review_sources = [], []
        self.reply = "Bölüm 1: Kapı\n\n“Git buradan, git buradan, git buradan.”"
        for target, name, value in [
            (qw, "write_status", lambda status, label="": self._write("status.json", json.dumps(status))),
            (qw, "trigger_workflow", lambda wf, **kw: None),
            (qw, "current_branch", lambda: "book/deneme"),
            (qw.subprocess, "run", lambda *a, **k: None),
            (gc, "get_clients", lambda quiet=False: []),
            (gc, "call", self._call),
            (mem.time, "sleep", lambda s: None),
        ]:
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ, {"REFINE": "1", "REVIEW_REASONING": "none",
                                           "REVIEW_MODEL": "", "REVIEW_MAX_OUT": ""})
        env.start()
        self.addCleanup(env.stop)

    def _write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def _call(self, clients, key_index, system, user, **kw):
        if system == mem._SUMMARY_SYSTEM:
            return "Kız gitmesini söyledi."
        if "çeviri editörüsün" in system:
            self.review_sources.append(user)
            return "TAMAM"
        self.prompts.append(user)
        return self.reply

    def _chapter(self):
        with open(f"{self.out}/001_deneme.txt", encoding="utf-8") as f:
            return f.read()

    def test_modele_uc_kopya_gider_dosyaya_asil_sayi_yazilir(self):
        qw.main()
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.prompts[0].lower().count("go away"), repetition.KEEP)
        self.assertTrue(self.review_sources)
        self.assertLessEqual(self.review_sources[0].lower().count("go away"), repetition.KEEP)
        self.assertEqual(self._chapter().count("uradan"), self.UNITS)
        with open("status.json", encoding="utf-8") as f:
            status = json.load(f)
        self.assertEqual(status["completed"], 1)
        self.assertNotIn("tekrar_acilamadi", status)

    def test_tekrar_bulunamazsa_kisaltilmis_yazilir_ve_not_dusulur(self):
        self.reply = "Bölüm 1: Kapı\n\n“Gitmesini defalarca söyledi.”"
        qw.main()
        self.assertIn("defalarca", self._chapter())
        with open("status.json", encoding="utf-8") as f:
            status = json.load(f)
        self.assertEqual(status["completed"], 1, "kitap durmaz")
        self.assertEqual(status["tekrar_acilamadi"], ["000_00"])


if __name__ == "__main__":
    unittest.main()
