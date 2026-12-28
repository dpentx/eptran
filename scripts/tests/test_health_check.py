"""scripts/health_check.py için testler (ağ yok: geçici library klasörü, sahte gh ve site)."""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _yardimci import GeciciKlasorTestCase  # noqa: E402

import health_check as hc  # noqa: E402
from lib.library_catalog import write_catalog  # noqa: E402

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


def make_library(root, chapters=None, declared=None, cover=True, catalog=True):
    chapters = chapters or {"knh-1": 3}
    d = os.path.join(root, "kusuriya")
    os.makedirs(d)
    vols = []
    for slug, n in chapters.items():
        os.makedirs(os.path.join(d, slug))
        for i in range(1, n + 1):
            with open(os.path.join(d, slug, f"{i:03d}.txt"), "w", encoding="utf-8") as f:
                f.write(f"Bölüm {i}: Başlık\n\n“Merhaba,” dedi.\n")
        if cover:
            open(os.path.join(d, slug, "cover.jpg"), "wb").close()
        vols.append({"slug": slug, "bolum_sayisi": (declared or {}).get(slug, n)})
    with open(os.path.join(d, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"seri": "kusuriya", "ad": "K", "ciltler": vols}, f)
    if catalog:
        write_catalog(root, "o/lib")


def levels(report):
    return [(lv, area) for lv, area, _ in report.items]


def messages(report):
    return " | ".join(m for _, _, m in report.items)


class FakeGh:
    def __init__(self, releases=(), lib_branches=(), ep_branches=(), open_heads=(), dates=None, ahead=None):
        self._rel, self._lb, self._eb = list(releases), list(lib_branches), list(ep_branches)
        self._heads, self._dates, self._ahead = set(open_heads), dates or {}, ahead or {}

    def releases(self, repo):
        return self._rel

    def branches(self, repo):
        names = self._lb if repo == "o/lib" else self._eb
        return [(n, f"sha-{n}") for n in names]

    def commit_date(self, repo, sha):
        return self._dates.get(sha, "2026-12-20T00:00:00Z")

    def ahead_by(self, repo, base, head):
        value = self._ahead.get(head, 1)
        if isinstance(value, Exception):
            raise value
        return value

    def open_pr_heads(self, repo):
        return self._heads


def run(tmp_path, gh=None, site=None, **lib):
    root = str(tmp_path / "lib")
    os.makedirs(root)
    make_library(root, **lib)
    return hc.run(root, hc.Report(), "o/lib", "o/ep", None, gh=gh, site_novels=site, now=NOW)


def rel(tag, draft=False, created="2026-12-01T00:00:00Z", assets=None):
    return {"tag": tag, "draft": draft, "created": created,
            "assets": [f"{tag}_tr.epub"] if assets is None else assets}


