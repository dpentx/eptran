"""Bekleyen kitapların listesi ve kapakları (scripts/pending_books.py).

GitHub sahte bir nesneyle, eptran-library yerel bir bare repo ile taklit edilir (LIBRARY_CLONE_URL).
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ebooklib import epub  # noqa: E402
from PIL import Image  # noqa: E402

import pending_books as pb  # noqa: E402


def make_epub(path: str, title: str, author: str = "Yazar Adı", color=(30, 90, 160)) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (600, 900), color).save(buf, format="JPEG")
    book = epub.EpubBook()
    book.set_identifier("bekleyen-" + title)
    book.set_title(title)
    book.set_language("en")
    book.add_author(author)
    book.set_cover("Images/cover.jpg", buf.getvalue())
    ch = epub.EpubHtml(title="Chapter 1", file_name="Text/ch1.xhtml", lang="en")
    ch.content = "<html><body><h1>Chapter 1</h1><p>" + "Words here. " * 60 + "</p></body></html>"
    book.add_item(ch)
    book.toc = [ch]
    book.spine = ["cover", ch]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(path, book)


class FakeGitHub:
    """branches -> {ad: {"status": dict|None, "files": {yol: yerel_dosya}, "ahead": int, "date": str}}"""

    def __init__(self, branches: dict):
        self.b = branches
        self.downloads = []

    def branches(self):
        return list(self.b)

    def upload_info(self, branch):
        info = self.b[branch]
        return info.get("ahead", 1) > 0, info.get("date", "")

    def list_dir(self, path, ref):
        prefix = path.rstrip("/") + "/"
        return [p[len(prefix):] for p in self.b[ref].get("files", {})
                if p.startswith(prefix) and "/" not in p[len(prefix):]]

    def read_json(self, path, ref):
        return self.b[ref].get("status") if path == "status.json" else None

    def download(self, path, ref, dest):
        self.downloads.append((ref, path))
        shutil.copyfile(self.b[ref]["files"][path], dest)


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class PendingBooksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.remote = os.path.join(self.tmp, "library.git")
        git("init", "--quiet", "--bare", self.remote)
        env = mock.patch.dict(os.environ, {"LIBRARY_CLONE_URL": self.remote, "GIT_AUTHOR_NAME": "t",
                                           "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                                           "GIT_COMMITTER_EMAIL": "t@t"})
        env.start()
        self.addCleanup(env.stop)
        self.files = {}
        for slug, title in (("knh-3", "Volume 3"), ("knh-04", "Volume 4"), ("knh-05", "Volume 5")):
            path = os.path.join(self.tmp, f"{slug}.epub")
            make_epub(path, f"The Apothecary Diaries: {title}")
            self.files[slug] = path
        pdf = os.path.join(self.tmp, "belge.pdf")
        with open(pdf, "wb") as f:
            f.write(b"%PDF-1.4 test")
        self.files["belge"] = pdf

    def api(self, **extra):
        branches = {
            "main": {},
            "book/knh-3": {"status": {"status": "running", "book": "knh-3", "library_series": "kusuriya",
                                      "volume": 3, "started_at": "2026-12-22T23:14:26Z"},
                           "files": {"input/.originals/knh-3.epub": self.files["knh-3"],
                                     "input/.originals/knh-1.epub": self.files["knh-3"]}},
            "queue/knh-05": {"date": "2026-12-21T18:44:43Z",
                             "files": {"input/knh-05.epub": self.files["knh-05"], "input/.gitkeep": "x"}},
            "queue/knh-04": {"date": "2026-12-21T18:43:38Z", "files": {"input/knh-04.epub": self.files["knh-04"]}},
            "queue/yetim": {"ahead": 0},                                   # yarım kalmış yükleme
            "queue/belge": {"date": "2026-12-21T19:00:00Z", "files": {"input/belge.pdf": self.files["belge"]}},
            "staging/knh-3": {},
        }
        branches.update(extra)
        return FakeGitHub(branches)

    def read_branch(self):
        out = os.path.join(self.tmp, "kontrol")
        shutil.rmtree(out, ignore_errors=True)
        git("clone", "--quiet", "--branch", pb.BRANCH, self.remote, out)
        with open(os.path.join(out, pb.MANIFEST), encoding="utf-8") as f:
            return out, json.load(f)

    def test_liste_sira_durum_ve_kapaklar(self):
        api = self.api()
        self.assertTrue(pb.run(api, os.path.join(self.tmp, "w1")))
        out, data = self.read_branch()
        books = data["kitaplar"]
        self.assertEqual([b["slug"] for b in books], ["knh-3", "knh-04", "knh-05", "belge"])
        self.assertEqual([b["sira"] for b in books], [0, 1, 2, 3])
        self.assertEqual([b["durum"] for b in books], ["cevriliyor", "sirada", "sirada", "sirada"])
        k4 = books[1]
        self.assertEqual(k4["baslik"], "The Apothecary Diaries: Volume 4")
        self.assertEqual(k4["yazar"], "Yazar Adı")
        self.assertEqual(k4["cilt"], 4)
        self.assertEqual((k4["kapak"], k4["kapak_saat"]), ("knh-04/kapak.jpg", "knh-04/kapak-saat.jpg"))
        self.assertEqual((books[0]["seri"], books[0]["cilt"]), ("kusuriya", 3))
        self.assertIsNone(books[3]["kapak"])                       # PDF: kapak yok ama listede
        self.assertEqual(books[3]["baslik"], "belge")
        with Image.open(os.path.join(out, "knh-04", "kapak.jpg")) as plain, \
                Image.open(os.path.join(out, "knh-04", "kapak-saat.jpg")) as clock:
            self.assertEqual(plain.size, (400, 600))                # lib/cover.MAX_WIDTH
            self.assertEqual(clock.size, plain.size)
            cx, cy = plain.size[0] // 2, plain.size[1] // 2
            self.assertGreater(sum(clock.getpixel((cx + 30, cy - 5))), 600)   # saat kadranı beyaz
            self.assertLess(sum(clock.getpixel((cx, cy))), 150)              # merkez siyah
        self.assertTrue(os.path.exists(os.path.join(out, "README.md")))
        self.assertNotIn("guncellendi", {k for b in books for k in b})
        self.assertIn("guncellendi", data)

    def test_kaynak_dalda_yoksa_private_eptran_sourcetan_okunur(self):
        # Ocak 2027: epub'lar private eptran-source'ta. Süren kitabın dalında kaynak yok; sıradaki kitabın
        # dalında epub yerine işaret dosyası var (input/<ad>.kaynak.json -> eptran-source'taki yol).
        class PointerGitHub(FakeGitHub):
            def read_json(self, path, ref):
                value = self.b[ref].get("files", {}).get(path)
                return value if isinstance(value, dict) else super().read_json(path, ref)

        private = {"input/.originals/knh-3.epub": self.files["knh-3"], "queue/knh-06.epub": self.files["knh-04"]}
        api = PointerGitHub({
            "main": {},
            "book/knh-3": {"status": {"status": "running", "book": "knh-3", "started_at": "2026-12-22T23:14:26Z"}},
            "queue/knh-06": {"date": "2027-01-02T10:00:00Z",
                             "files": {"input/knh-06.epub.kaynak.json": {"path": "queue/knh-06.epub"}}},
        })
        from lib import source_store
        with mock.patch.object(source_store, "locate", lambda path: private.get(path)):
            self.assertTrue(pb.run(api, os.path.join(self.tmp, "w1")))
        out, data = self.read_branch()
        books = {b["slug"]: b for b in data["kitaplar"]}
        self.assertEqual(books["knh-3"]["kapak"], "knh-3/kapak.jpg")
        self.assertEqual(books["knh-06"]["baslik"], "The Apothecary Diaries: Volume 4")
        self.assertEqual(api.downloads, [], "kaynak eptran'ın dallarından indirilmedi")

    def test_buyuk_harfli_kuyruk_adi_listeye_kucuk_harfle_girer(self):
        # Ocak 2027, Nekomonogatari Beyaz: kuyruk dalının adı dosya adından geliyor, büyük harf içeriyor.
        # Eskiden listeye hiç girmiyordu. KOReader eklentisi ve yükleme sitesi yalnızca küçük harfli adları
        # (ve kapak yollarını) kabul ediyor; dalın asıl adı "kuyruk"ta, site sıradaki kitabı onunla eşler.
        raw = "Monogatari_Series_v08_-_NEKOMONOGATARI__WHITE___Vertical___LuCaZ_"
        api = self.api(**{f"queue/{raw}": {
            "date": "2026-12-21T19:30:00Z",
            "files": {"input/Monogatari Series v08 - NEKOMONOGATARI (WHITE) [Vertical] [LuCaZ].epub":
                      self.files["knh-05"]}}})
        self.assertTrue(pb.run(api, os.path.join(self.tmp, "w1")))
        out, data = self.read_branch()
        row = data["kitaplar"][-1]
        key = raw.lower()
        self.assertEqual((row["slug"], row["kuyruk"], row["sira"], row["cilt"]), (key, raw, 4, 8))
        self.assertEqual(row["kapak_saat"], f"{key}/kapak-saat.jpg")
        self.assertTrue(os.path.exists(os.path.join(out, key, "kapak.jpg")))
        self.assertNotIn("kuyruk", data["kitaplar"][1], "küçük harfli adlarda alan yok, liste eskisi gibi")
        # KOReader eklentisinin kuralları (eptran-library koreader/eptran.koplugin/eptranlib.lua):
        # PENDING_SLUG ^[%l%d][%l%d%-_%.]*$ ve kapak yolu <ad>/<dosya>.jpg, hepsi küçük harf.
        self.assertRegex(row["slug"], r"^[a-z0-9][a-z0-9._-]*$")
        self.assertRegex(row["kapak_saat"], r"^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*\.jpe?g$")

    def test_siradaki_kitabin_serisi_ve_seri_adlari(self):
        # KOReader eklentisi katalogda henüz olmayan seriyi (ilk cildi yayımlanmamış) listedeki "seriler"den
        # alınan adla kendi klasöründe toplar; sıradaki kitap serisini dosya adından (seri dosyasının takma adı).
        series_dir = os.path.join(self.tmp, "series")
        os.makedirs(series_dir)
        for slug, data in (("monogatari", {"series": "Monogatari", "kisa_ad": "Monogatari", "aliases": ["Monogatari"]}),
                           ("kusuriya", {"series": "Kusuriya no Hitorigoto (Eczacı Günlükleri)",
                                         "kisa_ad": "Kusuriya no Hitorigoto", "aliases": ["Apothecary"]}),
                           ("bos", {"aliases": ["Hiçbiryerde"]})):
            with open(os.path.join(series_dir, f"{slug}.json"), "w", encoding="utf-8") as f:
                json.dump(data, f)
        raw = "Monogatari_Series_v08_-_NEKOMONOGATARI__WHITE___Vertical___LuCaZ_"
        white = os.path.join(self.tmp, "white.epub")
        make_epub(white, "NEKOMONOKATARI WHITE", "Nisioisin")   # epub'daki yazım hatası aynen
        api = self.api(**{
            "book/mono-7": {"status": {"status": "running", "book": "mono-7", "series": "monogatari",
                                       "library_series": "monogatari", "volume": 7,
                                       "started_at": "2027-01-02T10:32:31Z"}},
            f"queue/{raw}": {"date": "2027-01-02T10:23:10Z", "files": {
                "input/Monogatari Series v08 - NEKOMONOGATARI (WHITE) [Vertical] [LuCaZ].epub": white}}})
        with mock.patch.dict(os.environ, {"EPTRAN_SERIES_DIR": series_dir}):
            self.assertTrue(pb.run(api, os.path.join(self.tmp, "w1")))
        _, data = self.read_branch()
        rows = {b["slug"]: b for b in data["kitaplar"]}
        self.assertEqual(rows[raw.lower()]["seri"], "monogatari", "sıradaki kitabın serisi dosya adından")
        self.assertEqual(rows["mono-7"]["seri"], "monogatari")
        self.assertEqual(rows["knh-05"]["seri"], "kusuriya", "epub başlığındaki takma addan")
        self.assertIsNone(rows["belge"]["seri"], "takma adı tutmayan dosya serisiz kalır")
        self.assertEqual(data["seriler"], {
            "kusuriya": {"ad": "Kusuriya no Hitorigoto (Eczacı Günlükleri)", "kisa_ad": "Kusuriya no Hitorigoto"},
            "monogatari": {"ad": "Monogatari", "kisa_ad": "Monogatari"}})

    def test_kuyruk_adindan_cilt_numarasi(self):
        for raw, vol in (("knh-04", 4), ("Monogatari_Series_v08_-_NEKOMONOGATARI__WHITE___Vertical___LuCaZ_", 8),
                         ("Kusuriya_no_Hitorigoto_Vol_12_", 12), ("Seri-Volume-3-Son", 3), ("v2ray_rehber", None),
                         ("belge", None)):
            self.assertEqual(pb._volume_of(raw), vol, raw)
        self.assertEqual(pb._queue_key("_LuCaZ__Kitap"), "lucaz__kitap")
        self.assertIsNone(pb._queue_key("___"))

    def test_ikinci_calistirma_epub_indirmez_ve_degisiklik_yoksa_commit_yok(self):
        self.assertTrue(pb.run(self.api(), os.path.join(self.tmp, "w1")))
        api = self.api()
        self.assertFalse(pb.run(api, os.path.join(self.tmp, "w2")))
        self.assertEqual(api.downloads, [])

    def test_ceviri_baslayinca_kuyruktan_duser_ve_yeni_kisa_adla_gelir(self):
        pb.run(self.api(), os.path.join(self.tmp, "w1"))
        # knh-04 çevrilmeye başladı: kısa adı knh-4 oldu, eski queue/ dalı henüz silinmedi.
        api = self.api(**{
            "book/knh-4": {"status": {"status": "running", "source_name": "knh-04", "library_series": "kusuriya",
                                      "volume": 4, "started_at": "2026-12-24T15:00:00Z"},
                           "files": {"input/.originals/knh-4.epub": self.files["knh-04"]}},
        })
        api.b["book/knh-3"]["status"].update(status="completed", review_status="completed")
        pb.run(api, os.path.join(self.tmp, "w2"))
        out, data = self.read_branch()
        rows = [(b["slug"], b["durum"], b["sira"]) for b in data["kitaplar"]]
        self.assertEqual(rows, [("knh-4", "cevriliyor", 0), ("knh-3", "hazirlaniyor", 0),
                                ("knh-05", "sirada", 1), ("belge", "sirada", 2)])
        self.assertFalse(os.path.exists(os.path.join(out, "knh-04")))   # eski klasör silindi
        self.assertTrue(os.path.exists(os.path.join(out, "knh-4", "kapak-saat.jpg")))

    def test_yayimlanan_kitap_listeden_ve_daldan_duser(self):
        pb.run(self.api(), os.path.join(self.tmp, "w1"))
        api = self.api()
        del api.b["book/knh-3"]                                     # PR birleşti, dal silindi
        pb.run(api, os.path.join(self.tmp, "w2"))
        out, data = self.read_branch()
        self.assertNotIn("knh-3", [b["slug"] for b in data["kitaplar"]])
        self.assertFalse(os.path.exists(os.path.join(out, "knh-3")))

    def test_onay_bekleyen_ve_hazirlanan_durumlari(self):
        self.assertEqual(pb._book_state(None), pb.CEVRILIYOR)
        self.assertEqual(pb._book_state({"status": "completed", "review_status": "running"}), pb.CEVRILIYOR)
        self.assertEqual(pb._book_state({"status": "completed", "review_status": "completed"}), pb.HAZIRLANIYOR)
        self.assertEqual(pb._book_state({"status": "completed", "review_status": "completed",
                                         "convert_status": "completed"}), pb.ONAY)

    def test_indirme_hatasi_listeyi_bozmaz(self):
        api = self.api()
        api.download = mock.Mock(side_effect=RuntimeError("ağ yok"))
        self.assertTrue(pb.run(api, os.path.join(self.tmp, "w1")))
        _, data = self.read_branch()
        self.assertEqual(len(data["kitaplar"]), 4)
        self.assertTrue(all(b["kapak"] is None for b in data["kitaplar"]))

    def test_ayni_adla_biten_baska_dal_karistirilmaz(self):
        # library'de "koreader/bekleyenler" diye bir dal varken "bekleyenler" yok sanılmamalı.
        seed = os.path.join(self.tmp, "seed")
        git("init", "--quiet", "-b", "koreader/bekleyenler", seed)
        with open(os.path.join(seed, "x.txt"), "w") as f:
            f.write("x")
        git("add", "x.txt", cwd=seed)
        git("commit", "--quiet", "-m", "x", cwd=seed)
        git("push", "--quiet", self.remote, "koreader/bekleyenler", cwd=seed)
        self.assertTrue(pb.run(self.api(), os.path.join(self.tmp, "w1")))
        out, data = self.read_branch()
        self.assertEqual(len(data["kitaplar"]), 4)
        self.assertFalse(os.path.exists(os.path.join(out, "x.txt")))

    def test_push_reddedilirse_bastan_kurulur(self):
        calls = {"n": 0}
        real_push = pb.push

        def flaky(work):
            calls["n"] += 1
            return False if calls["n"] == 1 else real_push(work)
        with mock.patch.object(pb, "push", side_effect=flaky):
            self.assertTrue(pb.run(self.api(), os.path.join(self.tmp, "w1")))
        self.assertEqual(calls["n"], 2)


class DownloadTest(unittest.TestCase):
    def test_ikili_dosya_api_ile_ham_iner(self):
        seen = {}
        payload = bytes(range(256)) * 50            # metin olmayan içerik

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.close()

        def fake_urlopen(req, timeout):
            seen["url"], seen["headers"] = req.full_url, dict(req.header_items())
            return Resp(payload)
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"GH_TOKEN": "tkn"}):
            dest = os.path.join(d, "x.epub")
            pb.GitHub("dpentx/eptran").download("input/knh 04.epub", "queue/knh-04", dest, urlopen=fake_urlopen)
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), payload)
        self.assertEqual(seen["url"], "https://api.github.com/repos/dpentx/eptran/contents/input/knh%2004.epub"
                                      "?ref=queue%2Fknh-04")
        self.assertEqual(seen["headers"]["Accept"], "application/vnd.github.raw")
        self.assertEqual(seen["headers"]["Authorization"], "Bearer tkn")


class WorkflowWiringTest(unittest.TestCase):
    ROOT = os.path.join(os.path.dirname(__file__), "..", "..")

    def read(self, rel):
        with open(os.path.join(self.ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_is_akisi_yuklenir_ve_tetikleyiciler(self):
        import yaml
        wf = yaml.safe_load(self.read(".github/workflows/pending-books.yml"))
        on = wf.get("on", wf.get(True))
        self.assertIn("queue/**", on["push"]["branches"])
        self.assertIn("workflow_dispatch", on)
        self.assertIn("schedule", on)
        self.assertEqual(wf["concurrency"]["group"], "pending-books")
        steps = "\n".join(str(s.get("run", "")) for s in wf["jobs"]["pending"]["steps"])
        self.assertIn("pending_books.py", steps)

    def test_butun_is_akislari_yuklenir(self):
        import glob
        import yaml
        for path in glob.glob(os.path.join(self.ROOT, ".github", "workflows", "*.yml")):
            with self.subTest(path=os.path.basename(path)), open(path, encoding="utf-8") as f:
                self.assertIsInstance(yaml.safe_load(f), dict)

    def test_ceviri_baslarken_ve_pr_kapaninca_tetiklenir(self):
        self.assertIn('trigger_workflow("pending-books.yml")', self.read("scripts/translate.py"))
        self.assertIn("pending-books.yml", self.read(".github/workflows/delete-merged-book-branch.yml"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
