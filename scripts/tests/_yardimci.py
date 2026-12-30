"""Testlerin ortak yardımcıları. Test dosyası değildir: adı `test*.py` kalıbına uymadığı için
`unittest discover` onu test diye toplamaz."""
import os
import pathlib
import tempfile
import unittest


class GeciciKlasorTestCase(unittest.TestCase):
    """Her teste boş bir geçici klasör verir (`self.tmp_path`, pathlib.Path); test bitince silinir.

    pytest'teki `tmp_path` ve `monkeypatch.chdir` karşılığı. CI testleri `unittest discover` ile
    koşar, pytest fixture'ı isteyen yalın fonksiyonları hiç toplamaz (bkz. test_ci_toplama.py).
    """

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_path = pathlib.Path(tmp.name)

    def chdir(self, path):
        """Çalışma klasörünü değiştirir; test bitince eskisine döner (geçici klasör silinmeden önce)."""
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(path)
