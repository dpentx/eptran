"""Hitap tablosu, ciltler arası bağlam, kotasız sözlük denetimi ve epub seri bilgisi testleri."""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import glossary_check, memory as mem, previous_volume, series as series_lib  # noqa: E402
from lib.epub_meta import series_info, volume_from_slug  # noqa: E402

HITAP = [{"kim": "Maomao", "kime": "Jinshi", "bicim": "siz", "not": "Jinshi Efendi"},
         {"kim": "İmparator", "kime": "Jinshi", "bicim": "sen", "kim_en": "Emperor"},
         {"kim": "X", "kime": "Y", "bicim": "belki"},  # geçersiz biçim: atlanır
         "bozuk"]


class HitapTest(unittest.TestCase):
    def test_clean_and_filter_by_source(self):
        rows = series_lib.clean_hitap(HITAP)
        self.assertEqual(len(rows), 2)
        memory = series_lib.apply_overlay({"characters": {}, "terms": {}}, {"hitap": rows})
        self.assertEqual(mem.hitap_lines(memory, "Maomao bowed to Jinshi."),
                         ["Maomao → Jinshi: siz (Jinshi Efendi)"])
        self.assertEqual(len(mem.hitap_lines(memory, "The Emperor smiled at Jinshi and Maomao.")), 2)
        self.assertEqual(mem.hitap_lines(memory, "Lakan ate."), [])
        ctx = mem.build_context(memory, "Maomao and Jinshi.")
        self.assertIn("Hitap", ctx)
        self.assertIn("Maomao → Jinshi: siz", ctx)

    def test_runtime_keys_not_saved(self):
        d = tempfile.mkdtemp()
        memory = series_lib.apply_overlay({"characters": {"a": "b"}, "terms": {}},
                                          {"hitap": series_lib.clean_hitap(HITAP[:1])})
        memory = series_lib.apply_previous_volume(memory, {"slug": "k-1", "ozet": "Özet."})
        mem.save(d, memory)
        saved = json.load(open(os.path.join(d, mem.MEMORY_FILE), encoding="utf-8"))
        self.assertNotIn("hitap", saved)
        self.assertNotIn("onceki_cilt", saved)


class SeriesWinsTest(unittest.TestCase):
    """Seri (ve önceki cilt) kazanırken yalnızca harfi farklı eski kayıtlar da silinmeli."""

    def test_case_variants_and_cross_section_removed(self):
        memory = {"characters": {"Empress Dowager": "İmparatoriçe Anne", "Jinshi": "Jinshi"},
                  "terms": {"Chief lady-in-waiting": "Baş Hanımefendi",
                            "ladies-in-waiting": "harem kadınları", "rear palace": "arka saray"}}
        series = {"characters": {}, "terms": {"chief lady-in-waiting": "baş nedime",
                                              "Empress Dowager": "Ana İmparatoriçe",
                                              "ladies-in-waiting": "nedimeler"}}
        memory = series_lib.apply_overlay(memory, series)
        self.assertNotIn("Empress Dowager", memory["characters"])
        self.assertEqual(memory["characters"]["Jinshi"], "Jinshi")
        self.assertNotIn("Chief lady-in-waiting", memory["terms"])
        self.assertEqual(memory["terms"]["chief lady-in-waiting"], "baş nedime")
        self.assertEqual(memory["terms"]["ladies-in-waiting"], "nedimeler")
        self.assertEqual(memory["terms"]["rear palace"], "arka saray")  # seride yok: dokunulmaz
        ctx = mem.build_context(memory)
        for old in ("Baş Hanımefendi", "İmparatoriçe Anne", "harem kadınları"):
            self.assertNotIn(old, ctx)

    def test_previous_volume_also_wins_over_case_variants(self):
        memory = {"characters": {"lady lihua": "Lihua Hanımefendi"}, "terms": {}}
        memory = series_lib.apply_previous_volume(
            memory, {"slug": "knh-1", "characters": {"Lady Lihua": "Lihua Hanım"}})
        self.assertEqual(memory["characters"], {"Lady Lihua": "Lihua Hanım"})

    def test_series_dir_from_environment(self):
        from lib import epub_meta, library_publish
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "deneme.json"), "w", encoding="utf-8") as f:
            json.dump({"series": "Deneme Serisi", "kisa_ad": "Deneme",
                       "characters": {"A": "B"}, "terms": {"x": "y"}}, f)
        old = os.environ.get(series_lib.SERIES_DIR_ENV)
        os.environ[series_lib.SERIES_DIR_ENV] = d
        try:
            self.assertEqual(series_lib.series_dir(), d)
            self.assertIn("deneme", series_lib._list_slugs())
            self.assertEqual(series_lib.load("deneme")["characters"], {"A": "B"})
            self.assertEqual(epub_meta._series_file("deneme")["kisa_ad"], "Deneme")
            self.assertEqual(library_publish._series_display_name("deneme"), "Deneme Serisi")
        finally:
            if old is None:
                os.environ.pop(series_lib.SERIES_DIR_ENV, None)
            else:
                os.environ[series_lib.SERIES_DIR_ENV] = old
        self.assertEqual(series_lib.series_dir(), series_lib.SERIES_DIR)


