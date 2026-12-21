"""
lib/qa_mode.py (QA_AUTO) ve lib/existing_books.py (aynı cilt tekrar yüklemesi) testleri.

Çalıştır (repo kökünden):  python scripts/tests/test_qa_and_existing.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import existing_books as eb  # noqa: E402
from lib import qa_mode  # noqa: E402


class QaModeTest(unittest.TestCase):
    def test_default_is_off(self):
        self.assertFalse(qa_mode.qa_auto_enabled({}))
        self.assertFalse(qa_mode.qa_auto_enabled({"QA_AUTO": "0"}))
        self.assertFalse(qa_mode.qa_auto_enabled({"QA_AUTO": ""}))
        self.assertFalse(qa_mode.qa_auto_enabled({"QA_AUTO": "hayır"}))

    def test_enabled_values(self):
        for v in ("1", "true", "TRUE", " yes "):
            self.assertTrue(qa_mode.qa_auto_enabled({"QA_AUTO": v}), v)

    def test_convert_due_after_review_when_qa_is_off(self):
        self.assertTrue(qa_mode.convert_due({"review_status": "completed"}))
        # QA yarım kalmış (kota) olsa bile ciltleme beklemez.
        self.assertTrue(qa_mode.convert_due({"review_status": "completed", "qa_status": "partial"}))

    def test_convert_not_due_when_running_done_or_review_pending(self):
        from datetime import datetime, timedelta, timezone
        fresh = datetime.now(timezone.utc).isoformat()
        old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        # Sürmekte olan ciltleme yeniden başlatılmaz...
        self.assertFalse(qa_mode.convert_due({"review_status": "completed", "convert_status": "running",
                                              "updated_at": fresh}))
        # ...ama "running" kalıp bayatlamış (çökmüş) ciltleme yeniden başlatılır.
        self.assertTrue(qa_mode.convert_due({"review_status": "completed", "convert_status": "running",
                                             "updated_at": old}))
        self.assertFalse(qa_mode.convert_due({"review_status": "completed", "convert_status": "completed"}))
        self.assertFalse(qa_mode.convert_due({"review_status": "running"}))
        self.assertFalse(qa_mode.convert_due({}))


class ExistingBooksTest(unittest.TestCase):
    def test_slugs_from_library_tree(self):
        paths = ["README.md", "kusuriya/index.json", "kusuriya/knh-1/001.txt", "kusuriya/knh-1/002.txt",
                 "kusuriya/knh-1/cover.jpg", "kusuriya/knh-12/001.txt", ".golden/knh-1/001-x.json",
                 ".golden/knh-9/001.txt"]
        self.assertEqual(eb.slugs_from_library_tree(paths), {"knh-1", "knh-12"})

    def test_slugs_from_output_listing(self):
        items = [{"name": "knh-12", "type": "dir"}, {"name": "notes.md", "type": "file"},
                 {"name": "pg2147", "type": "dir"}]
        self.assertEqual(eb.slugs_from_output_listing(items), {"knh-12", "pg2147"})

    def test_existing_slugs_merges_both_sources_and_is_fail_soft(self):
        calls = []

        def fake(args):
            calls.append(args[0])
            if "contents/output" in args[0]:
                return [{"name": "old-book", "type": "dir"}]
            return {"tree": [{"path": "kusuriya/knh-1/001.txt"}]}
        orig = eb._gh_json
        try:
            eb._gh_json = fake
            self.assertEqual(eb.existing_slugs("o/r", "o/lib"), {"old-book", "knh-1"})
            eb._gh_json = lambda args: None  # gh/ağ hatası: boş küme, akış kilitlenmez
            self.assertEqual(eb.existing_slugs("o/r", "o/lib"), set())
        finally:
            eb._gh_json = orig


if __name__ == "__main__":
    unittest.main(verbosity=2)
