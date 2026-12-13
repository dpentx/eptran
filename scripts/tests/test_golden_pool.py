"""
eval/golden_pool.py testleri: havuz okuma, tuzak ekleme, biçim koruma, çift kayıt reddi.

Çalıştır (repo kökünden):  python scripts/tests/test_golden_pool.py
"""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
spec = importlib.util.spec_from_file_location("golden_pool", os.path.join(ROOT, "eval", "golden_pool.py"))
gp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gp)


def make_lib(tmp, records):
    for rec in records:
        d = os.path.join(tmp, ".golden", rec["slug"])
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{rec['chapter']}-{rec['created']}.json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)


REC = {"slug": "knh-1", "series": "kusuriya", "chapter": "001", "chapter_title": "Bölüm 1", "created": "1",
       "pairs": [{"id": "p1", "before": "yanlış", "after": "doğru", "context_before": "a", "context_after": "b",
                  "note": ""}]}


class PoolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eptran-pool-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_load_pool_flattens_pairs_with_record_fields(self):
        make_lib(self.tmp, [REC])
        pool = gp.load_pool(self.tmp)
        self.assertEqual(len(pool), 1)
        self.assertEqual((pool[0]["id"], pool[0]["slug"], pool[0]["chapter"]), ("p1", "knh-1", "001"))

    def test_broken_record_is_skipped(self):
        make_lib(self.tmp, [REC])
        with open(os.path.join(self.tmp, ".golden", "knh-1", "002-x.json"), "w") as f:
            f.write("{bozuk")
        self.assertEqual(len(gp.load_pool(self.tmp)), 1)

    def test_empty_pool(self):
        self.assertEqual(gp.load_pool(self.tmp), [])

    def test_find_pair_unknown_and_ambiguous(self):
        other = dict(REC, chapter="002", created="2")
        make_lib(self.tmp, [REC, other])
        pool = gp.load_pool(self.tmp)
        with self.assertRaises(SystemExit):
            gp.find_pair(pool, "yok")
        with self.assertRaises(SystemExit):
            gp.find_pair(pool, "p1")  # iki kayıtta aynı id


class PitfallsFileTest(unittest.TestCase):
    def test_real_file_round_trips_byte_for_byte(self):
        """write_pitfalls mevcut biçimi bozmamalı (diff'te sadece yeni satır görünsün)."""
        src = os.path.join(ROOT, "common_pitfalls.json")
        tmp = tempfile.mkdtemp(prefix="eptran-pit-")
        self.addCleanup(shutil.rmtree, tmp, True)
        dst = os.path.join(tmp, "p.json")
        gp.write_pitfalls(gp.read_pitfalls(src), dst)
        with open(src, encoding="utf-8") as a, open(dst, encoding="utf-8") as b:
            self.assertEqual(a.read(), b.read())

    def test_add_appends_one_line_and_rejects_duplicate_pattern(self):
        tmp = tempfile.mkdtemp(prefix="eptran-pit-")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "p.json")
        data = {"_meta": "m", "entries": [{"pattern": "Eunuch", "avoid": "x", "correct": "hadım"}]}
        entry = gp.add_pitfall(data, "thousand-yard stare", "bin yardalığı", "boş bakış")
        gp.write_pitfalls(data, path)
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertIn('    ' + json.dumps(entry, ensure_ascii=False), lines)
        self.assertEqual(len(gp.read_pitfalls(path)["entries"]), 2)
        with self.assertRaises(SystemExit):
            gp.add_pitfall(data, "EUNUCH", "a", "b")          # büyük/küçük harf duyarsız
        with self.assertRaises(SystemExit):
            gp.add_pitfall(data, "  ", "a", "b")                # boş örüntü
        with self.assertRaises(SystemExit):
            gp.add_pitfall(data, "new", "a", "")                # boş doğru karşılık

    def test_cli_pitfall_dry_run_does_not_write(self):
        lib = tempfile.mkdtemp(prefix="eptran-pool-")
        self.addCleanup(shutil.rmtree, lib, True)
        make_lib(lib, [REC])
        before = open(gp.PITFALLS_FILE, encoding="utf-8").read()
        rc = gp.main(["pitfall", "p1", "--pattern", "unlikely test pattern xyz", "--dir", lib, "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertEqual(open(gp.PITFALLS_FILE, encoding="utf-8").read(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
