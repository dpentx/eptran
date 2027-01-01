# eval — çeviri kalitesini ölçme

Amaç: prompt, model, QA kuralı ya da few-shot değiştirdiğinde çevirinin
gerçekten iyileşip iyileşmediğini "galiba" yerine sayıyla görmek.

```
eval/
├── gold/            # lisansı temiz kaynak+referans çiftleri (public, JSONL); ozgun-sahneler.jsonl
├── private/         # kendi testin için telifli veri (git'e GİRMEZ)
├── results/         # koşu çıktıları (git'e girmez; workflow artifact yükler)
├── baseline.json    # (isteğe bağlı) beğendiğin bir sonucun kopyası
├── run_eval.py      # altın seti hattan geçirip puanlar
├── add_pair.py      # çift ekle / listele / few-shot'a kopyala
└── golden_pool.py   # okuyucu önerilerinden gelen aday havuzunu listele / çifti common_pitfalls.json'a taşı
```

## Akış

1. **Veri topla** — `DATA_SOURCES.md`'deki kaynak ve lisans kurallarına uy.
   Paragraf düzeyinde (20–2500 karakter) çiftler; farklı türlerden karışık
   (diyalog, anlatım, deyim, olumsuzlama, özel isim) olsun. Hedef: 30–50 çift.
2. **Ekle:**
   ```
   python eval/add_pair.py add --id gutenberg-pp-001 \
     --source @kaynak.txt --reference @ceviri.txt \
     --origin "Pride and Prejudice, Böl. 1" --license public-domain \
     --source-url https://www.gutenberg.org/ebooks/1342 --translator "Ad (öl. 19xx)"
   python eval/add_pair.py list
   ```