class HealthCheckTest(GeciciKlasorTestCase):
    """Bu testler eskiden yalın pytest fonksiyonlarıydı; CI `unittest discover` ile koştuğu için
    hiç çalışmıyorlardı (bkz. test_ci_toplama.py)."""

    def test_clean_library_has_only_info(self):
        r = run(self.tmp_path, gh=FakeGh(releases=[rel("knh-1"), rel("koreader", assets=["x.zip"])]),
                site=[{"sourceKey": "knh-1", "chapters": 3, "status": "completed"}])
        assert all(lv == hc.BILGI for lv, _ in levels(r)), messages(r)

    def test_chapter_gap_and_count_mismatch(self):
        root = str(self.tmp_path / "lib")
        os.makedirs(root)
        make_library(root, chapters={"knh-1": 4}, declared={"knh-1": 5})
        os.remove(os.path.join(root, "kusuriya", "knh-1", "002.txt"))
        r = hc.run(root, hc.Report(), "o/lib", "o/ep", None, now=NOW)
        text = messages(r)
        assert "boşluk" in text and "002" in text
        assert "5 bölüm diyor, klasörde 3" in text

    def test_stale_catalog_and_missing_cover(self):
        root = str(self.tmp_path / "lib")
        os.makedirs(root)
        make_library(root, cover=False)
        with open(os.path.join(root, "catalog.json"), "w") as f:
            json.dump({"surum": 1, "repo": "o/lib", "seriler": []}, f)
        r = hc.run(root, hc.Report(), "o/lib", "o/ep", None, now=NOW)
        assert "bayat" in messages(r)
        assert "kapak yok" in messages(r)

    def test_release_problems(self):
        gh = FakeGh(releases=[rel("knh-1", draft=True), rel("test-x"),
                              rel("libtest", draft=True, created="2026-11-01T00:00:00Z")])
        r = run(self.tmp_path, gh=gh)
        text = messages(r)
        assert "yayımlanmış Release yok (yalnızca draft" in text
        assert "`test-x`" in text and "karşılığı olmayan" in text
        assert "`libtest`" in text and "draft" in text

    def test_release_without_epub_asset(self):
        r = run(self.tmp_path, gh=FakeGh(releases=[rel("knh-1", assets=["baska.zip"])]))
        assert "`knh-1_tr.epub` yok" in messages(r)

    def test_branch_hygiene(self):
        gh = FakeGh(releases=[rel("knh-1")],
                    lib_branches=["main", "staging/knh-1", "staging/yok", "staging/knh-9", "oneri/knh-1-002-1",
                                  "yeniden/knh-1-5"],
                    ep_branches=["main", "book/knh-9", "book/eski", "queue/knh-20"],
                    open_heads={"yeniden/knh-1-5"},
                    dates={"sha-book/eski": "2026-12-01T00:00:00Z"})
        r = run(self.tmp_path, gh=gh)
        text = messages(r)
        assert "staging/knh-1" in text and "yayımlı ama staging" in text
        assert "staging/yok" in text and "öksüz" in text
        assert "staging/knh-9" not in text           # kitap hâlâ çevriliyor
        assert "oneri/knh-1-002-1" in text           # açık PR'ı yok
        assert "yeniden/knh-1-5" not in text         # açık PR'ı var
        assert "book/eski" in text and "20 gündür" in text
        assert "book/knh-9" not in text              # dün ilerlemiş
        assert "queue/knh-20" in text

    def test_queue_branches(self):
        gh = FakeGh(releases=[rel("knh-1")],
                    ep_branches=["main", "queue/knh-20", "queue/knh-21", "queue/knh-1", "queue/knh-22"],
                    ahead={"queue/knh-21": 0, "queue/knh-22": RuntimeError("compare başarısız")})
        r = run(self.tmp_path, gh=gh)
        by_branch = {b: [(lv, m) for lv, area, m in r.items if f"`{b}`" in m]
                     for b in ("queue/knh-20", "queue/knh-21", "queue/knh-1", "queue/knh-22")}
        assert by_branch["queue/knh-20"] == [(hc.BILGI, "eptran `queue/knh-20`: sırada bekleyen kitap.")]
        (lv, msg), = by_branch["queue/knh-21"]
        assert lv == hc.UYARI and "yetim" in msg and "silinebilir" in msg
        (lv, msg), = by_branch["queue/knh-1"]          # knh-1 library'de yayımlı
        assert lv == hc.UYARI and "zaten yayımlı" in msg and "baştan çevrilir" in msg
        (lv, msg), = by_branch["queue/knh-22"]         # karşılaştırma başarısız: eski davranış
        assert lv == hc.BILGI and "sırada bekleyen" in msg

    def test_site_comparison(self):
        site = [{"sourceKey": "knh-1", "chapters": 2, "status": "ongoing"},
                {"sourceKey": "knh-99", "chapters": 9, "status": "completed"}]
        r = run(self.tmp_path, site=site, chapters={"knh-1": 3, "knh-2": 1})
        text = messages(r)
        assert "sitede 2 bölüm, library'de 3" in text
        assert "devam ediyor" in text
        assert "`knh-2` library'de yayımlı ama sitede yok" in text
        assert "`knh-99` sitede var ama library'de yok" in text

    def test_gh_failure_is_reported_not_raised(self):
        class Broken(FakeGh):
            def releases(self, repo):
                raise RuntimeError("rate limit")
        r = run(self.tmp_path, gh=Broken())
        assert ("uyarı", "release") in levels(r)

    def test_output_leftovers(self):
        root = self.tmp_path / "ep"
        (root / "output").mkdir(parents=True)
        (root / "output" / ".gitkeep").write_text("")
        r = hc.Report()
        hc.check_output(str(root), r)
        assert r.items == []
        (root / "output" / "knh-9").mkdir()
        hc.check_output(str(root), r)
        assert "knh-9" in messages(r)

    def test_markdown_orders_by_severity(self):
        r = hc.Report()
        r.add(hc.BILGI, "a", "bilgi")
        r.add(hc.HATA, "b", "hata")
        md = r.markdown()
        assert md.index("hata") < md.index("bilgi")
        assert "1 hata · 0 uyarı · 1 bilgi" in md

    def test_titles_missing_subtitle_and_count_mismatch(self):
        root = str(self.tmp_path / "lib")
        os.makedirs(root)
        make_library(root, chapters={"knh-1": 2, "knh-2": 2})
        with open(os.path.join(root, "kusuriya", "knh-1", "002.txt"), "w", encoding="utf-8") as f:
            f.write("Bölüm 2\n\nMetin.\n")
        orig = self.tmp_path / "orig"
        orig.mkdir()
        (orig / "knh-1.epub").write_text("x")
        (orig / "knh-2.epub").write_text("x")
        titles = {"knh-1.epub": ["Chapter 1: A", "Chapter 2: The Liar"], "knh-2.epub": ["Chapter 1: A"]}
        r = hc.Report()
        vols = hc.library_volumes(root)
        hc.check_titles(root, vols, r, str(orig), extract=lambda p: titles[os.path.basename(p)])
        text = messages(r)
        assert "knh-1" in text and "002" in text and "alt başlığı" in text
        assert "kaynakta 1, library'de 2" in text

    def test_glossary_drift(self):
        root = str(self.tmp_path / "lib")
        os.makedirs(root)
        make_library(root, chapters={"knh-1": 1, "knh-2": 1})

        def hafiza(slug, terms, chars):
            with open(os.path.join(root, "kusuriya", slug, "hafiza.json"), "w", encoding="utf-8") as f:
                json.dump({"characters": chars, "terms": terms}, f, ensure_ascii=False)

        hafiza("knh-1", {"food service": "Yemek Dairesi", "heir apparent": "veliaht", "cacao": "Kakao",
                         "qilin": "kilin (efsanevi hayvan)"}, {"Lahan’s Brother": "Lahan’ın Kardeşi"})
        hafiza("knh-2", {"Food Service": "Yemek Servisi", "heir apparent": "taht veliahtı", "Cacao": "kakao",
                         "qilin": "kilin"}, {"Lahan's Brother": "Lahan'ın Kardeşi"})
        series = self.tmp_path / "series"
        series.mkdir()
        (series / "kusuriya.json").write_text(json.dumps({"terms": {"heir apparent": "veliaht"}}), encoding="utf-8")
        report = hc.Report()
        hc.check_glossary_drift(root, hc.library_volumes(root), str(series), report)
        text = messages(report)
        assert levels(report) == [(hc.UYARI, "sözlük")]
        assert "1 terim" in text and "`food service`" in text and "Yemek Servisi (knh-2)" in text
        assert "heir apparent" not in text                              # seri dosyasında sabit
        assert "cacao" not in text and "qilin" not in text and "Lahan" not in text   # yalnızca biçim farkı

    def test_glossary_drift_tek_cilt_ve_bozuk_hafiza_sessiz(self):
        root = str(self.tmp_path / "lib")
        os.makedirs(root)
        make_library(root, chapters={"knh-1": 1, "knh-2": 1})
        with open(os.path.join(root, "kusuriya", "knh-1", "hafiza.json"), "w", encoding="utf-8") as f:
            f.write("{bozuk")
        report = hc.Report()
        hc.check_glossary_drift(root, hc.library_volumes(root), str(self.tmp_path / "yok"), report)
        assert report.items == []
