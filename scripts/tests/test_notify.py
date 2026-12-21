"""lib/notify.py için testler (ağ yok: yerel sahte ntfy sunucusu)."""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import notify  # noqa: E402


class Sink(BaseHTTPRequestHandler):
    got = []
    code = 200

    def log_message(self, *a):
        pass

    def do_POST(self):
        Sink.got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(Sink.code)
        self.end_headers()
        self.wfile.write(b"{}")


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        Sink.got, Sink.code = [], 200
        self.srv = HTTPServer(("127.0.0.1", 0), Sink)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        os.environ["NTFY_URL"] = f"http://127.0.0.1:{self.srv.server_port}/"
        os.environ["NTFY_TOPIC"] = "eptran-deneme-konu"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        os.environ.clear()
        os.environ.update(self.old)

    def test_sends_json_with_utf8_title_and_click(self):
        self.assertTrue(notify.send("knh-16 tamamlandı", "Şu an çığ gibi", url="https://x/pr/1",
                                    tags="books", priority=4))
        msg = Sink.got[0]
        self.assertEqual(msg["topic"], "eptran-deneme-konu")
        self.assertEqual(msg["title"], "knh-16 tamamlandı")
        self.assertEqual(msg["message"], "Şu an çığ gibi")
        self.assertEqual(msg["click"], "https://x/pr/1")
        self.assertEqual(msg["tags"], ["books"])
        self.assertEqual(msg["priority"], 4)

    def test_no_topic_is_silent_noop(self):
        del os.environ["NTFY_TOPIC"]
        self.assertFalse(notify.send("x", "y"))
        self.assertEqual(Sink.got, [])

    def test_server_error_never_raises(self):
        Sink.code = 500
        self.assertFalse(notify.send("x", "y"))

    def test_unreachable_server_never_raises(self):
        os.environ["NTFY_URL"] = "http://127.0.0.1:9"
        self.assertFalse(notify.send("x", "y", timeout=2))

    def test_long_message_is_truncated(self):
        notify.send("x", "a" * 10000)
        self.assertLessEqual(len(Sink.got[0]["message"]), notify.MAX_MESSAGE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
