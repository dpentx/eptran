"""CI testleri `python -m unittest discover -s tests` ile koşturur (.github/workflows/tests.yml).

unittest, modül düzeyindeki yalın `def test_...` fonksiyonlarını ve TestCase'ten türemeyen
`class Test...` sınıflarını TOPLAMAZ. Aralık 2026'ya kadar altı dosyadaki 31 test bu yüzden CI'da hiç
koşmadı; yerelde pytest ile geçtikleri için kimse fark etmedi. Bu test, böyle bir test yeniden
eklenirse CI'ı kırmızıya çevirir.
"""
import ast
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
# tests.yml'nin unittest discover ile koşturduğu klasörler
TEST_DIRS = [HERE, os.path.join(REPO, "manga", "tests")]


def unreachable_tests(directory=HERE):
    """unittest'in toplayamayacağı testler: ["dosya:satır ad", ...]."""
    found = []
    for name in sorted(os.listdir(directory)):
        if not (name.startswith("test") and name.endswith(".py")):
            continue
        with open(os.path.join(directory, name), encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=name)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                found.append(f"{name}:{node.lineno} {node.name}")
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test") and not node.bases:
                found.append(f"{name}:{node.lineno} {node.name} (TestCase'ten türemiyor)")
    return found


class UnittestCollectionTest(unittest.TestCase):
    def test_every_test_is_collected_by_unittest(self):
        bad = [f"{os.path.relpath(d, REPO)}/{x}" for d in TEST_DIRS if os.path.isdir(d)
               for x in unreachable_tests(d)]
        self.assertEqual(bad, [], "unittest bunları toplamaz, CI'da hiç koşmazlar; "
                                  "bir unittest.TestCase sınıfına taşı:\n" + "\n".join(bad))

    def test_detector_finds_bare_functions(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "test_ornek.py"), "w", encoding="utf-8") as f:
                f.write("import unittest\n\n"
                        "def test_yalin():\n    pass\n\n"
                        "class TestPytestBicimi:\n    def test_x(self):\n        pass\n\n"
                        "class Dogru(unittest.TestCase):\n    def test_y(self):\n        pass\n")
            with open(os.path.join(d, "yardimci.py"), "w", encoding="utf-8") as f:
                f.write("def test_degil():\n    pass\n")
            self.assertEqual(unreachable_tests(d), [
                "test_ornek.py:3 test_yalin",
                "test_ornek.py:6 TestPytestBicimi (TestCase'ten türemiyor)",
            ])


if __name__ == "__main__":
    unittest.main()