class PreviousVolumeTest(unittest.TestCase):
    CATALOG = {"seriler": [{"klasor": "kusuriya", "ciltler": [
        {"slug": "knh-1"}, {"slug": "knh-11"}, {"slug": "knh-12"}, {"slug": "knh-15"}]},
        {"klasor": "baska", "ciltler": [{"slug": "bsk-12"}]}]}

    def test_find_previous(self):
        f = previous_volume.find_previous
        self.assertEqual(f(self.CATALOG, "kusuriya", 13), "knh-12")
        self.assertEqual(f(self.CATALOG, "kusuriya", 14), "knh-12")
        self.assertEqual(f(self.CATALOG, "kusuriya", 2), "knh-1")
        self.assertIsNone(f(self.CATALOG, "kusuriya", 1))
        self.assertIsNone(f(self.CATALOG, "yok", 5))

    def test_load_with_fake_fetch(self):
        files = {
            "catalog.json": self.CATALOG,
            "kusuriya/knh-12/ozet.json": {"kisa": "Maomao batıdan döndü.", "uzun": "..."},
            "kusuriya/knh-12/hafiza.json": {"characters": {"Jade Pavilion": "Yeşim Köşkü"}, "terms": {}},
        }

        def fetch(url):
            return files.get(url.split("/main/", 1)[1])
        prev = previous_volume.load("kusuriya", "knh-13", None, repo="o/r", fetch=fetch)
        self.assertEqual(prev["slug"], "knh-12")
        self.assertEqual(prev["characters"], {"Jade Pavilion": "Yeşim Köşkü"})
        self.assertIsNone(previous_volume.load("kusuriya", "knh-1", None, repo="o/r", fetch=fetch))
        self.assertIsNone(previous_volume.load(None, "knh-13", None, repo="o/r", fetch=fetch))

    def test_names_learned_late_in_the_book_are_carried(self):
        # Hafızanın sonundaki kayıtlar o cildin yeni öğrendikleridir; sınır onları kesmemeli.
        chars = {f"Name{i}": f"Ad{i}" for i in range(127)} | {"Shisui": "Shisui"}
        terms = {f"term{i}": f"terim{i}" for i in range(281)} | {"Whiteblossom": "Beyaz Çiçek"}

        def fetch(url, timeout=20):
            if url.endswith("catalog.json"):
                return {"seriler": [{"klasor": "k", "ciltler": [{"slug": "knh-04"}]}]}
            return {"characters": chars, "terms": terms} if url.endswith("hafiza.json") else None

        prev = previous_volume.load("k", "knh-5", fetch=fetch)
        self.assertEqual(prev["characters"].get("Shisui"), "Shisui")
        self.assertEqual(prev["terms"].get("Whiteblossom"), "Beyaz Çiçek")

    def test_refresh_while_translating(self):
        def files(slugs, memory):
            def fetch(url, timeout=20):
                if url.endswith("catalog.json"):
                    return {"seriler": [{"klasor": "k", "ciltler": [{"slug": s} for s in slugs]}]} if slugs else None
                slug, name = url.split("/")[-2:]
                return memory.get(slug) if name == "hafiza.json" else {"kisa": f"{slug} özeti"}
            return fetch
        r = previous_volume.refresh
        k3 = {"slug": "k-3", "ozet": "k-3 özeti", "characters": {"Shin": "Şin"}, "terms": {}}
        m3, m4 = {"characters": {"Shin": "Shin"}}, {"characters": {"Yao": "Yao"}}
        # aynı cildin düzeltilmiş hafızası gelir
        self.assertEqual(r(k3, "k", "k-5", fetch=files(["k-3"], {"k-3": m3}))["characters"], {"Shin": "Shin"})
        # daha yakın cilt yayımlandı
        self.assertEqual(r(k3, "k", "k-5", fetch=files(["k-3", "k-04"], {"k-3": m3, "k-04": m4}))["slug"], "k-04")
        # ama hafızası alınamadı: eldeki kalır; ağ yok: eldeki kalır; katalog eksik geldi: geri gidilmez
        self.assertIs(r(k3, "k", "k-5", fetch=files(["k-3", "k-04"], {"k-3": m3})), k3)
        self.assertIs(r(k3, "k", "k-5", fetch=files([], {})), k3)
        self.assertIs(r(k3, "k", "k-5", fetch=files(["k-1"], {"k-1": m4})), k3)
        # aynı cilt, hafıza dosyası bu kez alınamadı: eski karşılıklar korunur
        self.assertEqual(r(k3, "k", "k-5", fetch=files(["k-3"], {})), k3)
        # başta önceki cilt yoktu, sonra yayımlandı
        self.assertEqual(r(None, "k", "k-5", fetch=files(["k-04"], {"k-04": m4}))["slug"], "k-04")
        self.assertIsNone(r(None, "k", "k-5", fetch=files([], {})))

    def test_worker_refresh_updates_status_and_never_raises(self):
        import queue_worker as qw
        status = {"series": "Kusuriya", "volume": 5, "onceki_cilt": {"slug": "k-3"}}
        with mock.patch.object(previous_volume, "refresh", return_value={"slug": "k-04"}) as f:
            qw._refresh_previous(status, "k-5")
        f.assert_called_once_with({"slug": "k-3"}, "kusuriya", "k-5", 5)
        self.assertEqual(status["onceki_cilt"], {"slug": "k-04"})
        with mock.patch.object(previous_volume, "refresh", side_effect=OSError("ağ")):
            qw._refresh_previous(status, "k-5")
        self.assertEqual(status["onceki_cilt"], {"slug": "k-04"})
        seri_yok = {"onceki_cilt": None}
        qw._refresh_previous(seri_yok, "k-5")
        self.assertIsNone(seri_yok["onceki_cilt"])

    def test_precedence_series_over_previous_over_book(self):
        memory = {"characters": {"Jade Pavilion": "Yeşim Pavyonu", "A": "kitap"}, "terms": {}}
        memory = series_lib.apply_previous_volume(memory, {"slug": "k-12", "ozet": "x",
                                                           "characters": {"Jade Pavilion": "Yeşim Köşkü",
                                                                          "A": "önceki"}})
        memory = series_lib.apply_overlay(memory, {"characters": {"A": "seri"}})
        self.assertEqual(memory["characters"]["Jade Pavilion"], "Yeşim Köşkü")
        self.assertEqual(memory["characters"]["A"], "seri")
        self.assertIn("Önceki cilt (k-12)", mem.build_context(memory))


