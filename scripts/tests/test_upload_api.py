"""api/upload.js (yükleme sitesinin sunucu tarafı) testleri Node'da koşar: tests/js/upload_api_test.mjs.
CI yalnızca `python -m unittest discover` çalıştırdığı için buradan çağrılır. Node yoksa atlanır (GitHub'ın
ubuntu-latest makinesinde var)."""
import os
import shutil
import subprocess
import unittest

JS_TEST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "js", "upload_api_test.mjs")


@unittest.skipUnless(shutil.which("node"), "node yok")
class UploadApiTest(unittest.TestCase):
    def test_node_testleri(self):
        proc = subprocess.run(["node", "--test", JS_TEST], capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout[-4000:] + proc.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
