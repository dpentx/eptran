"""queue-worker.yml yalnızca requirements-worker.txt'yi kurar (her koşuda ~12 sn ve ~300 MB indirme
kazancı). İşçinin yoluna modül düzeyinde ağır bir paket (pymupdf, pdfplumber, google-genai...)
girerse bu test kırmızı olur; o zaman paketi requirements-worker.txt'ye ekle ya da içe aktarmayı
kullanıldığı fonksiyonun içine taşı."""
import os
import subprocess
import sys
import unittest

SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT = os.path.dirname(SCRIPTS)
HEAVY = ("fitz", "pymupdf", "pdfplumber", "pdfminer", "google", "requests")

PROBE = f"""
import importlib.abc, sys
class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in {HEAVY!r}:
            raise ImportError("işçide kurulu değil: " + name)
        return None
sys.meta_path.insert(0, Blocker())
sys.path.insert(0, {SCRIPTS!r})
import queue_worker  # noqa: F401
"""


def _names(path):
    with open(path, encoding="utf-8") as f:
        return {line.split("#")[0].strip().lower() for line in f if line.split("#")[0].strip()}


class WorkerRequirementsTest(unittest.TestCase):
    def test_isci_agir_paketleri_modul_duzeyinde_ice_aktarmaz(self):
        r = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True,
                           cwd=ROOT, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])

    def test_hafif_liste_tam_listenin_alt_kumesi(self):
        light = _names(os.path.join(ROOT, "requirements-worker.txt"))
        self.assertLessEqual({"groq", "ebooklib", "beautifulsoup4", "lxml", "pillow"}, light)
        self.assertLessEqual(light, _names(os.path.join(ROOT, "requirements.txt")))

    def test_is_akisi_hafif_listeyi_kurar(self):
        with open(os.path.join(ROOT, ".github", "workflows", "queue-worker.yml"), encoding="utf-8") as f:
            wf = f.read()
        self.assertIn('pip install -r "$MAIN_CODE/requirements-worker.txt"', wf)
        self.assertIn("requirements-worker.txt | tar", wf)  # main'den arşive giriyor


if __name__ == "__main__":
    unittest.main()
