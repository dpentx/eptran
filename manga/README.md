# eptran manga hattı (iskelet)

Romanlardaki eptran akışının manga karşılığının **ilk iskeleti**: bir cildin sayfalarını (CBZ ya
da görsel klasörü) alır, sayfadaki bütün yazıları (balonlar, anlatım kutuları, ses efektleri,
tabelalar) bulur, Türkçeye çevirir ve sayfaya dizip yeni bir CBZ üretir. Henüz bir iş akışına
bağlı değil; elle çalıştırılır.

```
pip install -r requirements.txt
python manga/pipeline.py cilt.cbz --slug ornek-1 --series kusuriya --pages 1-5
python manga/pipeline.py cilt.cbz --slug ornek-1 --dry-run      # ağa çıkmadan sayfa sayısı
python -m unittest discover -s manga/tests                       # testler (ağsız)
```

Ortam: `GEMINI_API_KEY` (`_2`, `_3`… ve `GEMINI_MODEL`, eptran'daki gibi) yazıları bulmak için,
`GROQ_API_KEY_1..4` çeviri için. `MANGA_FONT` ile yazı tipi seçilebilir. Seçilmezse Türkçe
harfleri olan bir sistem yazı tipi (DejaVu Sans Bold), o da yoksa Pillow'un varsayılanı kullanılır.

## Akış

| adım | modül | ne yapar |
|---|---|---|
| sayfalar | `mangalib/pages.py` | CBZ/ZIP/klasör → doğal sıralı sayfalar (`p2` < `p10`; `__MACOSX`, gizli ve görsel olmayan dosyalar atlanır) |
| yazıları bul | `mangalib/vision.py` | Gemini'ye sayfa görseli: her yazı için kutu (0-1000 normalize), tür, özgün metin; okuma sırasıyla (sağdan sola) |
| çevir | `mangalib/translate.py` | sayfanın bütün yazıları tek istekte, önceki sayfanın son satırlarıyla (Groq). Sözlük romanlardakiyle aynı `series/<seri>.json`, yalnızca sayfada geçenler gider |
| diz | `mangalib/layout.py`, `mangalib/render.py` | metni kutuya sığan en büyük boyda satırlara böler; balonun üstünü beyazla örter, ortalar; SFX/tabelada yarı saydam zemin + kenarlı yazı |
| çıktı | `pipeline.py` | `json/NNN.json` (kayıt noktası), `pages/NNN.png`, `ceviri.json`, `<slug>_tr.cbz` |

**Kaldığı yerden devam:** Gemini'nin ücretsiz kotası anahtar başına günde ~20 istek, bir cilt ise
150-200 sayfa. Bu yüzden her sayfanın sonucu `json/NNN.json`'a yazılır ve yeniden çalıştırınca o
sayfalar için model çağrılmaz. Kota bitince çalıştırma o ana kadarki işi kaydedip durur. CBZ
yalnızca seçilen sayfaların hepsi hazırsa yazılır, yarım cilt üretilmez.

## Henüz yok (sıradaki adımlar)

1. **Temizleme (inpainting):** şimdilik özgün yazının üstü beyaz kutuyla örtülüyor. Balon dışındaki
   yazılarda (SFX, tabela) çizimi bozmadan temizlemek için bir inpainting modeli gerekir.
2. **Balon biçimine göre dizgi:** metin, kutunun içine dikdörtgen olarak diziliyor. Oval balonda
   satır genişliği yukarıdan aşağı değişmeli. Dikey yazılar ve eğik SFX için ayrı bir yol gerekir.
3. **Yerel tespit/OCR seçeneği:** kota sorununu kökten çözmek için Gemini yerine yerel bir yazı
   tespit + OCR modeli (Actions'ta CPU'da çalışabilir, kurulumu ağır).
4. **İş akışı ve yayın:** `queue/` → `book/` benzeri bir dal akışı, okur düzeltmeleri (sitedeki öneri
   sistemi bloklara bağlanabilir: `json/NNN.json` metin tabanlı).
5. **Telif:** çevrilmiş sayfalar özgün çizimi içerir. Halka açık bir repoya ya da Release'e
   koymak, romanlardaki Türkçe metinden çok daha açık bir dağıtımdır (`DATA_SOURCES.md`).
   Çıktının nerede tutulacağı karara bağlanmadan bir yayın adımı eklenmedi; şimdilik yalnızca
   yerel `manga-out/` klasörü var (git'e girmez).
