"""translate.py'nin kaynak dosya yolu (Ocak 2027): kuyruk dalında gerçek epub yerine private eptran-source'taki
dosyayı gösteren işaret dosyası (input/<ad>.kaynak.json) olabilir. İşaretli yüklemede epub public repoya hiç
girmez: yedek eptran-source'a yazılır, yazılamazsa kuyruk dalına dokunulmadan durulur."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import translate  # noqa: E402
from lib import source_store  # noqa: E402
from tests._yardimci import GeciciKlasorTestCase  # noqa: E402


class KaynakSecimiTest(GeciciKlasorTestCase):
    def setUp(self):
        super().setUp()
        self.chdir(self.tmp_path)
        os.makedirs("input")
        self.indirilen = os.path.join(self.tmp_path, "runner", "queue", "knh-17.epub")
        os.makedirs(os.path.dirname(self.indirilen))
        with open(self.indirilen, "wb") as f:
            f.write(b"PK-epub")
        self.locate = mock.patch.object(source_store, "locate", return_value=self.indirilen).start()
        self.addCleanup(mock.patch.stopall)

    def isaret(self, ad="knh-17.epub", **alanlar):
        data = {"repo": source_store.DEFAULT_REPO, "path": f"queue/{ad}",
                "boyut": 7, "sha": source_store.blob_sha(b"PK-epub")}
        data.update(alanlar)
        with open(f"input/{ad}{source_store.POINTER_SUFFIX}", "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_kitap_yoksa_none(self):
        with open("input/.gitkeep", "w"):
            pass
        self.assertIsNone(translate._pick_input())

    def test_gercek_dosya_eski_yol(self):
        with open("input/knh-3.epub", "wb") as f:
            f.write(b"x")
        picked = translate._pick_input()
        self.assertEqual(picked["name"], "knh-3.epub")
        self.assertEqual(picked["path"], "input/knh-3.epub")
        self.assertEqual(picked["queue_path"], "input/knh-3.epub")
        self.assertIsNone(picked["pointer"])
        self.locate.assert_not_called()

    def test_isaret_dosyasi_eptran_sourcetan_indirilir(self):
        self.isaret()
        picked = translate._pick_input()
        self.assertEqual(picked["name"], "knh-17.epub", "slug ve uzantı yüklenen addan")
        self.assertEqual(picked["path"], self.indirilen, "repo klasörüne değil önbelleğe")
        self.assertEqual(picked["queue_path"], "input/knh-17.epub.kaynak.json")
        self.assertEqual(picked["sha"], source_store.blob_sha(b"PK-epub"))
        self.locate.assert_called_once_with("queue/knh-17.epub")

    def test_gercek_dosya_isarete_tercih_edilir_epub_olmayan_isaret_yok_sayilir(self):
        self.isaret()
        with open("input/knh-3.pdf", "wb") as f:
            f.write(b"%PDF")
        self.assertEqual(translate._pick_input()["name"], "knh-3.pdf")
        os.remove("input/knh-3.pdf")
        os.remove("input/knh-17.epub.kaynak.json")
        with open("input/notlar.txt.kaynak.json", "w") as f:
            f.write("{}")
        self.assertIsNone(translate._pick_input())

    def test_gecersiz_isaret_dala_dokunmadan_durur(self):
        for alanlar in ({"path": "../input/.originals/knh-5.epub"}, {"path": "/etc/passwd"}, {"path": ""},
                        {"repo": "baska/repo"}):
            with self.subTest(alanlar=alanlar):
                self.isaret(**alanlar)
                with self.assertRaises(SystemExit):
                    translate._pick_input()
                self.assertTrue(os.path.exists("input/knh-17.epub.kaynak.json"))

    def test_indirilemezse_durur(self):
        self.isaret()
        self.locate.return_value = None
        with self.assertRaises(SystemExit):
            translate._pick_input()

    def test_surum_farkliysa_uyarip_indirileni_kullanir(self):
        self.isaret(sha="baska-sha")
        picked = translate._pick_input()
        self.assertEqual(picked["sha"], source_store.blob_sha(b"PK-epub"), "silme indirilen sürümle yapılır")


class YedeklemeTest(unittest.TestCase):
    def setUp(self):
        self.put = mock.patch.object(source_store, "put").start()
        self.available = mock.patch.object(source_store, "available", return_value=True).start()
        self.addCleanup(mock.patch.stopall)

    def test_yedek_eptran_sourcea_yazilir(self):
        self.assertTrue(translate._store_original("knh-17", ".epub", b"data", required=True))
        self.put.assert_called_once()
        self.assertEqual(self.put.call_args[0][:2], ("input/.originals/knh-17.epub", b"data"))

    def test_isaretli_yuklemede_yazilamazsa_durur(self):
        self.put.side_effect = RuntimeError("HTTP 403")
        with self.assertRaises(SystemExit):
            translate._store_original("knh-17", ".epub", b"data", required=True)

    def test_eski_yolda_yazilamazsa_dala_yedeklenir(self):
        self.put.side_effect = RuntimeError("HTTP 403")
        self.assertFalse(translate._store_original("knh-17", ".pdf", b"data", required=False))

    def test_eski_yolda_token_yoksa_hic_denenmez(self):
        self.available.return_value = False
        self.assertFalse(translate._store_original("knh-17", ".epub", b"data", required=False))
        self.put.assert_not_called()


class KuyrukKopyasiTest(unittest.TestCase):
    def test_islenen_surum_silinir_hata_yutulur(self):
        picked = {"name": "knh-17.epub", "pointer": {"path": "queue/knh-17.epub"}, "sha": "abc"}
        with mock.patch.object(source_store, "delete", return_value=True) as delete:
            translate._drop_queue_source(picked)
        self.assertEqual(delete.call_args.kwargs["sha"], "abc")
        self.assertEqual(delete.call_args[0][0], "queue/knh-17.epub")
        with mock.patch.object(source_store, "delete", side_effect=RuntimeError("ağ")):
            translate._drop_queue_source(picked)  # yalnızca uyarı


class AkisTest(GeciciKlasorTestCase):
    """main()'in sırası: yedek eptran-source'a kuyruk dalına dokunmadan ÖNCE, kuyruk kopyası kitap dalı
    push'landıktan SONRA silinir; işaretli yüklemede kitap dalına epub yazılmaz."""

    def setUp(self):
        super().setUp()
        self.chdir(self.tmp_path)
        os.makedirs("input")
        self.calls = []
        kayit = lambda ad: (lambda *a, **k: self.calls.append((ad, a, k)))  # noqa: E731
        chapters = [{"title": "Bölüm 1", "text": "Bir iki üç."}, {"title": "Bölüm 2", "text": "Dört beş."}]
        for hedef, deger in (
            ("_scan_and_nudge_active_books", lambda: None),
            ("extract_epub", lambda path: (chapters, {}, {"title": "T", "author": "A"})),
            ("list_active_book_branches", mock.Mock(side_effect=RuntimeError("ön tanıma atlansın"))),
            ("git_push", kayit("git_push")),
            ("create_book_branch", kayit("create_book_branch")),
            ("write_status", kayit("write_status")),
            ("trigger_workflow", kayit("trigger_workflow")),
            ("_drop_queue_source", kayit("_drop_queue_source")),
        ):
            mock.patch.object(translate, hedef, deger).start()
        mock.patch.object(translate.subprocess, "run", kayit("subprocess.run")).start()
        mock.patch.object(translate.series_lib, "detect_from_metadata", return_value=None).start()
        mock.patch("lib.previous_volume.load", return_value=None).start()
        mock.patch.dict(os.environ, {"GITHUB_OUTPUT": ""}).start()
        self.put = mock.patch.object(source_store, "put", kayit("put")).start()
        mock.patch.object(source_store, "available", return_value=True).start()
        self.addCleanup(mock.patch.stopall)

    def adlar(self):
        return [c[0] if c[0] != "subprocess.run" else " ".join(c[1][0][:2]) for c in self.calls]

    def test_isaretli_yukleme(self):
        indirilen = os.path.join(self.tmp_path, "runner", "knh-17.epub")
        os.makedirs(os.path.dirname(indirilen))
        with open(indirilen, "wb") as f:
            f.write(b"PK-epub")
        mock.patch.object(source_store, "locate", return_value=indirilen).start()
        with open("input/knh-17.epub.kaynak.json", "w", encoding="utf-8") as f:
            json.dump({"repo": source_store.DEFAULT_REPO, "path": "queue/knh-17.epub"}, f)
        translate.main()
        adlar = self.adlar()
        self.assertLess(adlar.index("put"), adlar.index("git rm"), "yedek kuyruk dalına dokunmadan önce")
        self.assertEqual(self.calls[adlar.index("put")][1][:2], ("input/.originals/knh-17.epub", b"PK-epub"))
        git_rm = self.calls[adlar.index("git rm")][1][0]
        self.assertEqual(git_rm[2], "input/knh-17.epub.kaynak.json")
        self.assertFalse(os.path.exists("input/knh-17.epub.kaynak.json"))
        self.assertLess(adlar.index("write_status"), adlar.index("_drop_queue_source"))
        self.assertFalse(os.path.exists("input/.originals"), "epub public dala yazılmaz")
        self.assertEqual(self.calls[adlar.index("write_status")][1][0]["epub_file"], "knh-17.epub")
        self.assertTrue(os.path.isfile(indirilen), "önbellekteki kopya repo dışında, dokunulmaz")

    def test_isaretli_yuklemede_yedek_yazilamazsa_dala_dokunulmaz(self):
        mock.patch.object(source_store, "locate", return_value=self._indir()).start()
        with open("input/knh-17.epub.kaynak.json", "w", encoding="utf-8") as f:
            json.dump({"path": "queue/knh-17.epub"}, f)
        mock.patch.object(source_store, "put", side_effect=RuntimeError("HTTP 403")).start()
        with self.assertRaises(SystemExit):
            translate.main()
        self.assertTrue(os.path.exists("input/knh-17.epub.kaynak.json"))
        self.assertNotIn("git rm", self.adlar())
        self.assertNotIn("create_book_branch", self.adlar())

    def test_gercek_dosya_eptran_source_yoksa_eskisi_gibi_dala_yedeklenir(self):
        mock.patch.object(source_store, "available", return_value=False).start()
        with open("input/knh-3.epub", "wb") as f:
            f.write(b"PK-eski")
        translate.main()
        self.assertNotIn("put", self.adlar())
        with open("input/.originals/knh-3.epub", "rb") as f:
            self.assertEqual(f.read(), b"PK-eski")
        self.assertNotIn("_drop_queue_source", self.adlar())

    def _indir(self):
        path = os.path.join(self.tmp_path, "runner", "knh-17.epub")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"PK-epub")
        return path


if __name__ == "__main__":
    unittest.main()
