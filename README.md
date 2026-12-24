<p align="center"><img src=".github/logo.svg" width="96" height="96" alt=""></p>

<h1 align="center">eptran</h1>

İngilizce epub/pdf dosyalarını Türkçeye çeviren, çok modelli (Groq + Gemini)
bir GitHub Actions + Vercel aracı.

## Nasıl Çalışır?

1. Kitabı web arayüzünden yüklersin.
2. Sunucu, `main`'e hiç dokunmadan `main`'in ucundan `queue/<kitap-adı>`
   adında yeni bir dal açar ve dosyayı oraya commit'ler.
3. Bu dal, kitaba özel bir dal olan `book/<kitap-adı>`'na dönüşür; tüm
   çeviri süreci SADECE bu dalda ilerler, `main` süreç boyunca hiç
   etkilenmez.
4. Groq (qwen3.8-27b) her bölümü ~1.000 kelimelik parçalar hâlinde çevirir.
   İsteğe bağlı ikinci geçiş (gözden geçirme) çeviriyi kaynakla karşılaştırıp
   yalnızca somut hataları (ters anlam, atlanmış ya da uydurma cümle, karışan
   kişi) düzeltme çiftleri olarak bildirir; kod yalnızca çeviride tek bir yerde
   bulduğu cümleyi değiştirir (bkz. "Çeviri ayarları").
5. Kitap tamamlanınca Gemini tüm kitabı tarayıp bir kalite kontrol
   raporu (`qa_report.md`) çıkarır; Groq bu rapordaki maddeleri otomatik
   düzeltmeye çalışır.
6. Bölümler epub olarak ciltlenir ve `book/<kitap-adı>` dalından `main`'e
   **tek bir pull request** açılır — sen onaylayıp merge edene kadar
   `main` değişmez.
7. Arayüzden ilerlemeyi takip edebilir, tamamlanınca indirebilirsin.

## Mimari Notlar

- **`main` hiçbir zaman otomasyon tarafından doğrudan değiştirilmez.**
  İstersen `main` için branch protection/ruleset kurabilirsin (PR
  zorunluluğu, zorunlu status check vb.) — otomasyon akışı buna göre
  tasarlandı, hiçbir adımı bundan etkilenmez.
- Yükleme, tarayıcıya kalıcı bir GitHub kimlik bilgisi vermez. Sunucu
  (Vercel fonksiyonu) kitap başına, sadece bu repoya ve sadece
  Contents+Actions iznine sahip, ~1 saat sonra kendiliğinden geçersiz
  olan bir GitHub App kurulum token'ı üretir; dosyanın kendisi
  tarayıcıdan doğrudan GitHub'a bu token'la yüklenir (Vercel'in
  fonksiyon başına istek boyutu sınırına takılmamak için).
- Aynı anda yalnızca bir kitap çevrilir, ama kitaplar **sıraya
  eklenebilir**: çevrilen bir kitap (`book/*`) ya da önde bekleyen bir kitap
  varsa yeni yükleme reddedilmez; dosya `queue/<kitap-adı>` dalında bekler
  (arayüzde "sıra" kartında görünür, düğme "Sıraya Ekle" olur, en fazla 10
  kitap). Öndeki kitabın çevirisi ve review'u bitince (`review.yml`)
  sıradaki en eski kitap otomatik başlar — QA denetimi, ciltleme ve PR'ın merge
  edilmesi beklenmez, inceleme sonra yapılır (`scripts/start_next_queue.py`).
  PR kapanınca (`delete-merged-book-branch.yml`) dal silinir; PR açılınca ve
  `translate.yml`'in cron'u da kaçan tetiklemeleri aynı script'le telafi eder.
- `main`'e giden PR, `pr_check.py` (İngilizce kalıntı taraması + Gemini
  raporu özeti) tarafından kontrol edilir; bunu zorunlu bir status
  check olarak ayarlamak istersen workflow adı **"Kitap Bütünlük
  Kontrolü"**.

