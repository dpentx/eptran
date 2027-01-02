# AGENTS.md — eptran'da çalışan yapay zekâ ajanları için notlar

Bu dosya, repoda araçla (GitHub MCP, sandbox) çalışan ajanlar içindir. Kısa tut,
yeni bir dersi bulunca buraya ekle.

## 1. ÖNCE BUNU OKU: geçmiş 2 Ocak 2027'de yeniden yazıldı

- Repo sahibinin isteğiyle TÜM dalların geçmişi `git filter-repo` ile temizlendi: kaynak epub/pdf'ler
  (private eptran-source'ta, §3), eski Türkçe epub'lar ve `output/*/images` görselleri geçmişten silindi.
  Tam klon artık ~22 MB, birkaç saniye (eskiden ~740 MB). Dalların o günkü içeriği değişmedi; yalnızca
  epub/görsel ekleyip silen commit'ler düştü. Temizlikten önce yalnızca geçmişte kalan 10 eski kaynak dosya
  (eski NGNL ciltleri, deneme kitapları) eptran-source'ta `arsiv/` altında.
- Yazarlar iki kimlikte toplandı: repo sahibi `Kehribar <103407696+dpentx@users.noreply.github.com>` ve
  `ononoki-dp[bot] <ononoki-dp[bot]@users.noreply.github.com>`. Katkıcı listesi bu ikisi kalsın:
  - Elle atılan commit'ler (ajanlar dahil) repo sahibinin kimliğiyle. Claude, eptran-review, eptran-bot gibi
    başka ad ya da `Co-authored-by` satırı ekleme.
  - İş akışları uygulama token'ının `app-slug`'ıyla ya da sabit `ononoki-dp[bot]` kimliğiyle commit'ler
    (`scripts/tests/test_commit_kimligi.py` denetler).
- Temizlikten önce açılmış PR'ların ref'leri (`refs/pull/1…188/head`) ve o günden önce alınmış klonlar ESKİ
  geçmişi taşır. Oradan dal geri getirme, cherry-pick, merge ya da push yapma: silinen büyük ve telifli
  dosyalarla eski adlar geri gelir. Eski klonu sil, yeniden klonla. `restore-branch.yml` main'le ortak atası
  olmayan commit'i reddeder. Eski nesneler GitHub'da PR ref'leri yüzünden bir süre daha durur; repo boyutu
  ancak GitHub Support temizlerse düşer.
- YAPMA: `get_file_contents` ile epub/jpg okuma; büyük araç çıktılarını bağlama dökme (`| head`,
  `cut -c1-200`, `max_chars` kullan).
- Kitap verisinden tek dosya lazımsa `git show origin/main:output/<slug>/001_x.txt` ya da `get_file_contents`
  ile TEK dosya yolu.
- `LIBRARY_SYNC=1` ile kitapların bölümleri library'ye, epub'ı library Release'ine gidiyor (aşağıda §3);
  kaynak epub'lar eptran-source'ta. `backfill_ingest.py` hâlâ `output/` içinden okur; orada artık kitap yok,
  yeniden gerekirse library'den okuyacak şekilde uyarlanmalı.

## 2. Çalışma biçimi

- `main`'e doğrudan push yok, her konu için dal + PR. Bu bir çalışma kuralı: `koruma` ruleset'i
  Kasım 2026'dan beri kapalı (enforcement: disabled), GitHub engellemiyor diye kuralı çiğneme.
  Kitap PR'larında "Kitap Bütünlük Kontrolü" yeşil olmadan merge etme (sadece `book/*` PR'larında
  gerçekten çalışır, diğerlerinde atlanır ama kaydı birkaç sn gecikebilir). Merge "405 … expected"
  verirse ~30 sn bekleyip tekrar dene.
- PR'ı repo sahibi istemeden merge etme (istediğinde et). Canlı siteye giden repolarda
  (eptran-web) önce Vercel preview READY mi diye bak.
- Yazma yolları (M mcp): küçük değişiklikte `edit_file` (yalnızca değişen kısım gider), yeni ya da
  baştan yazılan dosyada `push_files` (TAM içerik). Claude uygulaması bir argümanı dosyadan
  (`sha256:<hex>:<yol>`) doldururken çağrı başına ~64 KB taşır (sınır istemcide). Daha büyük dosyayı
  satır sınırlarından böl, parçaları sırayla `upload_part` ile yükle, sonra `push_files` →
  `files: [{path, parts: [sha, ...]}]` (parçalar bayt bayt birleşir, tek commit). Base64 ya da anahtar
  gibi görünen içerik (ör. `package-lock.json`) istemcide dosyadan hiç gönderilemez; oturuma repo
  bağlıysa (`git push` çalışıyorsa) sandbox'tan dal + `git push` en kolayı, main'e yine PR ile.
  Büyük bir dosyayı baştan yazmak yazım hatası riski taşır (özellikle Türkçe
  `ı/i`, `İ`). Mümkünse yeni dosya ekle. Mutlaka doğrula: `push_files` yanıtındaki `blobs[].sha`'yı ya da
  `git hash-object <yerel-dosya>` ile push edilen dosyanın sha'sını karşılaştır
  (`get_file_contents` dizin listesi `ref` parametresiyle sha verir) ya da public
  repoda `raw.githubusercontent.com/<owner>/<repo>/<COMMIT_SHA>/<path>` ile diff
  al. Dal adıyla raw URL ~5 dk önbellekli, bayat içerik gösterir; commit SHA kullan.
