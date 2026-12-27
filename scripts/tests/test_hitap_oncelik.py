"""Hitap tavanı (MAX_HITAP_LINES) aşılınca aynı paragrafta birlikte geçen çiftler öne alınır.

Eskiden tavan dosya sırasıyla doluyordu: tablonun başındaki satırlar, iki adın parçanın farklı
yerlerinde geçmesiyle bile yer kapıyor, gerçekten konuşan çiftin satırı düşüyordu.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from lib import memory as mem  # noqa: E402


def _rows(n):
    return [{"kim": f"Kisi{i}", "kime": "Maomao", "bicim": "sen"} for i in range(n)]


class HitapOncelikTest(unittest.TestCase):
    def test_tavan_asilinca_konusan_cift_secilir(self):
        rows = _rows(mem.MAX_HITAP_LINES) + [{"kim": "Lahan", "kime": "Jinshi", "bicim": "siz"}]
        text = "\n\n".join([f"Kisi{i} walked by." for i in range(mem.MAX_HITAP_LINES)]
                           + ["Maomao waited.", "Lahan bowed to Jinshi."])
        lines = mem.hitap_lines({"hitap": rows}, text)
        self.assertEqual(len(lines), mem.MAX_HITAP_LINES)
        self.assertIn("Lahan → Jinshi: siz", lines)
        # Eşitlikte dosya sırası: aynı paragrafta geçmeyenlerden en sondaki düşer.
        self.assertNotIn(f"Kisi{mem.MAX_HITAP_LINES - 1} → Maomao: sen", lines)

    def test_secilenler_dosya_sirasiyla_yazilir(self):
        rows = _rows(mem.MAX_HITAP_LINES) + [{"kim": "Lahan", "kime": "Jinshi", "bicim": "siz"}]
        text = "\n\n".join([f"Kisi{i} walked by." for i in range(mem.MAX_HITAP_LINES)]
                           + ["Maomao waited.", "Lahan bowed to Jinshi."])
        lines = mem.hitap_lines({"hitap": rows}, text)
        self.assertEqual(lines[0], "Kisi0 → Maomao: sen")
        self.assertEqual(lines[-1], "Lahan → Jinshi: siz")

    def test_tavan_asilmazsa_degisiklik_yok(self):
        rows = _rows(3)
        text = "Kisi0, Kisi1 and Kisi2 looked at Maomao."
        self.assertEqual(mem.hitap_lines({"hitap": rows}, text),
                         ["Kisi0 → Maomao: sen", "Kisi1 → Maomao: sen", "Kisi2 → Maomao: sen"])

    def test_ingilizce_adla_eslesir(self):
        rows = _rows(mem.MAX_HITAP_LINES) + [
            {"kim": "Go Bilgesi", "kime": "Jinshi", "bicim": "siz", "kim_en": "Go Sage"}]
        text = "\n\n".join([f"Kisi{i} walked by." for i in range(mem.MAX_HITAP_LINES)]
                           + ["Maomao waited.", "The Go Sage looked at Jinshi."])
        self.assertIn("Go Bilgesi → Jinshi: siz", mem.hitap_lines({"hitap": rows}, text))

    def test_metin_yoksa_ilk_satirlar(self):
        rows = _rows(mem.MAX_HITAP_LINES + 3)
        self.assertEqual(len(mem.hitap_lines({"hitap": rows})), mem.MAX_HITAP_LINES)


if __name__ == "__main__":
    unittest.main()
