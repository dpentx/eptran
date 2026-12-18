"""
eptran — lib/existing_books.py

Bu slug'lı bir kitap ZATEN çevrilip yayımlanmış mı? (eptran main'in output/<slug>/ klasörü
ya da eptran-library main'indeki <seri>/<slug>/ klasörü.) Aynı cildin yanlışlıkla tekrar
yüklenmesi eski çeviriyi sessizce ezmesin diye kullanılır: yükleme arayüzü onay ister
(api/upload.js), Gemini ön tanıma da çakışan bir kısa adı seçmez (lib/intake.py).

Fail-soft: gh/ağ hatasında boş küme döner (kontrol yapılamıyorsa akışı kilitlemeyiz).
"""
import json
import os
import re
import subprocess

DEFAULT_LIBRARY_REPO = "dpentx/eptran-library"
_CHAPTER_RE = re.compile(r"^([^/.][^/]*)/([^/]+)/\d{3}\.txt$")  # nokta öneklilerı (.golden) atla


def slugs_from_library_tree(paths: list) -> set:
    """Library ağacındaki '<seri>/<slug>/NNN.txt' yollarından slug kümesi."""
    out = set()
    for p in paths:
        m = _CHAPTER_RE.match(p)
        if m:
            out.add(m.group(2))
    return out


def slugs_from_output_listing(items: list) -> set:
    """GitHub contents API listesinden (output/ altı) klasör adları."""
    return {i["name"] for i in items if isinstance(i, dict) and i.get("type") == "dir"}


def _gh_json(args: list):
    r = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return None


def existing_slugs(repo: str = None, library_repo: str = None) -> set:
    repo = repo or os.environ.get("GITHUB_REPOSITORY") or "dpentx/eptran"
    library_repo = library_repo or os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO
    found = set()
    listing = _gh_json([f"repos/{repo}/contents/output?ref=main"])
    if isinstance(listing, list):
        found |= slugs_from_output_listing(listing)
    tree = _gh_json([f"repos/{library_repo}/git/trees/main?recursive=1"])
    if isinstance(tree, dict):
        found |= slugs_from_library_tree([t.get("path", "") for t in tree.get("tree", [])])
    return found
