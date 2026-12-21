import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib.library_catalog import build_catalog, natural_key, write_catalog  # noqa: E402


def _series(root, name, vols, covers=()):
    os.makedirs(os.path.join(root, name))
    with open(os.path.join(root, name, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"seri": name, "ad": name.title(), "ciltler": vols}, f)
    for slug in covers:
        os.makedirs(os.path.join(root, name, slug), exist_ok=True)
        open(os.path.join(root, name, slug, "cover.jpg"), "wb").close()


def test_natural_order_and_covers(tmp_path):
    root = str(tmp_path)
    _series(root, "kusuriya", [{"slug": "knh-11"}, {"slug": "knh-2"}, {"slug": "knh-1"}],
            covers=["knh-2"])
    os.makedirs(os.path.join(root, ".golden", "knh-1"))
    os.makedirs(os.path.join(root, "koreader"))  # index.json olmayan klasör atlanır
    cat = build_catalog(root, "o/r")
    assert [s["klasor"] for s in cat["seriler"]] == ["kusuriya"]
    vols = cat["seriler"][0]["ciltler"]
    assert [v["slug"] for v in vols] == ["knh-1", "knh-2", "knh-11"]
    assert vols[1]["kapak"] == "kusuriya/knh-2/cover.jpg"
    assert vols[0]["kapak"] is None


def test_broken_index_is_skipped_and_write_is_idempotent(tmp_path):
    root = str(tmp_path)
    _series(root, "a", [{"slug": "a-1"}])
    os.makedirs(os.path.join(root, "b"))
    with open(os.path.join(root, "b", "index.json"), "w") as f:
        f.write("{bozuk")
    p = write_catalog(root, "o/r")
    first = open(p, encoding="utf-8").read()
    write_catalog(root, "o/r")
    assert open(p, encoding="utf-8").read() == first
    assert [s["klasor"] for s in json.loads(first)["seriler"]] == ["a"]


def test_natural_key():
    assert sorted(["x-10", "x-9", "x-1"], key=natural_key) == ["x-1", "x-9", "x-10"]