class GlossaryCheckTest(unittest.TestCase):
    CHARS = {"Jinshi": "Jinshi", "Gyoku-ou": "Gyoku-ou", "En'en": "En'en",
             "Empress Gyokuyou": "İmparatoriçe Gyokuyou", "Suiren": "Suiren",
             "Lahan's Brother": "Lahan'ın Kardeşi"}

    def test_findings_and_no_false_alarms(self):
        chapters = [(1, "t", "Jinsi geldi. Empress Gyokuyou gülümsedi. Gyokuou ile Enen konuştu. "
                             "Gyokuyou ve Lahan’ın Kardeşi de oradaydı. J-Jinshi! Maomao’nun pleasure district.")]
        eng = glossary_check.english_forms(chapters, self.CHARS, {"pleasure district": "zevk mahallesi"})
        self.assertEqual({e[0] for e in eng}, {"Empress Gyokuyou", "pleasure district"})
        var = {(w, c) for w, c, _, _ in glossary_check.variants(chapters, self.CHARS)}
        self.assertEqual(var, {("Jinsi", "Jinshi"), ("Gyokuou", "Gyoku-ou"), ("Enen", "En’en")})

    def test_frequent_similar_name_is_another_character(self):
        text = " ".join(["Suirei konuştu."] * 20 + ["Suiren baktı."] * 5)
        self.assertEqual(glossary_check.variants([(1, "t", text)], self.CHARS), [])


