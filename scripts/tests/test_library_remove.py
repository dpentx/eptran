import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from library_remove import remove_from_tree  # noqa: E402


def _make(root, series, slugs):
    os.makedirs(os.path.join(root, series))
    with open(os.path.join(root, series, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"seri": series, "ciltler": [{"slug": s} for s in slugs]}, f)
    for s in slugs:
        os.makedirs(os.path.join(root, series, s))
        open(os.path.join(root, series, s, "001.txt"), "w").close()


def test_removes_folder_and_index_entry(tmp_path):
    root = str(tmp_path)
    _make(root, "kusuriya", ["knh-1", "knh-13"])
    os.makedirs(os.path.join(root, ".golden", "knh-13"))
    done = remove_from_tree(root, "knh-13")
    assert not os.path.exists(os.path.join(root, "kusuriya", "knh-13"))
    assert os.path.isdir(os.path.join(root, ".golden", "knh-13"))  # nokta önekliye dokunmaz
    idx = json.load(open(os.path.join(root, "kusuriya", "index.json"), encoding="utf-8"))
    assert [c["slug"] for c in idx["ciltler"]] == ["knh-1"]
    assert len(done) == 2


def test_last_volume_removes_index_and_missing_is_noop(tmp_path):
    root = str(tmp_path)
    _make(root, "tek", ["a-1"])
    remove_from_tree(root, "a-1")
    assert not os.path.exists(os.path.join(root, "tek", "index.json"))
    assert remove_from_tree(root, "yok-1") == []