- Bir dosyayı ASLA hafızadan/önceki çıktıdan yeniden yazma: önce sandbox'ta `cat` ile
  GERÇEĞİNİ oku, sadece istediğin satırları değiştir. (Bir workflow'u hafızadan
  yazarken gerçek "review gerekli mi" mantığını bozmuştum; sha karşılaştırması yakaladı.)
  Push'tan sonra main'e göre `diff | grep '^<'` ile yalnızca EKLEME olduğunu doğrula.
- MCP araçları `tool_search` ile yüklenir; çoğunda `owner`/`repo` parametresi var
  (varsayılan `dpentx/eptran`). PR kapatma aracı yok: dalı silmek PR'ı kapatır.
- Test et ve PR'a yaz neyi test ettiğini: `py_compile`, YAML yükleme, JS için jsdom,
  `gh` çağıran script'ler için sahte `gh`. Gerçek Actions çalıştırması çoğu zaman
  mümkün değil; bunu açıkça belirt.
- Testleri `unittest.TestCase` içine yaz. CI `python -m unittest discover` kullanır; yalın pytest
  fonksiyonlarını (`def test_x(tmp_path)`) toplamaz. Aralık 2026'ya kadar 31 test bu yüzden CI'da hiç
  koşmadı, yerelde pytest'le geçtiği için fark edilmedi. Geçici klasör için
  `tests/_yardimci.GeciciKlasorTestCase` (`self.tmp_path`, `self.chdir`). `tests/test_ci_toplama.py`
  modül düzeyinde test fonksiyonu kalırsa CI'ı kırar.
- Hafızadaki/eski notlar ile repo birbirini tutmayabilir. Kod gerçeğe tek kaynaktır;
  önce `main`'e bak.

## 3. Mimari (bozma)

- Hiçbir otomasyon `main`'e doğrudan yazmaz. Yükleme: `api/upload.js` →
  `queue/<slug>` → `translate.py` kitabı `book/<slug>` dalına taşır → çeviri,
  review, QA, ciltleme hepsi o dalda → `convert.py` tek bir PR açar.
