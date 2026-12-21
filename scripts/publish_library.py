"""
eptran — publish_library.py

convert.yml'de convert.py'den sonra, tamamlanma PR'ı AÇILMADAN önce çalışır: bitmiş
kitabı eptran-library'ye yayımlar (bkz. lib/library_publish.py) ve sonucu
LIBRARY_PUBLISH_RESULT dosyasına yazar; PR gövdesi linkleri ya da uyarıyı oradan alır.

convert.py'ye dokunmaz; onun fonksiyonlarını import eder. Fail-soft:
herhangi bir hatada sadece uyarı basar (workflow adımı ayrıca
continue-on-error ile çalışır), kitabın PR akışını bozmaz.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from convert import find_original_epub, get_book_metadata, load_txt_chapters  # noqa: E402
from lib.git_utils import current_branch, read_status  # noqa: E402
from lib.library_publish import publish_to_library  # noqa: E402


def _comment_on_pr(branch: str, body: str) -> None:
    try:
        num = subprocess.run(
            ["gh", "pr", "list", "--head", branch, "--state", "open",
             "--json", "number", "--jq", ".[0].number"],
            capture_output=True, text=True).stdout.strip()
        if not num:
            print("  Uyarı: açık PR bulunamadı, yorum eklenmedi.")
            return
        subprocess.run(["gh", "pr", "comment", num, "--body", body],
                       capture_output=True, text=True)
    except Exception as e:  # fail-soft
        print(f"  Uyarı: PR yorumu eklenemedi: {e}")


def _write_result(info) -> None:
    """Sonucu convert.yml'in PR açma adımına bırakır (LIBRARY_PUBLISH_RESULT)."""
    path = os.environ.get("LIBRARY_PUBLISH_RESULT")
    if not path:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"ok": bool(info), **(info or {})}, f, ensure_ascii=False)


def main() -> None:
    status = read_status()
    book = status.get("book")
    if not book or status.get("convert_status") != "completed":
        print("publish_library: dönüşüm tamamlanmamış, atlandı.")
        return

    epub = status.get("epub_output") or f"output/{book}/{book}_tr.epub"
    chapters = load_txt_chapters(f"output/{book}")
    title, author = get_book_metadata(book, find_original_epub(book))

    # library_series: library_sync'in ilk senkronda sabitlediği klasör (varsa ona uy).
    series = status.get("library_series") or status.get("series")
    info = publish_to_library(book, chapters, epub, title, author, series)
    _write_result(info)
    if info:
        print(f"Library'ye yayınlandı: {info['branch_url']} / {info['release_url']}")
    else:
        # convert.yml'de bu adım PR açılmadan ÖNCE çalışır; sonucu PR gövdesi gösterir.
        # Elle çalıştırılmışsa (PR zaten açık) uyarıyı PR'a da yaz.
        _comment_on_pr(current_branch(),
                       "⚠️ Library'ye yayın başarısız oldu (bkz. convert workflow logu). "
                       "Çeviri bu PR'da duruyor, kaybolmadı.")


if __name__ == "__main__":
    main()
