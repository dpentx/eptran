"""
scripts/retranslate.py ve yeniden çeviri PR'larının birleşme sonrası işlenmesi için testler
(ağ yok: sahte Groq çevirmeni, yerel bare library, sahte gh).

Çalıştır (repo kökünden):  python -m pytest scripts/tests/test_retranslate.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

import retranslate as rt  # noqa: E402
from lib import suggestions as sg  # noqa: E402

GIT_ENV = {
    "GIT_AUTHOR_NAME": "eptran-bot", "GIT_AUTHOR_EMAIL": "bot@example.invalid",
    "GIT_COMMITTER_NAME": "eptran-bot", "GIT_COMMITTER_EMAIL": "bot@example.invalid",
}


def sh(*cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


class SpecTest(unittest.TestCase):
    def test_ranges_and_dedup(self):
        self.assertEqual(rt.parse_spec("3, 5,12-14,5", 20), [3, 5, 12, 13, 14])

    def test_reversed_range(self):
        self.assertEqual(rt.parse_spec("4-2", 9), [2, 3, 4])

    def test_out_of_range_rejected(self):
        with self.assertRaises(ValueError):
            rt.parse_spec("0,3", 9)
        with self.assertRaises(ValueError):
            rt.parse_spec("10", 9)

    def test_garbage_rejected(self):
        with self.assertRaises(ValueError):
            rt.parse_spec("3;rm -rf", 9)


class MostSuggestedTest(unittest.TestCase):
    def test_counts_non_rejected_suggestions_per_chapter(self):
        class Web:
            def list(self, status):
                rows = {
                    "pending": [{"sourceKey": "knh-1", "chapterIndex": 4}] * 3
                               + [{"sourceKey": "knh-1", "chapterIndex": 0}],
                    "pr_open": [{"sourceKey": "knh-1", "chapterIndex": 9}] * 2,
                    "merged": [{"sourceKey": "knh-2", "chapterIndex": 9}] * 9,
                }
                return rows.get(status, [])
        self.assertEqual(rt.most_suggested("knh-1", 2, Web()), [5, 10])


class FakeTranslatorTest(unittest.TestCase):
    """Translator.chapter: başarısız parçayı ikiye bölüp yeniden dener, başlığı şablona oturtur."""

    def test_split_on_failure_and_title_template(self):
        calls = []

        def fake_translate(chapter, clients, key_index, memory_ctx, protected, idx, total, prev_tail=""):
            calls.append(chapter["text"])
            if len(chapter["text"].split("\n\n")) > 2:
                return None  # uzun parça: model "kesik" yanıt veriyor
            return "\n\n".join(f"TR:{p}" for p in chapter["text"].split("\n\n"))

        tr = rt.Translator([{"id": 1}], [0], deadline=10 ** 12)
        tr._translate = fake_translate
        tr._refine = lambda src, out, *a, **k: out
        orig = (rt.mem.learn_new_names, rt.ner.build_protected_str)
        rt.mem.learn_new_names = lambda memory, *a, **k: (memory, set())
        rt.ner.build_protected_str = lambda *a, **k: ""
        try:
            src = "\n\n".join(f"p{i}" for i in range(4))
            out = tr.chapter("Chapter 3: The Fog", src, {"characters": {}, "terms": {}})
        finally:
            rt.mem.learn_new_names, rt.ner.build_protected_str = orig
        self.assertTrue(out.startswith("# Chapter 3: The Fog\n\n"))
        self.assertIn("TR:p0", out)
        self.assertIn("TR:p3", out)
        self.assertEqual(calls[0].count("\n\n"), 3)  # önce bütün parça denendi
        self.assertGreater(len(calls), 1)            # sonra yarıları


class ReconcileRetranslationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eptran-retr-test-")
        self.old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        bare = os.path.join(self.tmp, "library.git")
        sh("git", "init", "--bare", "--initial-branch=main", bare)
        seed = os.path.join(self.tmp, "seed")
        sh("git", "clone", bare, seed)
        d = os.path.join(seed, "demo-seri", "demo")
        os.makedirs(d)
        for i in (1, 2):
            with open(os.path.join(d, f"{i:03d}.txt"), "w", encoding="utf-8") as f:
                f.write(f"Bölüm {i}: Yeni\n\nYeniden çevrilmiş metin {i}.\n")
        sh("git", "add", "-A", cwd=seed)
        sh("git", "commit", "-m", "init", cwd=seed)
        sh("git", "push", "origin", "HEAD:main", cwd=seed)
        os.environ["LIBRARY_CLONE_URL"] = bare

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _gh(self, prs):
        class Gh:
            def __init__(inner):
                inner.deleted, inner.done, inner.refreshed = [], [], []

            def settled_prs(inner, prefix):
                return [p for p in prs if p["headRefName"].startswith(prefix)]

            def delete_branch(inner, name):
                inner.deleted.append(name)

            def mark_done(inner, number):
                inner.done.append(number)

            def release_download_epub(inner, tag, dest_dir):
                inner.refreshed.append(tag)
                return None  # Release yok: epub adımı uyarı verir, işlem yine tamamlanır
        return Gh()

    def test_merged_pr_reingests_site_refreshes_epub_and_is_marked_done(self):
        prs = [
            {"number": 5, "url": "u5", "state": "MERGED", "headRefName": "yeniden/demo-1",
             "mergeCommit": {"oid": "abc"},
             "files": [{"path": "demo-seri/demo/002.txt"}, {"path": "README.md"}]},
            {"number": 6, "url": "u6", "state": "CLOSED", "headRefName": "yeniden/demo-2",
             "mergeCommit": None, "files": [{"path": "demo-seri/demo/001.txt"}]},
        ]
        gh = self._gh(prs)

        class Web:
            ingests = []

            def ingest_library(self, series, slug, source_key, ref="main"):
                self.ingests.append((series, slug, ref))
        web = Web()
        stats = sg.reconcile_retranslations("x/y", web, gh, self.tmp)
        self.assertEqual(stats, {"merged": 1, "closed": 1, "errors": 0})
        self.assertEqual(web.ingests, [("demo-seri", "demo", "abc")])
        self.assertEqual(gh.refreshed, ["demo"])
        self.assertEqual(sorted(gh.deleted), ["yeniden/demo-1", "yeniden/demo-2"])
        self.assertEqual(sorted(gh.done), [5, 6])

    def test_failed_reingest_leaves_pr_unmarked_for_retry(self):
        prs = [{"number": 7, "url": "u7", "state": "MERGED", "headRefName": "yeniden/demo-3",
                "mergeCommit": {"oid": "x"}, "files": [{"path": "demo-seri/demo/001.txt"}]}]
        gh = self._gh(prs)

        class Web:
            def ingest_library(self, *a, **k):
                raise RuntimeError("site kapalı")
        stats = sg.reconcile_retranslations("x/y", Web(), gh, self.tmp)
        self.assertEqual(stats["errors"], 1)
        self.assertEqual(gh.done, [])
        self.assertEqual(gh.deleted, [])

    def test_gh_without_support_is_noop(self):
        self.assertEqual(sg.reconcile_retranslations("x/y", object(), object(), self.tmp),
                         {"merged": 0, "closed": 0, "errors": 0})


class PrBodyTest(unittest.TestCase):
    def test_body_lists_chapters_and_skipped(self):
        body = rt.pr_body("knh-1", [3, 5], [7], "okuyucu şikâyeti", {3: (100, 120), 5: (90, 95)})
        self.assertIn("003: 100 → 120", body)
        self.assertIn("007", body)
        self.assertIn("okuyucu şikâyeti", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