class EpubSeriesTest(unittest.TestCase):
    def test_series_info_and_metadata(self):
        self.assertEqual(volume_from_slug("knh-13"), 13)
        cwd = os.getcwd()
        tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(tmp, "series"))
        json.dump({"series": "Uzun Ad", "kisa_ad": "Kısa"}, open(os.path.join(tmp, "series", "s.json"), "w"))
        os.chdir(tmp)
        try:
            self.assertEqual(series_info("s-4", "s"), {"name": "Kısa", "index": 4})
            self.assertEqual(series_info("s-4", "s", 7)["index"], 7)
            self.assertIsNone(series_info("s-4", None))
            import convert
            out = os.path.join(tmp, "o.epub")
            convert.build_epub("s-4", [{"title": "Bölüm 1", "body": "“Merhaba.”\n\n⭘⬤⭘\n\nSon & <son>."}],
                               None, out, series=series_info("s-4", "s"))
            z = zipfile.ZipFile(out)
            opf = next(z.read(n).decode() for n in z.namelist() if n.endswith(".opf"))
            self.assertIn('name="calibre:series" content="Kısa"', opf)
            self.assertIn('property="group-position">4<', opf)
            ch = next(z.read(n).decode() for n in z.namelist() if "chapter_001" in n)
            self.assertIn("../Style/default.css", ch)
            self.assertIn('class="sahne"', ch)
            self.assertIn("Son &amp; &lt;son&gt;.", ch)
        finally:
            os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()


class VolumeSummaryTest(unittest.TestCase):
    def test_summarize_skips_front_back_matter_and_validates(self):
        import volume_summary as vs
        d = tempfile.mkdtemp()
        long = "Uzun bir paragraf. " * 120
        for name, text in {"001.txt": "Karakter Tanımları\n\n" + long,
                           "002.txt": "Bölüm 1: Başlangıç\n\n" + long,
                           "003.txt": "Telif Hakkı\n\nKısa."}.items():
            open(os.path.join(d, name), "w", encoding="utf-8").write(text)
        files = sorted(os.path.join(d, f) for f in os.listdir(d))
        self.assertEqual([t for _, t, _ in vs.story_chapters(files)], ["Bölüm 1: Başlangıç"])
        seen = {}

        def llm(system, user):
            seen["user"] = user
            return '```json\n{"kisa": "Kısa özet.", "uzun": "Uzun.", "karakterler": {"Maomao": "eczacı"}, "acik_uclar": ["x"]}\n```'
        out = vs.summarize("k-1", files, llm)
        self.assertEqual(out["kisa"], "Kısa özet.")
        self.assertNotIn("Karakter Tanımları", seen["user"])
        self.assertIsNone(vs.summarize("k-1", files, lambda s, u: None))
        self.assertIsNone(vs.summarize("k-1", files, lambda s, u: '{"uzun": "kisa yok"}'))


class MissingSummariesTest(unittest.TestCase):
    def test_lists_published_volumes_without_summary_in_natural_order(self):
        import tempfile
        import volume_context as vc
        with tempfile.TemporaryDirectory() as work:
            d = os.path.join(work, "kusuriya")
            for slug in ("knh-11", "knh-2", "knh-1"):
                os.makedirs(os.path.join(d, slug))
            with open(os.path.join(d, "knh-1", "ozet.json"), "w") as f:
                f.write("{}")
            with open(os.path.join(d, "index.json"), "w") as f:
                json.dump({"ciltler": [{"slug": "knh-11"}, {"slug": "knh-2"}, {"slug": "knh-1"},
                                       {"slug": "yok"}]}, f)
            os.makedirs(os.path.join(work, ".golden", "x"))
            self.assertEqual(vc._missing_summaries(work), ["knh-2", "knh-11"])
