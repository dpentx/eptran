"""Aralık 2026 mimari düzeltmelerinin testleri: promote tekrar çalışması, pr_check library kontrolü,
PR gövdesindeki library notu, doğal index sırası."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}


def sh(*cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


class PromoteRerunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.bare = os.path.join(self.tmp, "lib.git")
        sh("git", "init", "--bare", "--initial-branch=main", self.bare)
        seed = os.path.join(self.tmp, "seed")
        sh("git", "clone", self.bare, seed)
        os.makedirs(os.path.join(seed, "seri", "s-1"))
        open(os.path.join(seed, "seri", "s-1", "001.txt"), "w").write("Bölüm 1\n\nmetin\n")
        json.dump({"seri": "seri", "ciltler": [{"slug": "s-1"}]},
                  open(os.path.join(seed, "seri", "index.json"), "w"))
        sh("git", "add", "-A", cwd=seed)
        sh("git", "commit", "-m", "init", cwd=seed)
        sh("git", "push", "origin", "HEAD:main", cwd=seed)
        self.old = dict(os.environ)
        os.environ["LIBRARY_CLONE_URL"] = self.bare

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)

    def test_rerun_without_staging_is_noop_when_already_promoted(self):
        import library_promote as lp
        self.assertEqual(lp._attempt("o/r", "s-1", self.tmp, 1), "seri")

    def test_missing_staging_and_not_promoted_fails(self):
        import library_promote as lp
        with self.assertRaises(RuntimeError):
            lp._attempt("o/r", "s-2", self.tmp, 2)


class CheckLibraryTest(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.work, "seri", "s-1"))
        for n in (1, 2):
            open(os.path.join(self.work, "seri", "s-1", f"00{n}.txt"), "w").close()
        self.old = os.environ.get("LIBRARY_SYNC")
        os.environ["LIBRARY_SYNC"] = "1"

    def tearDown(self):
        if self.old is None:
            os.environ.pop("LIBRARY_SYNC", None)
        else:
            os.environ["LIBRARY_SYNC"] = self.old

    def _index(self, vols):
        json.dump({"ciltler": vols}, open(os.path.join(self.work, "seri", "index.json"), "w"))

    def test_ok_missing_and_count_mismatch(self):
        from pr_check import check_library
        self._index([{"slug": "s-1", "bolum_sayisi": 2}])
        self.assertEqual(check_library("s-1", self.work), [])
        self._index([])
        self.assertIn("index.json girdisi yok", check_library("s-1", self.work)[0])
        self._index([{"slug": "s-1", "bolum_sayisi": 3}])
        self.assertIn("3 bölüm", check_library("s-1", self.work)[0])

    def test_disabled_sync_is_skipped(self):
        from pr_check import check_library
        os.environ["LIBRARY_SYNC"] = "0"
        self.assertEqual(check_library("s-1", "/yok"), [])


class LibraryNoteTest(unittest.TestCase):
    def test_note_reflects_publish_result(self):
        import convert
        path = os.path.join(tempfile.mkdtemp(), "r.json")
        os.environ["LIBRARY_PUBLISH_RESULT"] = path
        try:
            self.assertIn("başarısız", convert._library_note())  # dosya yok = başarısız
            json.dump({"ok": True, "branch_url": "B", "release_url": "R"}, open(path, "w"))
            self.assertIn("B", convert._library_note())
        finally:
            os.environ.pop("LIBRARY_PUBLISH_RESULT")
        self.assertEqual(convert._library_note(), "")


class NaturalOrderTest(unittest.TestCase):
    def test_natural_key(self):
        from lib.library_publish import natural_key
        self.assertEqual(sorted(["knh-15", "knh-2", "knh-1", "knh-11"], key=natural_key),
                         ["knh-1", "knh-2", "knh-11", "knh-15"])


if __name__ == "__main__":
    unittest.main()
