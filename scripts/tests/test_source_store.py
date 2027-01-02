"""lib/source_store: kaynak epub'lar private eptran-source'ta; okuyan her yer önce yerel dosyaya, yoksa
oraya bakar. İndirilen dosya repo klasörüne değil önbelleğe yazılır (yoksa `git add -A` onu yeniden public
repoya commit'lerdi)."""
import base64
import io
import json
import os
import sys
import unittest
from unittest import mock
from urllib.error import HTTPError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import source_store as ss  # noqa: E402
from tests._yardimci import GeciciKlasorTestCase  # noqa: E402


class FakeGitHub:
    """eptran-source'un contents API'si: {yol: bayt}."""

    def __init__(self, files=None):
        self.files = dict(files or {})
        self.requests = []
        self.conflict_on_delete = False

    def __call__(self, req, timeout=None):
        url, method = req.full_url, req.get_method()
        path = url.split("/contents/", 1)[1].split("?", 1)[0]
        self.requests.append((method, path, req.headers.get("Accept")))
        if req.headers.get("Authorization") != "Bearer tok":
            raise HTTPError(url, 401, "yetkisiz", {}, io.BytesIO(b""))
        if method == "GET":
            if path not in self.files:
                raise HTTPError(url, 404, "yok", {}, io.BytesIO(b""))
            if req.headers.get("Accept") == "application/vnd.github.raw":
                return io.BytesIO(self.files[path])
            return io.BytesIO(json.dumps({"type": "file", "sha": f"sha-{path}"}).encode())
        body = json.loads(req.data)
        if method == "PUT":
            if path in self.files and body.get("sha") != f"sha-{path}":
                raise HTTPError(url, 422, "sha eksik", {}, io.BytesIO(b""))
            self.files[path] = base64.b64decode(body["content"])
            return io.BytesIO(b"{}")
        if method == "DELETE":
            if self.conflict_on_delete:
                raise HTTPError(url, 409, "değişti", {}, io.BytesIO(b""))
            assert body["sha"] == f"sha-{path}"
            del self.files[path]
            return io.BytesIO(b"{}")
        raise AssertionError(method)


