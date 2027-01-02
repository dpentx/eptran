"""Yükleme sitesinin sunucu tarafı (api/upload.js, api/status.js) testleri Node'da koşar: tests/js/*_test.mjs.
CI yalnızca `python -m unittest discover` çalıştırdığı için buradan çağrılır. Node yoksa atlanır (GitHub'ın
ubuntu-latest makinesinde var). tests/js/upload_smoke.mjs birim testi değildir (gerçek GitHub), burada koşmaz."""
import glob
import os
import shutil
import subprocess
import unittest

JS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "js")


@unittest.skipUnless(shutil.which("node"), "node yok")
class UploadApiTest(unittest.TestCase):
    def test_node_testleri(self):
        tests = sorted(glob.glob(os.path.join(JS_DIR, "*_test.mjs")))
        self.assertGreaterEqual(len(tests), 2)
        proc = subprocess.run(["node", "--test", *tests], capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout[-4000:] + proc.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
