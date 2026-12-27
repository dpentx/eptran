"""manga/ iskeletinin testleri (ağa çıkmaz; görsel model ve çeviri sahte)."""
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "scripts"))

from PIL import Image  # noqa: E402

import pipeline  # noqa: E402
from mangalib import layout, pages as pg, render  # noqa: E402
from mangalib.blocks import TextBlock, from_model  # noqa: E402
from mangalib.translate import build_user, parse_translations  # noqa: E402
from mangalib.vision import parse_blocks  # noqa: E402

MONO = lambda size: (lambda s: len(s) * size * 0.6)  # sabit genişlikli sahte ölçü


def png(w=400, h=600, color=(30, 30, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), color).save(out, format="PNG")
    return out.getvalue()


class LayoutTest(unittest.TestCase):
    def test_wrap_and_long_word(self):
        self.assertEqual(layout.wrap("bir iki üç dört", 6 * 6, MONO(10)), ["bir", "iki üç", "dört"])
        lines = layout.wrap("Muvaffakiyetsizleştiricileştiriveremeyebileceklerimizdenmişsinizcesine", 60, MONO(10))
        self.assertTrue(all(MONO(10)(l) <= 60 for l in lines) and "".join(lines).startswith("Muvaffak"))

    def test_fit_largest_size(self):
        size, lines = layout.fit("Merhaba dünya", 200, 100, MONO)
        self.assertTrue(all(MONO(size)(l) <= 200 for l in lines))
        self.assertLessEqual(len(lines) * size * 1.15, 100)
        bigger = layout.fit("Merhaba dünya", 200, 100, MONO, max_size=size + 1)[0]
        self.assertEqual(bigger, size)  # bir büyüğü sığmıyor
        self.assertEqual(layout.fit("Çok uzun bir metin " * 20, 20, 10, MONO)[0], 8)  # taşma: en küçük


class PagesTest(unittest.TestCase):
    def test_read_natural_order_and_junk(self):
        d = tempfile.mkdtemp()
        cbz = os.path.join(d, "c.cbz")
        with zipfile.ZipFile(cbz, "w") as z:
            for name in ("p10.png", "p2.png", "p1.jpg", "__MACOSX/._p3.png", ".gizli.png", "notlar.txt", "alt/p3.webp"):
                z.writestr(name, png(10, 10))
        names = [p.name for p in pg.read_pages(cbz)]
        self.assertEqual(names, ["alt/p3.webp", "p1.jpg", "p2.png", "p10.png"])
        self.assertEqual(pg.read_pages(cbz)[1].mime, "image/jpeg")
        self.assertEqual([p.name for p in pg.select(pg.read_pages(cbz), "2-3,1")], names[:3])

    def test_write_cbz(self):
        d = tempfile.mkdtemp()
        out = os.path.join(d, "x", "y_tr.cbz")
        pg.write_cbz([("001.png", b"a"), ("002.png", b"b")], out)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(z.namelist(), ["001.png", "002.png"])
            self.assertEqual(z.getinfo("001.png").compress_type, zipfile.ZIP_STORED)


class BlocksTest(unittest.TestCase):
    def test_from_model(self):
        b = from_model({"box_2d": [100, 200, 300, 500], "kind": "balloon", "text": " Hello\nthere "}, 400, 600)
        self.assertEqual((b.box, b.kind, b.source), ((80, 60, 200, 180), "balloon", "Hello there"))
        self.assertEqual(from_model({"box_2d": [0, 0, 2000, 2000], "kind": "x", "text": "a"}, 400, 600).box,
                         (0, 0, 400, 600))  # kırpılır, bilinmeyen tür "other"
        for bad in ({"box_2d": [1, 2, 3], "text": "a"}, {"box_2d": [0, 0, 5, 5], "text": "a"},
                    {"box_2d": [0, 0, 100, 100], "text": "  "}, "metin", {"box_2d": ["a", 0, 1, 1], "text": "a"}):
            self.assertIsNone(from_model(bad, 400, 600))

    def test_parse_model_output(self):
        raw = '```json\n[{"box_2d":[0,0,100,100],"kind":"sfx","text":"BAM"},{"text":"kutusuz"}]\n```'
        self.assertEqual([b.source for b in parse_blocks(raw, (400, 600))], ["BAM"])
        self.assertEqual(parse_blocks('{"items":[{"box_2d":[0,0,100,100],"text":"a"}]}', (400, 600))[0].kind, "other")
        self.assertEqual(parse_blocks("bozuk", (400, 600)), [])
        self.assertEqual(parse_blocks("42", (400, 600)), [])