- Kaynak epub/pdf'ler (İngilizce) Ocak 2027'den beri private `dpentx/eptran-source`'ta:
  `input/.originals/<slug><uzantı>` (kitabın yedeği) ve `queue/<dosya adı>` (yüklenmiş, çeviriye henüz
  alınmamış). Okuyan her yer `lib/source_store` üstünden önce yerel dosyaya, yoksa oraya bakar; indirilen
  dosya repo klasörüne değil `RUNNER_TEMP`'e yazılır (yoksa `git add -A` onu public repoya commit'ler).
  Kaynak okuyan her iş akışının başında iki adım var: yalnızca eptran-source için uygulama token'ı
  (`continue-on-error`) ve `EPTRAN_SOURCE_TOKEN`'a aktarımı. Kaynak okuyan yeni bir iş akışına ikisini de koy.
  Yükleme: Vercel'de `EPTRAN_SOURCE_REPO` tanımlıysa tarayıcının token'ı yalnızca eptran-source'a yazabilir,
  dosya oraya gider, `finalize` kuyruk dalına `input/<ad>.kaynak.json` işaretini (yol, boyut, sha) yazar;
  `translate.py` işareti görünce dosyayı indirir, yedeği eptran-source'a yazar (yazamazsa kuyruk dalına
  dokunmadan durur) ve kuyruk kopyasını siler. Tanımsızsa eski yol (dosya eptran'ın kuyruk dalına).
  Uygulamanın eptran-source'a da kurulu olması gerekir; değilse token adımı düşer, her şey eski yoldan
  sürer. Kitap dalında yerel kopya kaldıysa (eski yol ya da o an yazılamayan yedek) `convert.py` PR'dan önce
  eptran-source'a taşır (`source_store.offload_local`); taşıyamazsa `pr_check` kırmızıdır, merge edilirse
  epub public main'e girerdi. Erişimi, okuma/yazma yolunu ve yüklemenin ilk yarısını (start + tarayıcının
  PUT'u, token'ın eptran'a yazamadığı) gerçek API ile denemek için `source-migrate.yml`'i çalıştır
  (kopyalanacak dosya yoksa yalnızca dener; `tests/js/upload_smoke.mjs`). Testler: `tests/test_kaynak_yazma.py`,
  `tests/test_kaynak_tasima.py`, `tests/js/upload_api_test.mjs`.
- Kuyruk: sistem doluyken yüklenen kitaplar `queue/<slug>` dalında bekler;
  `scripts/start_next_queue.py` HÂLÂ ÇEVRİLEN kitap yoksa en eskisini başlatır.
  "Çevriliyor" = `status.json`'da `status` veya `review_status` "completed" olmayan
  `book/*` dalı (yani Groq fazı). QA (Gemini kotasına bağlı, saatler/günler sürebilir),
  düzeltme, ciltleme ve PR merge'ü sırayı TUTMAZ; repo sahibi incelemeyi sonra yapar.
  Tetikleyiciler: review bitince (`review.yml` son adımı), PR açılınca
  (`start-next-on-pr-open.yml`), PR kapanınca (`delete-merged-book-branch.yml`),
  6 saatlik cron (`translate.yml`; GitHub cron'u düzensizdir, saatlerce gecikebilir).
  Çeviri zinciri (queue-worker) kopmasın diye iki ek ağ: tüm Groq anahtarları uzun süre kilitliyse
  işçi `queue-retry.yml`'i tetikler (kilit açılana kadar bekleyip zinciri yeniden başlatır), saatlik
  `queue-nudge.yml` (`scripts/queue_nudge.py`) da zinciri kopmuş kitabı dürter. İkisi de yalnızca
  çeviri kuyruğuna bakar; review/QA/ciltleme taramasını sıklaştırma, QA'nın deneme sayacı Gemini'nin
  günlük kotasına göre ayarlı. Parça çevrilemez ve bölünemezse işçi 15 dk sonra yeniden dener; aynı
  parça art arda 4 kez düşerse kuyruk durur, ntfy haber verir ve dürtme işleri o kitabı başlatmaz
  (`lib/queue_state.py`, status.json → `takilan_parca`). GitHub saatlik cron'un çoğunu hiç
  çalıştırmayabiliyor (Aralık 2026: 18 saatte 2 kez); zinciri cron'a bırakan bir çıkış yolu ekleme.
  İşçi hata ya da zaman aşımıyla biterse `notify-failures.yml`'in `restart` işi zinciri hemen yeniden
  başlatır (`queue_nudge.py --after-run`); elle iptal edilen (15 dk'dan kısa) ve üst üste üç kez düşen
  koşuda beklemeye bırakır. Zinciri başlatan ya da yeniden başlatan her adım iş akışını uygulama
  token'ıyla tetikler: `GITHUB_TOKEN`'la tetiklenen koşu bitince `workflow_run` olayı üretmez, düşerse ne
  `restart` çalışır ne bildirim gelir (27 Aralık 2026'da zincir böyle 1,5 saat durdu). İstisna
  `pending-books.yml`, onu izleyen yok; kural `tests/test_queue_chain.py`'de. Depoyu indiren her iş
  akışında `GIT_HTTP_LOW_SPEED_*` durur: GitHub'ın takılan aktarımı bir dakikada kesilip yeniden
  denensin (25 Aralık 2026'da iki koşu checkout'ta 20 dk bekleyip iptal oldu, çeviri saatlerce durdu).
  Bu her takılmayı kesmiyor (27 Aralık'ta iki koşu hiç çıktı vermeden 6 dk bekledi; sağlıklı checkout
  medyan 12 sn, en uzun 111 sn). İşçinin checkout'u bu yüzden iki denemeli: 3 dk, artakalan git
  süreçlerini öldürüp klasörü boşaltma, yine 3 dk.
  Kitap düzeyi review (`review.py`) da anahtarlar kilitliyken 15 dk'ya kadar iş içinde bekler; daha
  uzun kilitte `review_status` "paused" olur ve `queue-retry.yml` (`workflow=review.yml`) kilit
  açılınca review'u kaldığı dosyadan sürdürür (eskiden 6 saatlik taramayı bekliyor, sıradaki kitap
  da onunla bekliyordu). Kilit anında dosyanın içindeki ilerleme de checkpoint'e yazılır
  (`review_fix.fix_text`); yazılmazsa dosya baştan taranır, aynı düzeltmeler yeniden modele gider.
  Run'ın zaman bütçesi (50 dk) dolunca da durum "paused" olur ve `review.yml` kendini yeniden tetikler
  (eşzamanlılık grubu yüzünden bu run bitince başlar); eskiden "running" kalıp 6 saatlik taramayı bekliyordu.
  Review modeli iki sebeple çağırır: İngilizce kalıntı ve terim tutarlılığı. İkincisi yalnızca hizalanan
  İngilizce paragrafta terimin kendisi geçiyorsa ve çapayı başka bir terim paylaşmıyorsa istek atar
  (`review_fix.source_windows`, `_shared_anchors`). Eskiden önceki ciltlerden gelen terimler her paragrafı
  bayraklıyordu: knh-8'de 52 paragraf, isteklerin üçte ikisi; günlük pay dolu olduğu için 15. dosya tek
  başına ~3,5 saat sürdü ve model metne kaynakta olmayan "mantarlı", "süs" gibi sözcükler ekledi.
- `book/*` PR'ı kapanınca (merge edilsin ya da edilmesin) dal otomatik silinir.
  Merge'siz kapatılan kitabın dosyaları dalla birlikte gider.
- Okuyucu sitesine (eptran-web) gönderim PR MERGE EDİLİNCE yapılır
  (`library-promote.yml`'nin `ingest` işi, promote'tan sonra → `scripts/web_ingest_book.py`). `convert.py`
  içindeki `push_book()` `book/*` dalındayken bilerek hiçbir şey göndermez.
- Siteden kitap silmek: `web-purge.yml` workflow'unu `source_keys` (virgüllü slug'lar,
  hepsi için `ALL`) ile tetikle. Sır (`WEB_INGEST_SECRET`) yalnızca Actions'ta.
- Library (`dpentx/eptran-library`, halka açık, yalnız Türkçe metin): Actions ve
  secret'lar eptran'da kalır. `LIBRARY_SYNC=1` (repo değişkeni) iken `git_push()` önce
  library'nin `staging/<slug>` dalına, sonra eptran'a yazar (`scripts/lib/library_sync.py`):
  sadece ekler/günceller, ASLA silmez, sadece `book/*` dallarında. Asıl `status.json`,
  `memory.json` ve İngilizce kaynak parçalar eptran'da kalır; library'ye `status.json`
  aynası gider. Job başında (review, qa, convert, pr-check, promote'un ingest işi)
  `scripts/library_pull.py` bölümleri library'den çeker. Değişkeni AÇIK KİTAP YOKKEN aç:
  yarım kalan kitabın bölümleri aksi halde eptran'da kalır.
- Bekleyen kitaplar: library'nin `bekleyenler` dalı (`scripts/pending_books.py`, `pending-books.yml`):
  sıradaki (`queue/*`) ve süren (`book/*`) kitapların listesi (`bekleyenler.json`: sıra, durum, epub'daki
  başlık/yazar), kapakları (`<slug>/kapak.jpg`) ve KOReader için üstünde saat olan kapakları
  (`kapak-saat.jpg`). Yükleme sitesinin sıra kartı (`api/status.js`) ve KOReader eklentisi buradan okur.
  Tetikleyiciler: yükleme (`queue/**` push), çevirinin başlaması (`translate.py`), PR kapanınca
  (`delete-merged-book-branch.yml`; dal silme GITHUB_TOKEN'la olduğu için olay kendiliğinden tetiklemez),
  3 saatlik cron ve elle. Her çalıştırma listeyi baştan kurar, kapak kitap başına bir kez çıkar, yayımlanan
  kitabın klasörü silinir. Bu dala başka hiçbir şey yazmaz. Kuyruk dalının adı dosya adından gelir ve büyük
  harf içerebilir; KOReader eklentisi ve site listede yalnızca küçük harfli ad ve kapak yolu kabul ettiği için
  listeye küçük harfli karşılığı girer, dalın asıl adı `kuyruk` alanındadır (`api/status.js` onunla eşler).
  Sıradaki kitabın serisi epub başlığı/yazarı ve dosya adından, seri dosyalarının takma adlarıyla bulunur;
  listede `seriler` (seri dosyasındaki ad) durur. KOReader eklentisi (1.10.0) ilk cildi henüz yayımlanmamış
  seriyi bu adla kendi klasöründe toplar; eskiden böyle bir serinin ciltleri rafta tek tek duruyordu.
- Merge sonrası TEK workflow, iki SIRALI iş: `library-promote.yml` → `promote` (`staging/<slug>` →
  library `main`, **yayın biçimine** çevirir, Release'i yayımlar, staging'i siler; staging yoksa ve
  kitap ana dalda zaten varsa yalnızca Release'i yayımlar, yani tekrar çalıştırmak zararsız) ve
  ardından `ingest` (siteye gönderim, metni library `main`'inden okur). Eskiden ingest ayrı
  `web-ingest-on-merge.yml` idi ve promote ile aynı anda çalışıp staging üzerinde yarışıyordu.
- Ciltleme sırası (`convert.yml`): epub → library'ye yayın (staging + draft Release) → PR EN SON
  açılır (`CONVERT_DEFER_PR=1`, `convert.open_completion_pr`). `pr_check.check_library` library'de
  index girdisi yoksa kırmızıdır. `convert_status` "running" kalıp 45 dk'dan eskiyse çökmüş sayılır
  ve yeniden başlatılır (`lib/qa_mode.convert_active`).
- Yayın yarıda kaldıysa (PR kontrolü "index.json girdisi yok" der): `convert.yml`'i `force` ile yeniden
  çalıştır; yoksa ciltleme "bitti" göründüğü için hiçbir şey yapmadan çıkar. Gemini gibi isteğe bağlı
  adımların `timeout-minutes`'i olmalı: süresiz beklemek yayını engeller.
- Başlık kuralları KODLA çözülür (model ne yazarsa yazsın): numaralı/prolog türü başlıklar `lib/chapter_titles.py`
  şablonuyla; ÖN/ARKA SAYFALAR (Copyright, Translator's Notes, Character Profiles, ...) ise oradaki `_GENERIC`
  sözlüğünden (kaynak başlığına göre), modelin ilk satırı başlık sayılmaz. Başlık/gövde ayrıştırması tek
  yerde: `lib/chapter_format.parse_chapter` (convert.py ve library yayın biçimi onu kullanır; gövdenin
  başında yinelenen başlık satırını da o atar). Yeni bir ön/arka sayfa türü İngilizce başlıkla epub'a
  sızarsa `pr_check.py` "epub başlığı İngilizce görünüyor" der; sözlüğe ekle.
- QA (Gemini denetimi) varsayılan olarak otomatik zincirde DEĞİL: `QA_AUTO` repo değişkeni `1` değilse review
  bitince doğrudan ciltleme (`convert.yml`) başlar, `qa.yml` yalnızca elle çalışır (`lib/qa_mode.py`).
  Sebep: QA bölüm başına bir Gemini isteği harcar, ücretsiz kota günde ~20/proje; açıkken kota tükenir,
  kitap QA'da takılır, ön tanıma ve tutarlılık raporuna kota kalmaz.
- Aynı cildin tekrar yüklenmesi eski çeviriyi sessizce ezmesin: `/api/upload` start aşamasında slug eptran
  main `output/<slug>/` ya da library main `<seri>/<slug>/` olarak zaten varsa 409 (`code: "exists"`) döner,
  arayüz onay ister ve `overwrite: true` ile yeniden dener. Gemini ön tanıma da mevcut slug'ları (
  `lib/existing_books.py`) kullanılmış sayıp çakışan bir kısa ad seçmez.
- Gemini adımları (2, ikisi de FAIL-SOFT; kota ~20 istek/gün/proje, bu yüzden az çağrı):
  (1) Çeviri BAŞLAMADAN (`translate.py` → `lib/intake.py`, tek istek): seri, cilt, library uyumlu
  kısa ad (`<önek>-<cilt>`, önek `series/<slug>.json`'daki `book_prefix`'ten, yoksa seri slug'ı)
  ve `memory.json` tohumu. Mevcut seri yalnızca güven "high" ise uygulanır; `series/*.json`'a
  ASLA yazmaz. Kısa ad değişirse dal `book/<yeni-slug>` olur ve `translate.yml` gerçek slug'ı
  `GITHUB_OUTPUT`'tan alıp eski `queue/` dalını siler. Anahtar yok/kota bitti/belirsizse eski
  davranış (dosya adı + Groq ile hafıza). (2) PR AÇILINCA (`pr-check.yml` →
  `consistency_report.py`): bölümleri gruplar halinde okuyup tutarsız ad, kalmış İngilizce ve
  anlam kayması bulgularını PR'a DANIŞMANLIK yorumu olarak bırakır; dosya değiştirmez, merge'i
  engellemez. Raporun üç KOTASIZ bölümü de vardır: sözlük (`lib/glossary_check.py`), İngilizce
  aslıyla paragraf paragraf karşılaştırma (`lib/source_checks.py`: sayı, tırnak, kayan diyalog, eksik
  paragraf, kaybolan kaynak karakteri, ikilenen paragraf) ve çeviri kalıpları (`lib/style_metrics.py`:
  "eğer", "-e sahip ol-", "tarafından", "sıfat + bir şekilde", "görünüşe göre" sıklığı). İkincisinin
  ayarı knh-02'nin ham ve elle düzeltilmiş hâliyle yapıldı (temiz metinde 0, ham metinde 69 bulgu);
  kaynak karakteri ve ikilenen paragraf denetimleri knh-4…9'un ham ve düzeltilmiş hâliyle ölçüldü
  (düzeltilmişte 0, hamda yalnızca knh-9'da 12). Yeni bir sinyal eklersen aynı karşılaştırmayla yanlış
  alarmını ölç. Üçüncüsü beş düzeltilmiş cilt ile hattın ham çıktısıyla ayarlandı (1000 kelimede
  ~0,7 / ~4,1). Aynı ölçümde yakın kelime tekrarı iki tarafı AYIRT ETMEDİ (ikisinde de 1000 kelimede ~8;
  ikilemeler düzeltilmiş metinde daha çok), tekrar dedektörü bu yüzden yok. Eşanlamlı tercihleri
  (sadece/yalnızca, tüm/bütün) de ölçüye girmez: tek kişinin zevki. Rapor herkese açık PR'a düştüğü
  için İngilizce kaynaktan metin alıntılanmaz.
- Okuyucu önerileri: `apply-suggestions.yml` (6 saatte bir) siteden bekleyenleri çeker,
  library'de bölüm başına düzeltme PR'ı açar; PR birleşince siteyi
  `POST /api/ingest-library` ile yeniden okutur. Library'ye doğrudan yazmaz.
  Link, HTML, başlığa dokunan ya da belirsiz öneriler otomatik uygulanmaz.
  Aynı bölüm için açık bir öneri PR'ı varken gelen yeni öneriler beklemede kalır (çakışma olmasın).
  PR birleşince Release'teki epub'ta değişen bölümler YERİNDE güncellenir (`lib/epub_patch.py`:
  `Text/chapter_NNN.xhtml`'in gövdesi yeniden üretilir, diğer her şey aynı kalır); başarısız
  olursa site yine güncellenir, epub eski kalır.
- Altın set ADAY havuzu: her öneri PR'ı library'ye `.golden/<slug>/<NNN>-<damga>.json` ekler
  (önce/sonra çiftleri + bağlam). Kayıt PR'ın içinde olduğu için yalnızca birleşince (insan onayı)
  havuza girer. Havuz HİÇBİR prompta kendiliğinden girmez; çiftleri `fewshot.json` ya da
  `common_pitfalls.json`'a taşımak insan kararıdır (tek kişinin tercihi çıta sayılmasın).
- Kaynak epub'ı `lib/epub_read.read_epub` ile oku, `ebooklib.epub.read_epub` ile değil: ebooklib manifest'te
  olup arşivde olmayan tek bir dosyada bütün kitabı bırakıyor. Kobo'dan geçmiş epub'larda manifest `../js/kobo.js`'i
  gösteriyor, dosya yok (Ocak 2027, Nekomonogatari Kara/Beyaz çeviri başlarken düştü). `epub_read` eksik girdileri
  çıkarılmış geçici bir kopyayı okur, asıl dosyaya dokunmaz (`tests/test_epub_read.py`).
- Tipografi tek yerde: `lib/typography.py` (`parse_chapter` her okumada uygular; öneri eşleştirme
  tırnak/tire farkına toleranslıdır). Yeni bir metin yolu açarsan `parse_chapter`'dan geç.
- Ciltler arası bağlam: cilt bitince `ozet.json` + `hafiza.json` library'ye yazılır; yeni cildin
  `status.json`'una `onceki_cilt` olarak girer (`lib/previous_volume.py`) ve her bölümün başında
  tazelenir: çeviri sürerken yayımlanan daha yakın cilde geçilir, düzeltilen hafıza alınır. Seri dosyası her zaman
  önceki cildi ezer. Hitap tablosu `series/<seri>.json` → `hitap` (taslak; repo sahibi gözden geçirir).
  Parçaya en çok 12 satır girer; aşılınca iki adın aynı paragrafta geçtiği çiftler öne alınır
  (`memory.hitap_lines`; dosya sırasıyla seçmek knh-5…8'de konuşan çiftlerin %18'ini düşürüyordu).
  Sabitlenmemiş bir terim ciltten cilde kayarsa sağlık raporu uyarır (`health_check.check_glossary_drift`:
  hafiza.json'larda farklı karşılık, seri dosyasında yok). Hangisinin sabitleneceğine yayımlanan metindeki
  BİREBİR sayımla karar ver; kök eşleşmesi yanıltır ("kayna-" → "kaynak", "kil-" → "kilit").
- Kısmi yeniden çeviri `scripts/retranslate.py` (library `yeniden/*` PR'ı); birleşme sonrası işleri
  `lib/suggestions.reconcile_retranslations`. Kaynak/library bölüm sayısı tutmazsa durur.
- Bildirimler `lib/notify.py` (ntfy, fail-soft); haftalık denetim `scripts/health_check.py`
  (salt okunur).
- Repo içeriğine (dosya, commit, PR başlığı/gövdesi, yorum) repo sahibinin kişisel adı
  yazılmaz; bunun yerine "repo sahibi" denir.
- Groq: `qwen/qwen3.8-27b` (preview). `GROQ_API_KEY_1..8` AYRI hesaplardır (kod 8'e kadar okur;
  iş akışları 1..6'yı aktarır, yeni anahtar eklerken ikisine de bak). Hesap başına paylar (logdaki
  413/429 iletilerinden, Aralık 2026): TPD 200K/gün; dakikalık pay çoğu hesapta ikiye ayrık: ITPM 7000
  (yalnızca istem) ve OTPM 1000 (üretilen yanıt), bazı hesaplarda birleşik TPM 8000. İstek sayısı da
  sınırlı (yanıt başlıkları): günde 100, dakikada 10. Yeni bir adım eklerken istek sayısını da hesapla;
  bir çeviri isteği ~5K token yediği için bugün önce TPD doluyor.
  - ITPM 413: istem tek başına büyük; anahtar gezmek ya da yanıt payını küçültmek boşa istek harcar,
    `gc.call` hemen vazgeçer, çağıran parçayı böler.
  - OTPM 413: hesabın son yanıtlarından çıkan tahmin 1000'i aşıyor (yeni key 5'te de görüldü, günlük
    payla ilgisi yok). İletideki "Requested" yanıt payını (`max_completion_tokens`) aşmaz: payı
    1000'in altında olan çağrı hiç takılmaz. Bu yüzden kısa yanıtlı her çağrıya `max_out` ver, en çok
    `gc.SMALL_OUT` (960). Eski taban 1024 yüzünden on token'lık çağrılar da reddediliyor, anahtar
    kilitleniyor, bölüm özetleri kayboluyordu (`scripts/tests/test_small_calls.py`). Çeviri parçası
    ~1.600 token yazdığı için küçültülemez: ilk OTPM'de key 60 sn dinlenir, aynı key yine verirse
    15 dk kilitlenir; tüm hesaplar kilitliyse çeviri kuyruğu kendini sonraya kurar, gözden geçirme
    atlanır. Yazılamayan bölüm özeti (`status.json` → `ozeti_eksik`) sonraki bölüm başlarken tamamlanır.
  - Görünür yanıtsız kesilme (finish_reason=length, içerik boş): model reasoning_effort="none"a
    rağmen düşünmeye dalmış. Bir kez /no_think ile denenir, yine olursa parça bölünür.
  - Uzun tekrar (aynı kısa öbek aynı ayraçla art arda en az 10 kez): model sayıyı tutturamayıp yanıt
    payı bitene dek yazıyor. Nekomonogatari (Kara) 12. bölümde 573 "just die"lık tek cümlede beş
    anahtarda beş kez kesildi; cümle sınırı olmadığı için bölünemedi, her deneme ~33 bin token yaktı.
    `lib/repetition` tekrarı çeviriye ve gözden geçirmeye 3 kopya gönderir, yazmadan önce asıl sayısına
    açar. Açamazsa kısaltılmış çeviri yazılır, parça `status.json` → `tekrar_acilamadi`'ya girer.
    Eski 1963 kaynak parçasında yalnızca bu ve knh-8'deki 10 "Hee" yakalanıyor (`tests/test_repetition.py`).
  - Düşünme açık çağrı (reasoning_effort "none" değil): düşünme token'ları yanıt payından yer, API
    sayar ama çıktıya dönüşmeyebilir ("hayalet token"). Qwen'e `reasoning_format="parsed"` gider
    (varsayılan "raw"da düşünme `<think>` ile yanıtın içine yazılıyor; kapanmamış blok yanıt
    sanılabiliyordu, `gc.strip_reasoning`). Kesilen ya da boş yanıt yeniden GÖNDERİLMEZ: her deneme payı
    yeniden düşünmeye yakar. Logdaki kullanım satırı düşünmeyi ve boşa giden token'ı ayrıca yazar.
  - 413 (istek büyük) ile 429 (dakikalık/günlük pay dolu: bekle) iletilerinin ikisinde de "tokens per
    minute" geçer; ayrım sayılarla yapılır (`_is_too_large_error`: Requested > Limit).
  Bütçe (knh-3, Qwen tokenizer; Groq ~%10 fazla sayar): çeviri istemi ort. ~4,6K / en çok ~5,5K,
  gözden geçirme istemi ort. ~4,3K / en çok ~5,0K. Prompta bir şey eklerken ITPM 7000'i aşmadığını
  ölç: istemi gerçek parçalarla kur (`gc.call`'ı yakalayan sahte fonksiyonla), Qwen tokenizer'ıyla
  say (dashscope paketindeki `qwen.tiktoken` + `tiktoken`). Eskiden gözden geçirme ~7,5K'ya çıkıp
  neredeyse her parçada sessizce atlanıyordu.
  - Parça hedefi `translate.CHUNK_TARGET_WORDS` (1000; eskiden 4500 ve her parça çalışırken 2-3 kez
    yarılanıyordu). Eski hedefle bölünmüş parçalar `queue_worker._resplit_oversized` ile istek
    atılmadan yeniden bölünür. Daha büyük hedef (1200) en büyük parçalarda ITPM'e dayanıyor.
  - Tuzak listesi (`pitfalls.build_context(source_text=parça)`) ve seri notları parçada geçenlere
    göre süzülür; hafıza bağlamı ve korunan adlar da (`memory.build_context(source_text=parça)`,
    `ner.build_protected_str(..., source_text=parça)`). Bölümün ya da kitabın tamamını prompta
    koyma (knh-02'de 8 bin karakterlik bağlam yüzünden çeviri saatlerce durmuştu). Tuzak kaydına
    `match` yaz (İngilizcede aranan düzenli ifade): yalnızca eşleşen parçaya gider (ort. 487 → 139
    token). `bad` da yazarsan (yanlış karşılığın küçük harfli Türkçesi) tutarlılık raporu her ciltte
    o tuzağa kaç kez düşüldüğünü sayar (`lib/trap_check.py`).
  - Gözden geçirme (`refine_translation`) hikâyesiz ve notsuz bağlamla çalışır
    (`include_story=False, include_notes=False`) ve metni yeniden yazmaz: "TAMAM" ya da ESKİ/YENİ
    düzeltme çiftleri döner, kod her birini çeviride tek bir yerde bulursa uygular
    (`translate.apply_review`). Varsayılan akıl yürütmesiz (`reasoning_effort="none"`): "low" ile model
    bir kez 2048 ve 3500 token'lık payın tamamını görünmez düşünmeye harcayıp yanıt yazamadı (knh-3).
    Düzey repo değişkeni `REVIEW_REASONING` (none/low/medium/high), düşünme açıkken pay
    `translate.REVIEW_MAX_OUT_BY_EFFORT` ya da `REVIEW_MAX_OUT`; ölçüm `eval/review_bench.py`. Sonuç (2 Ocak 2027,
    özgün test kitabı; `eval/README.md`): medium 16 tohumun 16'sını, doğal 14 hatanın 7'sini hiç yanlış öneri
    vermeden düzeltti; none 10 ve 3, 5 kötü öneriyle. medium istek başına ~6,3K yanıt token'ı (çoğu düşünme)
    yiyor ve OTPM'e sık çarpıyor; tam cilde açmak ciddi kota ve süre demek. Anahtarlar kilitliyse gözden
    geçirme ATLANMAZ: parça çevirisi `.translated/NNN_PP.taslak.json` olarak saklanır, queue-retry kilit
    açılınca çeviri isteği atmadan yalnızca gözden geçirmeyi yapar; 3 ertelemeden sonra gözden geçirmeden
    yazılır (`queue_worker.MAX_REVIEW_DEFERRALS`, `tests/test_review_defer.py`). Kapatmak için repo değişkeni
    `REFINE=0` (kelime başına ~5 token kazandırır, kaliteden verir); `REFINE=dry` önerileri yalnızca
    loga yazar (Türkçe cümleler; İngilizce kaynak loga girmez). `REVIEW_MODEL` (örn.
    `openai/gpt-oss-120b`) gözden geçirmeyi başka bir modele taşır: Groq'ta paylar model başına, yani
    çevirinin günlük payından yemez; o model için ayrı istemci listesi kullanılır (kilitler listeye
    bağlı). gpt-oss akıl yürütmeyi kapatamaz: "low" ve daha geniş pay (`REVIEW_MAX_OUT_REASONING`).
    Sonuç (25 Aralık 2026): `openai/gpt-oss-120b` ikinci göz olarak bir gün kuru çalıştı, sonra kapatıldı
    (`REFINE=0`). knh-04'te 114 önerisinin yeri bulunan 69'undan 4'ü sonradan okunup düzeltilen metinle aynı,
    19'u metni ona yaklaştırıyor, 23'ü uzaklaştırıyor, 18'inde o cümle hiç değişmemiş, 5'inde fark yok.
    Yeni bir gözden geçirme modelini önce `dry` ile birkaç parçada izle, sonra uygula.
  - Bölüm başında yeni ad taraması (`memory.learn_new_names`). Adaylar LLM'siz bulunur
    (`ner.candidate_names`): büyük harfli, metinde hiç küçük harfle geçmeyen, sözlükte olmayan
    sözcükler; İngilizce sözlük sözcüğüyse bir kez de cümle ortasında büyük harfle yazılmış olmalı.
    Aday yoksa istek atılmaz; varsa yalnızca adaylar ve geçtikleri birer cümle gider, yeni kayıtlar
    çeviriden ÖNCE hafızaya girer. Eski bölüm başı NER ve bölüm sonu hafıza güncellemesi kaldırıldı
    (knh-3'ün 14-22. bölümlerinde ~57K → ~4K token). Küçük harfli yeni terimler ("wet nurse" gibi)
    artık kendiliğinden eklenmez; gerekiyorsa seri dosyasına elle eklenir.
- Kitap PR'larında `status.json` ve `dictionary/learned_words.json` her seferinde çakışır (iki taraf da
  değiştirir). `scripts/book_pr_sync.py` çözer: ilki kitabınki, ikincisi birleşim (main kazanır). PR açılmadan
  önce convert.yml'de, main ilerleyince `book-pr-sync.yml`'de çalışır. Elle çözme; başka bir dosyada çakışma
  varsa iş kırmızı olur, o zaman bak.
- Kitap dalında çalışan iş akışları `scripts`, `series`, `fewshot.json`, `common_pitfalls.json` ve
  `requirements.txt`'yi main'den alır; seri dosyası `EPTRAN_SERIES_DIR` ile okunur
  (`lib/series.series_dir`), iki JSON onun yanından (`lib/fewshot.main_file`). Yeni bir dal iş akışı
  eklersen ikisini de ayarla.
- Kotasız düzeltmeler (`lib/auto_fixes.py`): modelin sistemli yaptığı ve doğrusu kesin olan hatalar kodla
  düzeltilir; çeviriden hemen sonra ve kitap bitince (`review.py`) uygulanır. Şu an dört tane: "shook her
  head" → "başını salladı" (Türkçede EVET; yedi ciltte 89 paragrafın 80'i), koşul eki zaten duran "eğer",
  "sakin bir şekilde" → "sakince" (tek yerleşik zarfı olan ~70 sıfat) ve "görünüşe göre" → "anlaşılan".
  Yeni kural eklemeden önce kaynak ↔ ham çeviri çiftlerinde say: kaç yerde, kaçı yanlış, sonuç elle
  düzeltilmiş metne yaklaşıyor mu (yöntem ve sayılar: `eval/README.md`). Yayımlı ciltlere baş sallama
  düzeltmesi `library-normalize.yml` ile gider; öteki üçü yalnızca `uslup` girdisinde adı yazılan ciltlere.
- Kalite ölçümü: `eval/` (özgün 10 sahnelik altın set; `eval.yml`, kota çeviriyle ortak, anahtarlar doluysa
  bekler). Prompt/model değiştirmeden önce ölç. Kotasız karşılaştırma: `python scripts/style_report.py <bölüm
  klasörü>...` (çeviri kalıpları; library ya da `output/` klasörü). Aralık 2026'da ölçüldü: "kalıpları
  kopyalama" kuralı (knh-3 4,00 → knh-04 3,92) ve örnek çeviriler (19,7 → 17,5, 4 sahne) üslubu
  değiştirmiyor; ikisi de istemde yok. Kalıplı cümleleri modele sonradan düzelttirmek de denendi, ciltte
  işe yaramadı (`eval/README.md`). Üslup için isteme satır ya da ek çağrı ekleme; kodla düzelebileni kodla düzelt.

## 4. İlgili repolar ve Vercel projeleri

- `dpentx/eptran-web` — okuyucu sitesi (Astro + Turso). Vercel: `eptran-web`
  (https://eptran-web-virid.vercel.app). `/api/ingest` (bot dosyaları gönderir),
  `/api/ingest-library` (site metni library'den okur; başlık/kapağı ezmez),
  `/api/purge`, `/api/suggestions` (`GET` ince liste, `PATCH` durum). Hepsi
  `Authorization: Bearer $INGEST_SECRET` ister. Herkese açık: `/api/novels` (özet, sağlık
  kontrolü kullanır) ve `/opds` (OPDS kataloğu). Sözleşme: eptran-web README'si.
- `dpentx/web-writer-dpentx` — Kehribar Writer (Vercel: `web-writer-dpentx`);
  `/eptran.html` eptran depolarını mobilden düzenler. Aynı origin'de `gh_token` kullanır.
- `dpentx/eptran-library` — halka açık kütüphane: `staging/<slug>` (süren kitap, çalışma
  biçimi), `main` (onaylı, yayın biçimi), epub'lar Releases'te. Biçim tanımı: library
  README'si; kural `scripts/lib/chapter_format.py`'de.
- `dpentx/eptran-mcp` — "M mcp" GitHub MCP sunucusu (private).

## 5. Dikkat edilecekler

- Yorumlar ve commit mesajları Türkçe. Sır/token yazma, loglama.
- Telifli metnin repoda bulunmasında sakınca yok, kitaplar repo sahibine ait. (`DATA_SOURCES.md`).
- Çözümü kodun yanına yorum olarak "neden"ini yaz; bu repoda çoğu hata sessiz
  bozulmaydı (bkz. yorumlardaki "gerçek üretim hatası" notları).
