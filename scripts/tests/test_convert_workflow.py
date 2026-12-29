"""
Yarıda kalan yayın (knh-3, 24 Aralık 2026): takılan Gemini isteği ciltlemeyi 30 dakika bekletip kitabı
yayımlatmamıştı. Çalıştırma: cd scripts && python -m unittest tests.test_convert_workflow
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import yaml

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))


class ConvertWorkflowTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, ".github/workflows/convert.yml"), encoding="utf-8") as f:
            self.job = yaml.safe_load(f)["jobs"]["convert"]
        self.steps = {s["name"]: s for s in self.job["steps"]}

    def test_optional_summary_cannot_block_publish(self):
        step = self.steps["Volume summary"]
        self.assertTrue(step["continue-on-error"])
        self.assertLess(step["timeout-minutes"], self.job["timeout-minutes"] / 2)

    def needed(self, status, force):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "status.json"), "w") as f:
                json.dump(status, f)
            out = os.path.join(d, "out")
            subprocess.run(["bash", "-e", "-c", self.steps["Check if conversion needed"]["run"]], cwd=d, check=True,
                           env={**os.environ, "MAIN_CODE": ROOT, "GITHUB_OUTPUT": out, "FORCE": force})
            return open(out).read().strip()

    def test_force_reruns_finished_conversion(self):
        done = {"status": "completed", "review_status": "completed", "convert_status": "completed"}
        self.assertEqual(self.needed(done, "false"), "needed=no")
        self.assertEqual(self.needed(done, "true"), "needed=yes")
        self.assertEqual(self.needed({**done, "convert_status": ""}, "false"), "needed=yes")
        self.assertEqual(self.needed({"status": "running"}, "true"), "needed=no", "bitmemiş çeviri ciltlenmez")


class GeminiTimeoutTest(unittest.TestCase):
    def test_hanging_server_does_not_hang_us(self):
        try:
            from lib import gemini_client as gem
        except ImportError:
            self.skipTest("google-genai kurulu değil")
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(5)                       # bağlantıyı kabul eder, hiç yanıt vermez
        self.addCleanup(server.close)
        env = {"GEMINI_API_KEY": "x", "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.getsockname()[1]}",
               "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
        with mock.patch.dict(os.environ, env), mock.patch.object(gem, "REQUEST_TIMEOUT_MS", 1000), \
                mock.patch.object(gem, "MAX_EMPTY_RETRIES", 0):
            start = time.time()
            self.assertIsNone(gem.call(gem.get_clients(), [0], "s", "u"))
        self.assertLess(time.time() - start, 15)


if __name__ == "__main__":
    unittest.main()
