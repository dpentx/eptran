"""Kaynak epub public main'e girmesin (Ocak 2027'den beri kaynaklar private eptran-source'ta): kitap dalında
yerel kopya kaldıysa convert.py PR'dan önce eptran-source'a taşır; taşınamadıysa pr_check kırmızı olur."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import convert  # noqa: E402
import pr_check  # noqa: E402
from lib import source_store  # noqa: E402
from tests._yardimci import GeciciKlasorTestCase  # noqa: E402


class ConvertTasimaTest(GeciciKlasorTestCase):
    def setUp(self):
        super().setUp()
        self.chdir(self.tmp_path)
        os.makedirs("output/knh-17")
        os.makedirs("input/.originals")
        with open("input/.originals/knh-17.epub", "wb") as f:
            f.write(b"PK-17")
        self.mesajlar = []
        for hedef, deger in (
            ("read_status", lambda: {"book": "knh-17"}),
            ("write_status", lambda status, msg: self.mesajlar.append(msg)),
            ("load_txt_chapters", lambda d: []),
            ("build_epub", lambda *a, **k: None),
            ("get_book_metadata", lambda *a: ("T", "A")),
            ("push_book", lambda *a: None),
        ):
            mock.patch.object(convert, hedef, deger).start()
        mock.patch("lib.epub_meta.series_info", return_value=None).start()
        mock.patch.dict(os.environ, {"CONVERT_DEFER_PR": "1"}).start()
        self.addCleanup(mock.patch.stopall)

    def test_kitap_dalindaki_kaynak_pr_dan_once_tasinir(self):
        def tasi(slug):
            os.remove(f"input/.originals/{slug}.epub")
            return [f"input/.originals/{slug}.epub"]

        with mock.patch.object(source_store, "offload_local", side_effect=tasi) as offload:
            convert.main()
        offload.assert_called_once_with("knh-17")
        self.assertFalse(os.path.exists("input/.originals/knh-17.epub"))
        self.assertEqual(self.mesajlar[-1], "convert: kaynak eptran-source'a taşındı", "silme commit'lenir")

    def test_tasinacak_bir_sey_yoksa_ek_commit_yok(self):
        with mock.patch.object(source_store, "offload_local", return_value=[]):
            convert.main()
        self.assertEqual(self.mesajlar, ["convert: running", "convert: completed"])


class PrCheckKaynakTest(GeciciKlasorTestCase):
    def setUp(self):
        super().setUp()
        self.chdir(self.tmp_path)
        os.makedirs("output/knh-17")

    def test_kitap_dalinda_kaynak_varsa_kirmizi(self):
        os.makedirs("input/.originals")
        with open("input/.originals/knh-17.pdf", "wb") as f:
            f.write(b"%PDF")
        problems = pr_check.check_book("knh-17")
        self.assertTrue(any("Kaynak dosya kitap dalında: input/.originals/knh-17.pdf" in p for p in problems),
                        problems)

    def test_kaynak_yoksa_bu_sorun_yok(self):
        problems = pr_check.check_book("knh-17")
        self.assertFalse(any("Kaynak dosya kitap dalında" in p for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