class TranslateFormatTest(unittest.TestCase):
    def test_user_and_parse(self):
        blocks = [TextBlock((0, 0, 10, 10), "balloon", "Hi!"), TextBlock((0, 0, 10, 10), "sfx", "BAM")]
        user = build_user(blocks, ["önce", "sonra"])
        self.assertIn("1. [balloon] Hi!", user)
        self.assertIn("2. [sfx] BAM", user)
        self.assertIn("Önceki sayfanın", user)
        self.assertEqual(parse_translations('{"1": "Selam \\"dostum\\"!", "3": "x"}', 2), ["Selam “dostum”!", ""])
        self.assertEqual(parse_translations('["A", "B"]', 2), ["A", "B"])
        self.assertEqual(parse_translations(None, 2), ["", ""])


class RenderTest(unittest.TestCase):
    def test_balloon_covered_and_text_drawn(self):
        blocks = [TextBlock((50, 50, 250, 200), "balloon", "Hi", "Merhaba, nasılsın? Şöyle bir ğüıöç İ"),
                  TextBlock((260, 300, 390, 380), "sfx", "BAM", "GÜM"),
                  TextBlock((10, 400, 100, 500), "balloon", "çevirisiz", "")]
        out = Image.open(io.BytesIO(render.render_page(png(), blocks)))
        self.assertEqual(out.size, (400, 600))
        inner = out.crop((55, 55, 245, 195)).convert("L").tobytes()  # "L": piksel başına bir bayt
        self.assertGreater(sum(1 for v in inner if v > 240), 0.5 * len(inner))
        self.assertLess(min(inner), 80)  # beyaz zeminde siyah yazı var
        untouched = out.crop((12, 402, 98, 498)).convert("L").tobytes()
        self.assertEqual(max(untouched), 30)  # çevirisi olmayan blok örtülmez


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.src = os.path.join(self.d, "src")
        os.makedirs(self.src)
        for i in (1, 2, 10):
            with open(os.path.join(self.src, f"sayfa{i}.png"), "wb") as f:
                f.write(png())
        self.out = os.path.join(self.d, "out")
        self.calls = []

    def detect(self, page, size):
        self.calls.append(page.name)
        return [TextBlock((40, 40, 300, 200), "balloon", f"Text of {page.name}")]

    def translate(self, blocks, prev):
        return [f"Çeviri {len(prev)}" for _ in blocks]

    def test_full_run_and_resume(self):
        r = pipeline.run(self.src, self.out, "deneme-1", detect=self.detect, translate=self.translate,
                         render=render.render_page, log=lambda *a: None)
        self.assertEqual((r["pages"], r["done"], r["skipped"], r["stopped"]), (3, 3, [], None))
        self.assertEqual(self.calls, ["sayfa1.png", "sayfa2.png", "sayfa10.png"])
        with zipfile.ZipFile(r["cbz"]) as z:
            self.assertEqual(z.namelist(), ["001.png", "002.png", "003.png"])
        with open(os.path.join(self.out, "ceviri.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["sayfalar"][0]["blocks"][0]["translation"], "Çeviri 0")
        self.assertEqual(data["sayfalar"][1]["blocks"][0]["translation"], "Çeviri 1")  # önceki sayfa bağlamı
        # ikinci çalıştırma: kayıtlı sayfalar için görsel model hiç çağrılmaz
        self.calls.clear()
        pipeline.run(self.src, self.out, "deneme-1", detect=self.detect, translate=self.translate,
                     render=render.render_page, log=lambda *a: None)
        self.assertEqual(self.calls, [])

    def test_quota_stop_keeps_progress(self):
        def detect(page, size):
            if page.name == "sayfa2.png":
                raise pipeline.QuotaStop("kota bitti")
            return self.detect(page, size)
        r = pipeline.run(self.src, self.out, "deneme-1", detect=detect, translate=self.translate,
                         render=render.render_page, log=lambda *a: None)
        self.assertEqual((r["done"], r["stopped"], r["cbz"]), (1, "kota bitti", None))  # yarım cilt CBZ olmaz
        self.assertTrue(os.path.isfile(os.path.join(self.out, "json", "001.json")))
        r2 = pipeline.run(self.src, self.out, "deneme-1", detect=self.detect, translate=self.translate,
                          render=render.render_page, log=lambda *a: None)
        self.assertEqual((r2["done"], r2["stopped"]), (3, None))
        self.assertEqual(self.calls, ["sayfa1.png", "sayfa2.png", "sayfa10.png"])  # 1. sayfa bir kez

    def test_unanswered_page_skipped(self):
        r = pipeline.run(self.src, self.out, "deneme-1", detect=lambda p, s: None, translate=self.translate,
                         render=render.render_page, log=lambda *a: None, page_spec="1-2")
        self.assertEqual((r["done"], r["skipped"], r["cbz"]), (0, [1, 2], None))

    def test_cli_dry_run(self):
        self.assertEqual(pipeline.main([self.src, "--slug", "deneme-1", "--dry-run", "--pages", "1-2"]), 0)


if __name__ == "__main__":
    unittest.main()