3. **Sına (API'siz):** `python eval/run_eval.py --dry-run` — veri ve puanlama
   çalışıyor mu (referans kendisiyle karşılaştırılır, chrF = 100 çıkmalı).
4. **Baseline al:** Actions → "Eval (altın set)" → Run workflow (dal: main).
   Beğendiğin sonucu `eval/baseline.json` olarak kopyalayıp commit'le.
5. **Değişikliği ölç:** değişikliği bir dalda yap, workflow'u O dalı seçerek
   çalıştır — özet, baseline'a göre farkı gösterir. Few-shot etkisi için aynı
   dalda `fewshot` kutusunu açıp kapatarak iki koşu yap.

Groq kotası çeviriyle ortak olduğu için workflow aktif kitap (`book/*`) ya da
bekleyen yükleme (`queue/*`) varken çalışmaz (`force` ile aşılabilir).

## Metrikler

| metrik | anlamı |
|---|---|
| `chrF` | karakter n-gram benzerliği (0–100, yüksek iyi) |
| `kalip` | 1000 kelimede İngilizceden birebir geçen kalıp ("tarafından", "… bir şekilde", "görünüşe göre"…; `scripts/lib/style_metrics.py`) |
| `repeat_gap` | yakın mesafeli kelime tekrarı, referansa göre fark (0'a yakın iyi; "var" tekrarı sorununu yakalar) |
| `en_residue` | çevrilmemiş İngilizce kalıntı oranı |
| `len_ratio` | çeviri/referans uzunluğu (çok düşük = içerik atlama şüphesi) |

Sınırlar (dürüst olalım): chrF tek bir referansa bakar; iyi ama farklı bir
çeviriyi cezalandırabilir. 30'dan az çiftte farklar gürültüdür. Anlam kayması
(olumsuzlamanın tersine dönmesi gibi) bu sayılarla yakalanmaz — onu
Gemini QA denetimi yakalıyor. Sonraki adım olarak LLM-hakem ya da COMET
eklenebilir; önce veri lazım.

## Özgün sahneler ve ilk ölçümler

`gold/ozgun-sahneler.jsonl`: hafif roman üslubunda, bu set için yazılmış 10 kısa sahne (kaynağı da Türkçesi de
özgün, CC0). Kaynaklarda modelin takıldığı yapılar bilerek sık: "by"lı edilgen, "-ly", "have", "if", olumsuzlama.

| Aralık 2026, ilk 4 sahne | chrF | kalıp / 1000 | tarafından / şekilde / görünüşe göre |
|---|---|---|---|
| istemde "kalıpları kopyalama" kuralı | 59,2 | 19,7 | 8 / 4 / 3 |
| kural yerine iki örnek çeviri | 60,6 | 17,5 | 7 / 3 / 3 |

Fark gürültü düzeyinde: bu modelde üslup, isteme yazılan kural ya da örnekle düzelmiyor. Kural kaldırıldı,
örnek eklenmedi (ikisi de her istekte token). Tek sözcüklük anlam tuzakları ise işe yarıyor görünüyor:
"nervously" (sinirli) ve "if anyone" (kimse sorarsa) ilk koşuda yanlıştı, `common_pitfalls.json`'a kayıtları
eklenince ikincide doğru çıktı; "shook her head"i kod düzeltti (`lib/auto_fixes.py`).

### Kalıplı cümleleri sonradan düzeltmek (Aralık 2026)

İstem işe yaramayınca iki yol denendi. Karşılaştırma: düzeltilen cümlenin, elle düzeltilmiş ciltteki en yakın
cümleye benzerliği (chrF), düzeltmeden önce → sonra.

| yol | cümle | chrF | maliyet |
|---|---|---|---|
| kod: "sakin bir şekilde" → "sakince" (beş cilt) | 93 | 52,6 → 57,4 | 0 token |
| kod: "görünüşe göre" → "anlaşılan" (beş cilt) | 128 | 46,0 → 50,2 | 0 token |
| model: yalnızca kalıplı cümleler yeniden yazdırılır (knh-12) | 60/134 | 49,1 → 49,0 | 31 istek, 19 bin token |

Kod yolu hatta girdi (`lib/auto_fixes.py`). Model yolu bu set için yazılmış 75 cümlede iyi görünüyordu (62 düzgün
düzeltme), gerçek ciltte ise öneriler ya aynı cümleydi ya da denetimden geçmedi ("netçe", "parlakça" gibi
olmayan zarflar, kaybolan nesne, değişen zaman); geçenler de metni elle düzeltilmiş hâline yaklaştırmadı. Hatta
alınmadı. "… tarafından" ve "-e sahip" için hâlâ iyi bir yol yok.

## Gözden geçirme ölçümü (Ocak 2027)

`review_bench.py` + `review-bench.yml`: gözden geçirme adımının (`translate.refine_translation`) düşünme
düzeylerine (none/low/medium) göre kaç hata yakaladığını ve kaça mal olduğunu ölçer. Eczacı serisi bunun
için uygun değil: sözlük, tuzaklar ve hitap tablosu o ciltlerin düzeltilmiş hâlinden çıktı. Ölçüm bu iş
için yazılmış küçük, özgün bir kitapla yapılır: `review/fenerci/` (4 bölüm, ~3.200 kelime, CC0).

1. `translate` aşaması kitabı hattın `translate_chapter`'ıyla çevirir (artifact). Çıktı `tr_ham/` olarak eklenir.
2. Aynı çevirinin bir kopyasına bilinen hatalar konur (`tr_tohumlu/`; anahtar `tohum.json`): ters dönmüş
   olumsuzlama, atlanmış ve uydurma cümle, karışan kişi, değişen sayı.
3. `review` aşaması her küme × bölüm × düzey için üretimdekiyle aynı istemi gönderir. Sonuç `sonuc.jsonl`
   (yanıt, öneriler, token, düşünme, boşa giden, süre, 413) ve `ozet.md`. Önerinin doğru olup olmadığına
   insan bakar; araç yalnızca tohumlu cümleye dokunup dokunmadığını işaretler.

## Few-shot

`fewshot.json` boşken hiçbir şey değişmez. İyi bir çifti eklemek için:
`python eval/add_pair.py fewshot <id>` (her yanı ≤600 karakter). Prompt'a en
fazla 3 örnek / 1200 karakter girer (Groq free TPM tavanı ~8000 yüzünden).
`EPTRAN_FEWSHOT=0` ile kapatılır. Üretimde açmadan önce eval'de baseline'dan
iyi çıktığını gör; few-shot review/refine çağrılarının prompt'una da girer,
bu yüzden büyük chunk'larda 413 riskini de gözle.