## Üç Repo, Tek Akış

| Repo | Rolü |
|---|---|
| **eptran** (bu repo) | Actions ve secret'lar burada kalır. `book/<slug>` dalında çalışma durumu durur: asıl `status.json`, `memory.json`, İngilizce kaynak parçalar. |
| [eptran-library](https://github.com/dpentx/eptran-library) | Biten çevirilerin halka açık deposu (yalnız Türkçe metin). Süren kitap `staging/<slug>` dalında, onaylanan `main`'de; epub git'te değil Release'te. |
| [eptran-web](https://github.com/dpentx/eptran-web) | Okuyucu sitesi (Astro + Turso). Metni bot'tan ya da library'den alır; okuyucu önerilerini toplar. |

```
book/<slug> (eptran) ──git_push()──► staging/<slug> (library)   [LIBRARY_SYNC=1]
        │ PR merge                         │ library-promote.yml
        │                                  ▼
        │                          main (library) + Release yayımlanır
        └─ library-promote.yml (ingest işi, promote'tan sonra) ──► eptran-web  (POST /api/ingest)

okuyucu önerisi ──► eptran-web ──apply-suggestions.yml (6 saatte bir)──► library'de düzeltme PR'ı
                                                           │ PR merge
                                                           ▼
                                   eptran-web  POST /api/ingest-library (bölüm yeniden okunur)
```

- **Senkron (`LIBRARY_SYNC`):** Repo değişkeni `LIBRARY_SYNC=1` ise `git_push()`
  önce library'ye, sonra eptran'a yazar (`scripts/lib/library_sync.py`). Sadece
  EKLER/GÜNCELLER, asla silmez ve sadece `book/*` dallarında çalışır. İngilizce
  kaynak parçalar library'ye girmez. Review, QA, convert, pr-check ve web-ingest
  job'ları başlarında `scripts/library_pull.py` ile bölümleri library'den çeker.
  Değişken tanımsızsa her şey eskisi gibi çalışır. **Açık (çevrilen) kitap yokken
  aç**; yarım kalmış bir kitabın bölümleri eptran'da kalır.
- **Yayın biçimi:** Library'de `staging/*` çalışma biçimini (`# <orijinal başlık>`,
  çevrilmiş başlık, gövde), `main` yayın biçimini (ilk satır başlık, boş satır,
  gövde) tutar. Dönüşüm `scripts/lib/chapter_format.py`'dedir; promote sırasında
  uygulanır.
- **Merge sonrası:** tek workflow, iki sıralı iş: `library-promote.yml` önce
  staging'i library `main`'ine alır (yayın biçimi, Release yayımlanır, staging silinir;
  tekrar çalıştırmak zararsız), SONRA kitabı siteye gönderir (metni library `main`'inden
  okur). Eskiden ikisi ayrı workflow'du ve aynı anda çalışıp staging dalı üzerinde yarışıyordu.
- **Ciltleme sırası:** `convert.yml` önce epub'ı üretir, sonra library'ye yayımlar
  (staging + draft Release), PR'ı EN SON açar; PR gövdesi yayın sonucunu gösterir. Zorunlu
  kontrol (`pr_check.py`) library'de kitabın index girdisi yoksa kırmızıdır: yayın başarısız
  olmuş bir kitap merge edilip library'ye girmeden kalmasın.
- **Okuyucu önerileri:** `apply-suggestions.yml` bekleyen önerileri
  (`GET /api/suggestions`) çeker, library'de bölüm başına düzeltme PR'ı açar ve
  durumu siteye (`PATCH /api/suggestions`) bildirir. Link, HTML, başlığa dokunan
  ya da belirsiz öneriler otomatik uygulanmaz. Library'ye hiçbir şey doğrudan
  girmez; her düzeltme insan onayı ister.
- **Gizli bilgiler:** Aynı GitHub App hem eptran hem library için kullanılır;
  siteye giden istekler `WEB_INGEST_URL` / `WEB_INGEST_SECRET` ile yapılır.

## Dosya Yapısı

```
eptran/
├── index.html                  # Web arayüzü (yükleme + ilerleme takibi)
├── api/
│   ├── upload.js                 # Yükleme: queue/<kitap> dalı açar, geçici
│   │                              # App token üretir; sistem boşsa workflow'u
│   │                              # tetikler, doluysa kitabı sıraya alır
│   └── status.js                 # Aktif kitabın (book/*) durumu + sıra listesi
├── scripts/
│   ├── translate.py               # Ana çeviri döngüsü (bölüm bölüm)
│   ├── queue_worker.py            # Bir sonraki parçayı işleyip kendini tetikler
│   ├── start_next_queue.py        # Sıradaki (queue/*) kitabı başlatır
│   ├── review.py                  # İkinci geçiş: İngilizce kalıntı/tutarlılık
│   ├── qa_audit.py                # Gemini ile tüm kitabı tarayıp qa_report.md üretir
│   ├── apply_qa_fixes.py          # qa_report.md'deki maddeleri Groq'la düzeltir
│   ├── series_suggest.py          # Karakter/terim sözlüğü için otomatik öneri
│   ├── pr_check.py                # main'e giden PR'ı kontrol eder ("Kitap
│   │                               # Bütünlük Kontrolü" — zorunlu status check)
│   ├── convert.py                 # Bölümleri epub'a ciltler, PR açar
│   ├── library_pull.py            # Job başında library'den bölümleri çeker (LIBRARY_SYNC=1)
│   ├── library_promote.py         # Merge sonrası staging → library main, Release yayımlar
│   ├── publish_library.py         # Ciltlenmiş epub'ı library Release'ine (draft) yükler
│   ├── web_ingest_book.py         # Merge sonrası kitabı eptran-web'e gönderir
│   ├── apply_suggestions.py       # Okuyucu önerilerini library'de düzeltme PR'ına çevirir
│   ├── backfill_ingest.py         # Eski kitapları siteye yeniden gönderir (elle)
│   └── lib/
│       ├── groq_client.py           # Groq API istemcisi (key rotasyonu, retry)
│       ├── gemini_client.py         # Gemini API istemcisi
│       ├── git_utils.py             # Kitap dalı açma, status.json, push
│       ├── review_fix.py            # review.py'nin whitelist + düzeltme mantığı
│       ├── english_detector.py      # Sözlük destekli İngilizce kalıntı tespiti
│       ├── series.py                # Kitaba özel karakter/terim sözlüğü (series/*.json)
│       ├── memory.py                # Çeviri sırasında öğrenilen isim/terim hafızası
│       ├── dictionary.py            # Öğrenilen kelimeler (dictionary/learned_words.json)
│       ├── ner.py                   # Kaynak metinden isim/terim çıkarımı (çeviri öncesi)
│       ├── boilerplate.py           # Tekrar eden şablon metinleri tanıma
│       ├── unicode_cleaner.py       # Model çıktısındaki bozuk karakterleri temizleme
│       └── pitfalls.py              # common_pitfalls.json'ı sistem prompt'una ekler
├── .github/workflows/
│   ├── translate.yml              # Yükleme sonrası ana çeviri workflow'u
│   ├── queue-worker.yml           # Bölüm/parça bazlı devam workflow'u
│   ├── review.yml                 # İkinci geçiş workflow'u
│   ├── qa.yml                     # Gemini denetimi + Qwen düzeltme workflow'u
│   ├── pr-check.yml               # "Kitap Bütünlük Kontrolü"
│   ├── convert.yml                # Ciltleme + PR açma workflow'u
│   ├── library-promote.yml        # book/* PR'ı merge olunca library'ye alır
│   ├── apply-suggestions.yml      # Okuyucu önerileri → library PR'ı (6 saatte bir)
│   └── web-purge.yml              # Siteden kitap siler (elle tetiklenir)
├── series/
│   └── <seri-adı>.json            # Kitaba/seriye özel karakter+terim sözlüğü
├── dictionary/
│   └── learned_words.json         # Kitaplar arası öğrenilen kelime hafızası
├── common_pitfalls.json         # Kitap bağımsız, tekrar eden çeviri hataları
├── known_proper_nouns.json      # Kitap bağımsız, İngilizce kalması gereken gerçek isimler
├── status.json                  # main'deki son tamamlanan kitabın durumu
├── requirements.txt
└── vercel.json
```



### 1. Repoyu Fork'la

Sağ üstten **Fork** butonuna bas.

### 2. GitHub Actions'ı Etkinleştir

Fork'ladıktan sonra **Actions** sekmesine gidip etkinleştir.

### 3. Bir GitHub App Oluştur

Otomasyon, kalıcı bir kişisel token yerine bir GitHub App üzerinden
çalışır (hem GitHub Actions hem Vercel tarafında).

[github.com/settings/apps/new](https://github.com/settings/apps/new)
adresinden:
- **Repository permissions:** `Contents` (Read and Write), `Pull
  requests` (Read and Write), `Actions` (Read and Write)
- Oluşturduktan sonra **App ID**'yi not al, bir **private key** üret ve
  indir (`.pem` dosyası)
- App'i fork'ladığın repoya kur (Install App)

### 4. GitHub Actions Secret'larını Ekle

Repo → **Settings → Secrets and variables → Actions**:

| İsim | Açıklama |
|---|---|
| `APP_ID` | 3. adımdaki App ID |
| `APP_PRIVATE_KEY` | İndirdiğin `.pem` dosyasının tam içeriği |
| `GROQ_API_KEY_1..8` | Groq API key'leri (bkz. aşağıdaki not; iş akışları 1..6'yı aktarır) — tek key de yeterli, o zaman sadece `GROQ_API_KEY` kullan |
| `GEMINI_API_KEY`, `GEMINI_API_KEY_2`, `GEMINI_API_KEY_3` | Gemini API key'leri (birden fazlası isteğe bağlı, rate limit rotasyonu için) |

> **Not — birden fazla Groq/Gemini key'i:** Rotasyonun gerçekten işe
> yaraması için her key'in **ayrı bir hesaptan** gelmesi gerekir.
> Groq'un (ve çoğu sağlayıcının) rate limit'leri hesap/organizasyon
> başınadır — aynı hesaptan üretilmiş birden fazla key toplam
> kapasiteyi ARTIRMAZ, hepsi aynı havuzu paylaşır.

Ayrıca **Settings → Secrets and variables → Actions → Variables**
kısmına `GEMINI_MODEL` (örn. güncel bir Gemini model adı) eklemen
gerekir. Biten bölümlerin eptran-library'ye yazılmasını istiyorsan
aynı yere `LIBRARY_SYNC=1` ekle (açık kitap yokken; ayrıntı için
"Üç Repo, Tek Akış"). Okuyucu sitesi için `WEB_INGEST_URL` ve
`WEB_INGEST_SECRET` secret'ları gerekir. Telefon bildirimleri için `NTFY_TOPIC`
secret'ı (bkz. "Bakım ve Ek Araçlar"). Gözden geçirme ayarları için
"Çeviri ayarları"na bak.

### 5. Vercel'e Deploy Et

[vercel.com](https://vercel.com) üzerinden repoyu import et ve şu ortam
değişkenlerini gir:

| Değişken | Açıklama |
|---|---|
| `GH_PAT` | Sunucu tarafı işlemler (dal açma, workflow tetikleme) için bir GitHub token — repo'ya `Contents` + `Actions` yazma izni yeterli |
| `GH_REPO` | `kullaniciadi/eptran` formatında fork'un adı |
| `GH_BRANCH` | Ana dal adı (genellikle `main`) |
| `APP_ID` | 3. adımdaki App ID — GitHub Actions'takiyle AYNI değer |
| `APP_PRIVATE_KEY` | 3. adımdaki private key — GitHub Actions'takiyle AYNI değer |

## Bakım ve Ek Araçlar

| İş akışı | Ne yapar |
|---|---|
| `retranslate.yml` | **Kısmi yeniden çeviri:** yayımlı bir cildin seçilen bölümlerini (`3,5,12-14` ya da `oneriler:3` = en çok okuyucu önerisi alan 3 bölüm; en fazla 6) kaynaktan yeniden çevirir ve library'ye `yeniden/<slug>-…` PR'ı açar. Bağlam: cildin `hafiza.json`'u + seri dosyası. PR birleşince `apply-suggestions.yml` siteyi yeniden okutur, Release epub'ını yerinde günceller ve dalı siler. |
| `volume-context.yml` | Yayımlı ciltler için `ozet.json` (Gemini özeti) ve `hafiza.json` (çeviri hafızası) üretir. Yeni cilt başlarken bir önceki cildin özeti ve adları bağlam olarak verilir (`scripts/lib/previous_volume.py`). Yeni ciltlerde `convert.yml` bunu kendisi yapar. Her gün 11:41'de (TSİ) özeti eksik ciltler için kendiliğinden çalışır (`missing`): Gemini kotası dolduğu gün üretilemeyen özetler ertesi gün tamamlanır. |
| `health.yml` | Her pazartesi: library ↔ Release ↔ dallar ↔ site tutarlılığı (eksik epub, öksüz Release/dal, ilerlemeyen kitap, sitede eksik bölüm...). Hiçbir şeyi değiştirmez; rapor iş özetinde, sorun varsa bildirim. |
| `notify-failures.yml` | Ana hattaki bir iş akışı hata verirse bildirim. |
| `library-normalize.yml` | Yayımlı metinleri bugünkü yayın kurallarına getirir: Türkçe tipografi, ön/arka sayfa başlıkları, çok parçalı bölüm başlıkları. Varsayılan kuru çalıştırma; `apply` ile library'de `yeniden/` PR'ı açar (birleşince site ve epub kendiliğinden güncellenir). |

**Bildirimler (ntfy):** `NTFY_TOPIC` secret'ına tahmin edilemez bir konu adı yaz, telefondaki
ntfy uygulamasında aynı konuya abone ol. Kitap bitince (tamamlanma PR'ı), öneri/yeniden çeviri
PR'ı açılınca, bir iş akışı hata verince ve sağlık raporunda sorun olunca bildirim gelir.
Kendi sunucun varsa `NTFY_URL` değişkeni. Secret yoksa hiçbir şey gönderilmez.

**Çok parçalı bölümler:** kaynak başlık "(Part Two)" taşıyorsa Türkçesi kodla "(İkinci Kısım)" yapılır
ve sonraki parçalar ilk parçanın Türkçe başlığını kullanır (kitabın hafızasında `alt_basliklar`;
`lib/chapter_titles.fix_part_marker`). Epub yerinde güncellenirken (`lib/epub_patch.py`) içindekiler
listesi de değişir.

**Seri dosyası (`series/<seri>.json`):** karakter/terim sözlüğünün yanında `kisa_ad` (epub seri
adı) ve `hitap` tablosu (kim kime sen/siz der) tutar; hitap satırları yalnızca iki ad da o
parçada geçiyorsa prompta girer ve QA / tutarlılık raporu bunlara göre denetler. Kitap dalında
çalışan iş akışları seri dosyasını da kod gibi **main'den** okur (`EPTRAN_SERIES_DIR`): sözlükte
yapılan bir düzeltme yarıda kalmış ciltlere bir sonraki parçada ulaşır.

**İstek bağlamı parça başına süzülür:** modele yalnızca çevrilen parçada geçen karakter/terim
karşılıkları, o parçadaki adları anan seri notları ve korunacak adlar gider. "Çevirme, olduğu
gibi bırak" listesine yalnızca gerçek özel adlar girer; sözlükte Türkçe karşılığı olan unvan ve
terimler ("Empress", "Consort", "Crystal Pavilion"...) girmez (`lib/ner.protected_names`).

**Tipografi:** metinler okunurken (`lib/chapter_format.parse_chapter`) Türkçe tipografiye
çevrilir: “ ” ‘ ’, …, —. Epub'larda sahne ayraçları ortalanır, seri bilgisi (Calibre + EPUB3)
yazılır, çevirmen `eptran` olarak eklenir.

## Manga (iskelet)

`manga/`: romanlardaki akışın manga karşılığının ilk iskeleti. Bir cildin sayfalarını (CBZ ya da
görsel klasörü) alır. Önce yazıları Gemini'nin görsel modeliyle bulur, sonra seri sözlüğüyle
Groq'ta çevirir ve sayfaya dizip yeni bir CBZ üretir. Kaldığı yerden devam eder (kota). Henüz
bir iş akışına bağlı değil ve yayın adımı yok: çevrilmiş sayfalar özgün çizimi içerdiğinden,
nerede tutulacağı ayrıca karara bağlanacak. Ayrıntı ve sıradaki adımlar: `manga/README.md`.
Testleri `Tests` iş akışında çalışır.

## Çeviri ayarları

Repo değişkenleri (**Settings → Secrets and variables → Actions → Variables**):

| Değişken | Ne yapar |
|---|---|
| `REFINE` | Parça başına gözden geçirme. Boş: açık, düzeltmeleri uygular. `0`: kapalı. `dry`: önerileri yalnızca iş akışı loguna yazar, uygulamaz (yeni bir gözden geçirme modelini denemek için). |
| `REVIEW_MODEL` | Gözden geçirme modeli. Boş: çeviri modeli (qwen). Örn. `openai/gpt-oss-120b`: Groq'ta paylar model başına olduğu için çevirinin günlük payından yemez. |

Maliyet (knh-3 ölçümü, kelime başına token): çeviri ~6,7; çeviri modeliyle gözden geçirme ~4,9.
Bölüm başındaki yeni ad taraması sözlükte olmayan büyük harfli sözcükleri LLM'siz bulur; aday
yoksa istek atmaz, varsa yalnızca adayların geçtiği cümleleri gönderir (bölüm başına ~500 token,
eskiden ~6.300).

## Limitler

Groq'un güncel rate limit'lerini kendi hesabından doğrula:
[console.groq.com/settings/limits](https://console.groq.com/settings/limits)
(model, plan tipine göre değişir — ücretsiz planda dakikalık token
tavanı düşük olabilir, çok bölümlü kitaplarda çeviri birden fazla
çalıştırmaya yayılabilir).

## Çıktı Formatı

Çeviri tamamlanınca `output/<kitap-adı>/<kitap-adı>_tr.epub` olarak
üretilir. Bölümler ayrıca `output/<kitap-adı>/001_<kitap-adı>.txt`
şeklinde de mevcuttur. `LIBRARY_SYNC=1` iken bölüm txt'leri ve ciltlenmiş epub
eptran'a commit'lenmez: txt'ler eptran-library'de, epub library Release'indedir.

## Bilinen İstisna Listeleri

- `common_pitfalls.json` — kitap bağımsız, tekrar eden genel çeviri
  hataları (yanlış kelime seçimleri vb.)
- `known_proper_nouns.json` — kitap bağımsız, gerçek dünyaya ait ve
  İngilizce bırakılması gereken özel isimler (bir çevirmen notunda
  anılan gerçek bir eser adı gibi)

Her ikisi de elle güncellenir — yeni bir örüntü/isim keşfedilince
ilgili dosyaya bir satır eklemek yeterli, kod değişikliği gerekmez.

---

*Groq (qwen3.8-27b) · Gemini · GitHub Actions · Vercel*