class SourceStoreTest(GeciciKlasorTestCase):
    def setUp(self):
        super().setUp()
        self.chdir(self.tmp_path)
        self.gh = FakeGitHub({"input/.originals/knh-15.epub": b"PK-epub"})
        for p in (mock.patch.object(ss, "urlopen", self.gh),
                  mock.patch.dict(os.environ, {"EPTRAN_SOURCE_TOKEN": "tok",
                                               "RUNNER_TEMP": os.path.join(self.tmp_path, "runner")})):
            p.start()
            self.addCleanup(p.stop)

    def test_yerel_dosya_varsa_aga_cikilmaz(self):
        os.makedirs("input/.originals")
        with open("input/.originals/knh-15.epub", "wb") as f:
            f.write(b"yerel")
        self.assertEqual(ss.find("knh-15"), os.path.join("input/.originals", "knh-15.epub"))
        self.assertEqual(self.gh.requests, [])

    def test_yoksa_eptran_sourcetan_onbellege_iner(self):
        path = ss.find("knh-15")
        self.assertTrue(path.startswith(os.path.join(self.tmp_path, "runner")), "repo klasörüne yazılmaz")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"PK-epub")
        self.assertFalse(os.path.exists("input"))
        ss.find("knh-15")
        self.assertEqual(len(self.gh.requests), 1, "ikinci kez önbellekten")

    def test_pdf_de_aranir_yoksa_none(self):
        self.gh.files["input/.originals/kitap.pdf"] = b"%PDF"
        self.assertTrue(ss.find("kitap").endswith("kitap.pdf"))
        self.assertIsNone(ss.find("olmayan"))

    def test_yerel_klasor_mutlak_yol_olsa_da_uzak_yol_sabit(self):
        # health_check mutlak bir originals_dir verir; uzaktaki yol yine input/.originals/<slug>.epub.
        path = ss.find("knh-15", os.path.join(self.tmp_path, "eptran", "input", ".originals"))
        self.assertIsNotNone(path)
        self.assertEqual(self.gh.requests[-1][1], "input/.originals/knh-15.epub")

    def test_token_yoksa_sessizce_none(self):
        with mock.patch.dict(os.environ, {"EPTRAN_SOURCE_TOKEN": ""}):
            self.assertIsNone(ss.find("knh-15"))
            self.assertFalse(ss.exists("input/.originals/knh-15.epub"))
        self.assertEqual(self.gh.requests, [])

    def test_exists(self):
        self.assertTrue(ss.exists("input/.originals/knh-15.epub"))
        self.assertFalse(ss.exists("input/.originals/yok.epub"))

    def test_yazma_ve_ustune_yazma_ve_silme(self):
        ss.put("input/.originals/yeni.epub", b"v1", "ekle")
        ss.put("input/.originals/yeni.epub", b"v2", "güncelle")
        self.assertEqual(self.gh.files["input/.originals/yeni.epub"], b"v2")
        with open(ss.locate("input/.originals/yeni.epub"), "rb") as f:
            self.assertEqual(f.read(), b"v2", "önbellek de güncel")
        self.assertTrue(ss.delete("input/.originals/yeni.epub", "sil"))
        self.assertNotIn("input/.originals/yeni.epub", self.gh.files)
        self.assertFalse(ss.delete("input/.originals/yeni.epub", "sil"))

    def test_sha_verilince_yalniz_o_surum_silinir(self):
        # Kuyruk dosyası işlenirken aynı adla yeniden yüklendiyse yeni sürüm kalmalı.
        self.gh.files["queue/knh-17.epub"] = b"yeni"
        self.assertFalse(ss.delete("queue/knh-17.epub", "sil", sha="eski-sha"))
        self.assertIn("queue/knh-17.epub", self.gh.files)
        self.assertNotIn("DELETE", [r[0] for r in self.gh.requests])
        self.assertTrue(ss.delete("queue/knh-17.epub", "sil", sha="sha-queue/knh-17.epub"))
        self.assertNotIn("queue/knh-17.epub", self.gh.files)

    def test_silerken_yaris_409_dosya_kalir(self):
        self.gh.files["queue/knh-17.epub"] = b"x"
        self.gh.conflict_on_delete = True
        self.assertFalse(ss.delete("queue/knh-17.epub", "sil"))
        self.assertIn("queue/knh-17.epub", self.gh.files)

    def test_blob_sha_git_ile_ayni(self):
        # git hash-object ile hesaplanan değer ("hello\n" için iyi bilinen sha).
        self.assertEqual(ss.blob_sha(b"hello\n"), "ce013625030ba8dba906f756967f9e9ca394464a")
        self.assertTrue(ss.available())
        with mock.patch.dict(os.environ, {"EPTRAN_SOURCE_TOKEN": " "}):
            self.assertFalse(ss.available())

    def test_kitap_dalindaki_kopya_tasinir(self):
        os.makedirs("input/.originals")
        with open("input/.originals/knh-17.epub", "wb") as f:
            f.write(b"PK-17")
        self.assertEqual(ss.offload_local("knh-17"), [os.path.join("input/.originals", "knh-17.epub")])
        self.assertEqual(self.gh.files["input/.originals/knh-17.epub"], b"PK-17")
        self.assertFalse(os.path.exists("input/.originals/knh-17.epub"), "public dala girmesin")
        with open(ss.find("knh-17"), "rb") as f:
            self.assertEqual(f.read(), b"PK-17", "sonraki okuma önbellekten")

    def test_orada_ayni_icerik_varsa_yeniden_yuklenmez(self):
        os.makedirs("input/.originals")
        with open("input/.originals/knh-15.epub", "wb") as f:
            f.write(b"PK-epub")
        with mock.patch.object(ss, "_meta", return_value=ss.blob_sha(b"PK-epub")):
            self.assertEqual(len(ss.offload_local("knh-15")), 1)
        self.assertNotIn("PUT", [r[0] for r in self.gh.requests])
        self.assertFalse(os.path.exists("input/.originals/knh-15.epub"))
        self.assertIsNotNone(ss.find("knh-15"))
        self.assertEqual([r[0] for r in self.gh.requests], [], "önbellekten, ağa çıkmadan")

    def test_tasinamazsa_ya_da_token_yoksa_dokunulmaz(self):
        os.makedirs("input/.originals")
        with open("input/.originals/knh-17.pdf", "wb") as f:
            f.write(b"%PDF")
        with mock.patch.object(ss, "put", side_effect=RuntimeError("HTTP 403")):
            self.assertEqual(ss.offload_local("knh-17"), [])
        self.assertTrue(os.path.exists("input/.originals/knh-17.pdf"))
        with mock.patch.dict(os.environ, {"EPTRAN_SOURCE_TOKEN": ""}):
            self.assertEqual(ss.offload_local("knh-17"), [])
        self.assertTrue(os.path.exists("input/.originals/knh-17.pdf"))
        self.assertEqual(ss.offload_local("olmayan"), [])

    def test_yazarken_token_yoksa_hata(self):
        with mock.patch.dict(os.environ, {"EPTRAN_SOURCE_TOKEN": ""}):
            with self.assertRaises(RuntimeError):
                ss.put("input/x.epub", b"x", "m")


if __name__ == "__main__":
    unittest.main()
