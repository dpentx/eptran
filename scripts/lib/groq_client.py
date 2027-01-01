"""
Groq API bağlantısı, çoklu key rotasyonu ve rate limit yönetimi.
"""
import os
import re
import time

from groq import Groq, RateLimitError

_JUNK_PATTERNS = [
    re.compile(r'^Bölüm:.*\n?', re.MULTILINE),
    re.compile(r'^(?:İşte (?:çeviri|Türkçe çeviri|düzeltilmiş|güncellenmiş).*)\n?', re.MULTILINE | re.IGNORECASE),
    re.compile(r'^(?:Çeviri|Düzeltilmiş metin)\s*:.*\n?', re.MULTILINE | re.IGNORECASE),
    re.compile(r'^Not\s*:.*\n?', re.MULTILINE | re.IGNORECASE),
    re.compile(r'^Sadece çeviri.*\n?', re.MULTILINE | re.IGNORECASE),
    re.compile(r'^(?:Bu metinde|Metinde|Aşağıda).*(?:düzelt|değiştir|güncell).*\n?', re.MULTILINE | re.IGNORECASE),
    re.compile(r'^Açıklama\s*:.*\n?', re.MULTILINE | re.IGNORECASE),
    re.compile(r'^\s*/(?:no_)?think\s*$\n?', re.MULTILINE),  # Qwen'in düşünme anahtarı yansırsa
]


_THINK_BLOCK = re.compile(r'<think>.*?</think>\s*', re.DOTALL)
_THINK_UNCLOSED = re.compile(r'<think>.*\Z', re.DOTALL)


def strip_reasoning(text: str) -> str:
    """Yanıta sızmış akıl yürütmeyi atar; geriye yalnızca görünür yanıt kalır.

    Qwen'in "raw" biçiminde düşünme, yanıtın İÇİNE yazılır. Üç hâli var:
      * tam blok "<think>…</think>yanıt"
      * açılışı sohbet şablonunda kalmış blok: yalnızca "</think>" gelir, öncesi düşünmedir
      * pay düşünürken bittiği için kapanmamış "<think>…": açılıştan sonrası düşünmedir
    Eskiden yalnızca ilki temizleniyordu. Diğer ikisinde düşünme metni (gözden geçirmede
    taslak ESKİ/YENİ çiftleri dahil) gerçek yanıt sanılabiliyordu.
    """
    text = _THINK_BLOCK.sub('', text or '')
    if '</think>' in text:
        text = text.rsplit('</think>', 1)[1]
    return _THINK_UNCLOSED.sub('', text)


def clean_output(text: str) -> str:
    """Model yorumlarını, prompt kalıntılarını ve reasoning bloklarını temizle."""
    # Düşünme metni (reasoning modeller: gpt-oss, qwen vb.), bkz. strip_reasoning
    text = strip_reasoning(text)
    for pat in _JUNK_PATTERNS:
        text = pat.sub('', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    result = text.strip()
    if not result:
        print("  Uyarı: clean_output sonucu boş — model boş yanıt döndürdü.")
    return result


# Bu süreçte (koşuda) başarılı yanıtların Groq'un saydığı token'ları, model başına. Kelime başına
# maliyet tahminlerini (AGENTS.md) gerçek sayılarla karşılaştırmak için; usage_summary() loga yazar.
USAGE = {}


def reasoning_tokens(response):
    """Yanıt token'larının akıl yürütmeye (görünmez düşünmeye) giden kısmı. API bildirmiyorsa
    (usage.completion_tokens_details.reasoning_tokens yok) düşünme metninin uzunluğundan kabaca
    tahmin edilir (~4 karakter = 1 token). Döner: (sayı, tahmin_mi) ya da düşünme yoksa (0, False)."""
    usage = getattr(response, "usage", None)
    details = getattr(usage, "completion_tokens_details", None)
    n = details.get("reasoning_tokens") if isinstance(details, dict) else getattr(details, "reasoning_tokens", None)
    if isinstance(n, int):
        return n, False
    try:
        think = getattr(response.choices[0].message, "reasoning", None) or ""
    except (AttributeError, IndexError, TypeError):
        think = ""
    return (round(len(think) / 4), True) if think else (0, False)


def _note_usage(model: str, response) -> None:
    usage = getattr(response, "usage", None)
    p = getattr(usage, "prompt_tokens", None)
    c = getattr(usage, "completion_tokens", None)
    if not isinstance(p, int) or not isinstance(c, int):
        return
    u = USAGE.setdefault(model, {"istek": 0, "istem": 0, "yanit": 0})
    u["istek"] += 1
    u["istem"] += p
    u["yanit"] += c
    r, guessed = reasoning_tokens(response)
    if r:
        u["akil"] = u.get("akil", 0) + r
        if guessed:
            u["akil_tahmini"] = True


def _note_waste(model: str, response) -> None:
    """Kullanılmayan (kesik/boş) yanıtın token'ları: hayalet token. Yanıt token'ı sayılır ama hiçbir
    çıktıya dönüşmez; düşünme açıkken payın tamamı böyle gidebiliyor (knh-3, 24 Aralık 2026)."""
    c = getattr(getattr(response, "usage", None), "completion_tokens", None)
    if isinstance(c, int) and model in USAGE:
        USAGE[model]["bosa"] = USAGE[model].get("bosa", 0) + c


def usage_summary() -> str:
    """'Groq kullanımı: qwen/qwen3.8-27b 2 istek, 9.212 istem + 1.854 yanıt token' (yoksa ''). Akıl
    yürütme ya da boşa giden yanıt varsa parantez içinde: '(1.200'ü akıl yürütme, 900'ü boşa)'."""
    if not USAGE:
        return ""
    def n(x):
        return f"{x:,}".replace(",", ".")

    def extra(u):
        bits = []
        if u.get("akil"):
            bits.append(f"{'~' if u.get('akil_tahmini') else ''}{n(u['akil'])} akıl yürütme")
        if u.get("bosa"):
            bits.append(f"{n(u['bosa'])} boşa giden")
        return f" ({', '.join(bits)})" if bits else ""
    parts = [f"{m} {u['istek']} istek, {n(u['istem'])} istem + {n(u['yanit'])} yanıt token{extra(u)}"
             for m, u in sorted(USAGE.items())]
    return "Groq kullanımı (bu koşu): " + "; ".join(parts)


# Çeviri modeli. Groq'ta paylar model başınadır (her model için ayrı TPD/TPM); gözden geçirme
# başka bir modelle yapılırsa (REVIEW_MODEL) çevirinin günlük payından yemez.
MODEL = "qwen/qwen3.8-27b"


def get_clients(quiet: bool = False) -> list:
    """Anahtar başına bir istemci. Kilit durumu (locked_until) listeye bağlıdır: başka bir modelle
    çalışacak çağrılar (paylar model başına) kendi listesini almalı."""
    clients = []
    # GROQ_API_KEY_1..8: her biri AYRI bir hesap (kendi dakikalık/günlük payı). Tanımsız olanlar atlanır;
    # yeni anahtar eklemek için iş akışlarının env bloğuna da yazılmalı.
    for i in range(1, 9):
        key = os.environ.get(f"GROQ_API_KEY_{i}")
        if key:
            clients.append({"client": Groq(api_key=key), "locked_until": 0, "id": i})
            if not quiet:
                print(f"Key {i} yüklendi.")
    single = os.environ.get("GROQ_API_KEY")
    if single and not clients:
        clients.append({"client": Groq(api_key=single), "locked_until": 0, "id": "Default"})
        print("Tekli GROQ_API_KEY yüklendi.")
    if not clients:
        raise ValueError("Hiçbir GROQ_API_KEY bulunamadı.")
    if not quiet:
        print(f"Toplam {len(clients)} key aktif.")
    return clients


def _parse_retry_seconds(error_message) -> int:
    match = re.search(r'try again in ([\dhms .]+)', str(error_message))
    if not match:
        return 3600
    time_str = match.group(1).strip()
    total = 0
    for h in re.findall(r'([\d.]+)h', time_str): total += float(h) * 3600
    for m in re.findall(r'([\d.]+)m', time_str): total += float(m) * 60
    for s in re.findall(r'([\d.]+)s', time_str): total += float(s)
    return int(total) + 5


MAX_EMPTY_RETRIES = 3  # model boş yanıt döndürürse bu kadar tekrar dene

# Kuyruk mimarisinde her worker run'ı KISA ÖMÜRLÜ (tek bir parça işleyip
# çıkıyor). Eskiden "tüm keyler kilitli" durumunda süre ne olursa olsun
# (gördüğümüz kadarıyla 72 dakikaya kadar) process içinde uyuyup
# bekliyorduk — bu, kısa ömürlü bir worker için Actions dakikalarını
# boşuna yakar. Bunun yerine: en kısa bekleme MAX_ACCEPTABLE_WAIT'i
# aşıyorsa hemen AllKeysLockedError fırlatıp çıkıyoruz; worker bunu
# yakalayıp bu run'da hiçbir şey commit'lemeden, kendini yeniden
# TETİKLEMEDEN sonlanır; kilidin açılacağı ana kadar bekleyip yeniden
# tetikleme işini queue-retry.yml üstlenir (bkz. queue_worker._schedule_retry).
MAX_ACCEPTABLE_WAIT = 120  # saniye


class AllKeysLockedError(Exception):
    """Tüm key'ler kilitli ve en kısa bekleme süresi kabul edilebilir eşiği aşıyor."""
    def __init__(self, wait_seconds: int):
        self.wait_seconds = wait_seconds
        super().__init__(f"Tüm keyler kilitli, en kısa bekleme: {wait_seconds}s")

# Groq'un bazı organizasyon/tier'larında TPM (dakikalık token) limiti çok
# düşük olabilir (örn. on_demand tier'da 8000 TPM görülmüştür — qwen3.8-27b
# için de topluluk ölçümleri bunu doğruluyor: ~8000 TPM, prompt+çıktı
# toplamı). Groq, max_completion_tokens'ı "bu istek en fazla bu kadar
# üretebilir" diye PROMPT + bu değer toplamını önceden TPM limitine karşı
# kontrol eder — gerçekte o kadar üretilmese bile istek daha başlamadan 413
# ile reddedilir. Bu yüzden makul/güvenli bir üst sınırla başlıyoruz; 413
# alırsak küçültüp tekrar deneriz (bkz. _shrink_and_retry mantığı call()
# içinde). NOT (Eylül 2026): eski varsayılan (6000) + pitfalls.py'nin
# eklediği ~800 token'lık sabit bağlamla birlikte neredeyse HER istekte
# ilk denemede 413 alınıyordu (loglarda "TPM limiti için çok büyük" art
# arda 2-3 kez görülmesi bundan) — başlangıç değeri düşürüldü. Küçülen
# max_out bir kez düşünce call() içinde geri BÜYÜMÜYOR; yani bir istek TPM
# yüzünden küçülüp sonra gerçekten o kadar token'a sığmayan bir metin
# üretmeye çalışırsa (finish_reason=length), 3 "kesik yanıt" denemesi de
# AYNI küçük bütçeyle yapılır ve genelde hepsi aynı şekilde başarısız olup
# parça atlanır. Bu döngü sık tekrarlanıyorsa (özellikle review/NER
# adımlarında), Groq konsolünde qwen3.8-27b için hesabın gerçek TPM
# tavanına bakmak (Settings > Limits) gerekebilir — 8000 varsayımı
# yanlışsa buradaki sabit onun yerine güncellenmeli.
_DEFAULT_MAX_COMPLETION_TOKENS = 3500
_MIN_MAX_COMPLETION_TOKENS = 1024  # 413'ten sonra küçültmenin tabanı (çeviri parçası bunun altına sığmaz)

# Kısa yanıtlı çağrıların (ad taraması, bölüm özeti, başlık, paragraf düzeltmesi) yanıt payı. Groq'un
# OTPM denetiminde sınır 1000 ve "Requested", max_completion_tokens'ı aşmıyor. Eski taban 1024'tü: bir
# çeviriden sonra on token'lık çağrı da "Requested 1024" ile reddediliyordu (180 işçi logundaki OTPM
# retlerinde en sık değer, 45 kez) ve anahtar 1-15 dk kilitleniyordu. Bölüm özeti yazılamayan sekiz
# koşunun dördünde bu ret vardı.
SMALL_OUT = 960
_MIN_CALLER_OUT = 128

# Akıl yürütme açık çağrılar (reasoning_effort "none" değil): düşünme token'ları yanıt payından yer, yani
# pay düşünme + yanıt kadar olmalı. Üst sınır bu; çağıran ayarlar (bkz. translate.review_max_out).
REASONING_MAX_COMPLETION_TOKENS = 10240


def _reasoning_kwargs(model: str, reasoning_effort: str) -> dict:
    """Düşünme açıkken Qwen'e reasoning_format="parsed" gider: düşünme message.reasoning'e ayrılır, yanıt
    yalnızca cevaptır. Varsayılan "raw"da düşünme <think> etiketleriyle yanıtın içine yazılıyor; pay
    düşünürken biterse kapanmamış etiket gerçek yanıt sanılabiliyordu (bkz. strip_reasoning). gpt-oss bu
    parametreyi desteklemiyor (düşünmeyi zaten ayrı verir); "none"da hiçbir şey değişmez. extra_body: eski
    groq paketinde de çalışsın diye (bilinmeyen anahtar TypeError olurdu)."""
    if reasoning_effort != "none" and model.startswith("qwen/"):
        return {"extra_body": {"reasoning_format": "parsed"}}
    return {}


# Groq'un iki ayrı token hatası var ve ikisinin iletisinde de "tokens per minute" geçiyor:
#   413  "Request too large ... (TPM): Limit 8000, Requested 9734, please reduce your message size"
#        -> istek TEK BAŞINA dakikalık sınırdan büyük; Requested = istem + max_completion_tokens.
#   429  "Rate limit reached ... (TPM): Limit 8000, Used 6830, Requested 2520. Please try again in 9.5s"
#        -> o dakikanın payı dolmuş; birkaç saniye sonra aynı istek geçer.
# Gerçek üretim hatası (knh-3, 24 Aralık 2026): eski denetim "tokens per minute" görünce 429'u da
# "çok büyük" sayıyordu. Hiç beklenmeden dört anahtar birkaç saniyede tükendi, yanıt payı 1024'e
# (çevirinin sığmadığı bir bütçeye) indi, parça atlandı ve zincir durdu; oysa istem 1750 ve
# 1024 ile sığıyordu. Artık sayılara bakılıyor: yalnızca Requested > Limit "çok büyük"tür.
_TOKEN_NUMBERS_RE = re.compile(r"Limit\s+(\d+)(?:,\s*Used\s+(\d+))?,\s*Requested\s+~?(\d+)")
_FIT_MARGIN = 64  # sohbet şablonu vb. için pay

# OTPM 413 (knh-3 logları, 24 Aralık 2026): hesabın son yanıtlarından çıkan tahmin 1000'i aşıyor. Çeviri
# parçasında payı küçültmek işe yaramıyor (yanıt ~1.600 token; aynı key 3500 ve 1750 payla ikisinde de
# "Requested 1123"), yeni açılmış key 5'te de görüldü (günlük payla ilgisi yok) ve bir dakikalık dinlenme
# çoğu zaman yetmiyor. İlk OTPM'de key bir dakika dinlenir, aynı key yine OTPM verirse uzun kilitlenir;
# diğer hesaplar da kilitliyse çağrı AllKeysLockedError ile çıkar ve kuyruk kendini sonraya kurar. Kısa
# yanıtlı çağrılar buraya hiç düşmemeli (bkz. SMALL_OUT).
OTPM_COOLDOWN = 60  # saniye
OTPM_LONG_LOCK = 900  # saniye

# Diğer hatalar (Aralık 2026): eskiden her biri 30 sn arayla SONSUZA dek aynı key'de yeniden deneniyordu.
# Geçersiz/iptal edilmiş bir anahtar (401) ya da var olmayan model (404) işi 20 dakikalık zaman
# aşımına kadar kilitler, kendini yeniden tetiklemeyen işçi zinciri koparırdı.
AUTH_LOCK = 6 * 3600  # 401/403: o anahtar bu süre kullanılmaz, diğerlerine geçilir
MAX_TRANSIENT_ERRORS = 5  # 5xx/ağ hatası: bu kadar denemeden sonra "sonra yeniden dene"
TRANSIENT_RETRY_SECONDS = 300
_ORG_RE = re.compile(r"org_[A-Za-z0-9]+")


def _token_numbers(err):
    """Groq token hatasındaki (Limit, Used, Requested); yoksa None. Used yalnızca 429'da olur."""
    m = _TOKEN_NUMBERS_RE.search(str(err))
    if not m:
        return None
    limit, used, requested = m.groups()
    return int(limit), (int(used) if used else None), int(requested)


# Hangi pay: "(TPM)", "(TPD)", "(RPM)" ... Groq bazen beklenmedik bir payla da 413 veriyor (knh-3,
# 24 Aralık: aynı çağrıda "Limit 7000" ile "Limit 1000" yan yana); hangisi olduğu logda görünsün.
_BUCKET_RE = re.compile(r"\(([A-Z]{2,6})\):\s*Limit")


def _numbers_note(err) -> str:
    """Loga eklenecek kısa not: ' (TPM: Limit 8000, Requested 9734)'. Kuruluş kimliği yazılmaz."""
    nums = _token_numbers(err)
    if not nums:
        return ""
    limit, used, requested = nums
    used_part = f", Used {used}" if used is not None else ""
    m = _BUCKET_RE.search(str(err))
    bucket = f"{m.group(1)}: " if m else ""
    return f" ({bucket}Limit {limit}{used_part}, Requested {requested})"


def _is_too_large_error(err) -> bool:
    nums = _token_numbers(err)
    if nums:
        limit, _used, requested = nums
        return requested > limit
    msg = str(err)
    if getattr(err, "status_code", None) == 413 or "Error code: 413" in msg:
        return True
    return "reduce your message size" in msg


def _bucket(err) -> str:
    """İletideki pay adı ("TPM", "ITPM", "OTPM", "TPD" ...); yoksa ""."""
    m = _BUCKET_RE.search(str(err))
    return m.group(1) if m else ""


def _shrunk_max_out(err, max_out: int) -> int:
    """413'ten sonra denenecek yanıt payı; sığacak pay yoksa 0.

    Groq bu modelde payı ikiye ayırıyor (knh-3 logları, 24 Aralık 2026): ITPM (yalnızca istem,
    Limit 7000) ve OTPM (yanıt, Limit 1000). ITPM'de yanıt payını küçültmek hiçbir şey değiştirmez
    (eskiden pay 3500'den 1432'ye beş adımda inip her adımda aynı 413'ü alıyordu): hemen vazgeçilir,
    çağıran parçayı böler. OTPM buraya hiç gelmez: call() key'i dinlendirir (bkz. OTPM_COOLDOWN).
    Birleşik TPM'de Requested = istem + yanıt payı; yeni pay istemin gerçek boyutundan hesaplanır."""
    bucket = _bucket(err)
    if bucket == "ITPM":
        return 0
    nums = _token_numbers(err)
    if nums and nums[2] > nums[0] and nums[2] >= max_out:
        fit = nums[0] - (nums[2] - max_out) - _FIT_MARGIN
        return fit if fit >= _MIN_MAX_COMPLETION_TOKENS else 0
    if max_out > _MIN_MAX_COMPLETION_TOKENS:
        return max(max_out // 2, _MIN_MAX_COMPLETION_TOKENS)
    return 0


def call(clients: list, key_index: list, system_msg: str, user_msg: str,
         temperature: float = 0.2, reasoning_effort: str = "none",
         max_out: int | None = None, retries: int = MAX_EMPTY_RETRIES,
         model: str = MODEL) -> str | None:
    """
    Groq'a system+user mesajı gönder, rate limit'e göre key rotasyonu yap.
    Dönen çıktıyı clean_output() ile temizleyerek döndür.

    Model: qwen/qwen3.8-27b (Eylül 2026 itibarıyla — Groq, qwen3.6-27b'yi
    kaldırıp bunu önerdiği için değiştirildi; bkz. aşağıdaki not).
    reasoning_effort="none" hâlâ geçerli ve Groq'ta bu model için
    varsayılan da zaten "none" (Qwen'in kendi native varsayılanı "xhigh"
    olsa da Groq API'si bunu override ediyor) — bu yüzden bu parametrede
    ekstra bir değişiklik gerekmedi. reasoning_effort="none" (varsayılan): gpt-oss ailesi
    HER ZAMAN akıl yürütür ve bu KAPATILAMAZ (en düşük ayarında bile
    ("low") gizlice bir miktar "düşünme" token'ı harcar) — bu yüzden
    gpt-oss-120b'de "low" bile TPM/kesik-yanıt sorunlarını tam çözememişti.
    Qwen3.6 ailesinde ise reasoning_effort="none" akıl yürütmeyi GERÇEKTEN
    ve TAMAMEN kapatıyor — çeviri gibi çok adımlı mantık gerektirmeyen bir
    görev için bütçenin tamamı görünür çıktıya ayrılıyor. Nadiren daha
    derin akıl yürütme gerektiren bir çağrı olursa çağıran taraf
    reasoning_effort="low"/"medium"/"high" geçebilir (Qwen bu seviyeleri
    de destekliyor).

    NOT (Temmuz 2026): Model openai/gpt-oss-120b'den qwen/qwen3.6-27b'ye
    değiştirildi — Groq'un kendisi bu modeli, kaldırılan
    llama-3.3-70b-versatile'ın yerine öneriyor; Artificial Analysis'e göre
    Groq'taki en yüksek zeka puanına sahip model ve çok dilli/yaratıcı
    yazımda güçlü. gpt-oss-120b ile yaşanan bazı çeviri kalitesi sorunları
    (örn. "hatched" kelimesinin "yumurtlamış" diye ters çevrilmesi gibi
    anlam kaymaları) bu değişiklikle azalması bekleniyor — kesin olarak
    doğrulanmadı, gerçek kullanımda izlenmeli.

    NOT (Eylül 2026): qwen3.6-27b'den qwen3.8-27b'ye geçildi — Groq
    qwen3.6-27b'yi e-posta ile deprecate edip bunu önerdi. Qwen'in kendi
    yayınladığı ölçümlerde 3.8, 3.6'ya göre kodlama/ajan görevlerinde
    belirgin şekilde daha iyi (bağımsız doğrulanmadı) ve bağlam penceresi
    çok daha geniş (262K, YaRN ile 1M'e kadar) — bu proje için pratik
    etkisi muhtemelen düşük çünkü bölüm başına gönderilen metin zaten bu
    sınırların çok altında. Aynı mimari aile (dense 27B, görsel+metin),
    API arayüzü ve reasoning_effort davranışı aynı kaldı; tek gerekli
    değişiklik model string'iydi.

    Model boş yanıt döndürürse VEYA yanıt token limiti yüzünden yarıda
    kesilirse (finish_reason == "length") (MAX_EMPTY_RETRIES kez tekrar
    denendikten sonra hâlâ öyleyse) "" DEĞİL None döner. Bu, çağıran kodun
    boş/eksik bir "başarılı" sonuçla var olan içeriği yanlışlıkla ezmesini
    önlemek içindir — çağıranlar None kontrolü yapıp orijinal içeriği
    korumalı.

    Hesabın TPM limiti tek bir isteğin talep ettiği (prompt + max tokens)
    boyuttan küçükse (413/"too large"), önce SIRADAKİ key'e (varsa) AYNI
    max_completion_tokens ile geçilir — birden fazla key farklı Groq
    hesaplarından geliyorsa bu genelde tek başına yeterlidir, çünkü her
    hesabın kendi bağımsız TPM penceresi vardır. Tüm key'ler aynı boyutta
    413 verirse (ya da tek key varsa) ancak o zaman max_completion_tokens
    küçültülüp TÜM key'lerle baştan denenir; _MIN_MAX_COMPLETION_TOKENS'a
    inmesine rağmen hâlâ reddediliyorsa None döner (30 dakika boşuna
    döngüye girmek yerine).

    NOT (Eylül 2026, ikinci bulgu): "sıradaki denenmemiş key" seçimi
    SADECE tried_at_this_size'a bakıyordu, o key'in o an gerçek bir
    rate-limit kilidi (locked_until) taşıyıp taşımadığına bakmıyordu.
    Kilitli bir key seçilirse döngünün başındaki "if locked_until > now"
    fallback'i devreye girip listede ilk AÇIK key'e dönüyordu — bu da
    tried_at_this_size'ı tamamen görmezden gelip aynı (az önce 413 vermiş)
    key'e geri sarıyordu. Sonuç: diğer key'lere hiç sıra gelmeden aynı
    key ile sonsuz 413 döngüsü (küçültme adımına da hiç ulaşılmıyordu).
    Düzeltme: "untried" artık hem bu boyutta denenmemiş HEM DE o an kilitli
    OLMAYAN key'lerle sınırlı.
    """
    empty_retries = 0
    # max_out: çağıranın beklediği yanıt boyutuna göre başlangıç payı (yoksa varsayılan). Model
    # takılıp (görünmez akıl yürütme döngüsü gibi) boşa token ürettiğinde kayıp bu payla sınırlı kalır;
    # yanıt sığmazsa bir kez tam payla yeniden denenir. shrunk: pay 413 yüzünden küçültüldü mü.
    # Düşünme açıkken pay düşünme + yanıttır: üst sınır daha yüksek (bkz. REASONING_MAX_COMPLETION_TOKENS).
    thinking = reasoning_effort != "none"
    cap = REASONING_MAX_COMPLETION_TOKENS if thinking else _DEFAULT_MAX_COMPLETION_TOKENS
    max_out = min(int(max_out), cap) if max_out else _DEFAULT_MAX_COMPLETION_TOKENS
    max_out = max(max_out, _MIN_CALLER_OUT)
    extra_kwargs = _reasoning_kwargs(model, reasoning_effort)
    shrunk = False
    transient_errors = 0
    # no_think: model görünür hiçbir şey yazmadan payı bitirdiyse sonraki istek Qwen'in düşünmeyi
    # kapatan anahtarıyla gider (bkz. finish_reason == "length" dalı).
    no_think = False
    tried_at_this_size = set()
    while True:
        now = time.time()
        available = [c for c in clients if c["locked_until"] <= now]
        if not available:
            wait = max(int(min(c["locked_until"] for c in clients) - now), 1)
            if wait > MAX_ACCEPTABLE_WAIT:
                raise AllKeysLockedError(wait)
            print(f"Tüm keyler limit dışı. {wait}s bekleniyor...")
            time.sleep(wait)
            continue

        idx = key_index[0] % len(clients)
        if clients[idx]["locked_until"] > now:
            for i, c in enumerate(clients):
                if c["locked_until"] <= now:
                    idx = i
                    key_index[0] = i
                    break

        info = clients[idx]
        try:
            response = info["client"].chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_msg + ("\n\n/no_think" if no_think else "")},
                ],
                temperature=temperature,
                max_completion_tokens=max_out,
                reasoning_effort=reasoning_effort,
                **extra_kwargs,
            )
            key_index[0] = (idx + 1) % len(clients)
            info.pop("otpm_strikes", None)
            _note_usage(model, response)
            choice = response.choices[0]
            raw = choice.message.content
            finish_reason = getattr(choice, "finish_reason", None)

            if finish_reason == "length":
                # Model, görünür yanıtı bitirmeden token bütçesini tüketti
                # (genellikle gizli reasoning token'ları yüzünden). raw dolu
                # olabilir ama cümle ortasında kesilmiş olabilir — bunu
                # sessizce "tamamlanmış" gibi kabul ETME.
                think = len(getattr(choice.message, "reasoning", None) or "")
                spent = getattr(getattr(response, "usage", None), "completion_tokens", None)
                detail = (f", görünmez akıl yürütme {think} karakter" if think else "") + \
                         (f", {spent} yanıt token'ı" if isinstance(spent, int) else "")
                print(f"  Uyarı: model yanıtı yarıda kesildi (finish_reason=length, "
                      f"key {info['id']}, ham uzunluk: {len(raw or '')}{detail})")
                _note_waste(model, response)
                visible = strip_reasoning(raw or "").strip()
                if thinking:
                    # Düşünme açıkken kesilen yanıt yeniden GÖNDERİLMEZ: her deneme payın tamamını yeniden
                    # görünmez düşünmeye yakar (knh-3, 24 Aralık 2026: "low" 2048 ve 3500 token'ı düşünüp
                    # tek satır yazamadı, pay büyütülünce kayıp ikiye katlandı). Kayıp tek payla sınırlı
                    # kalır; çağıran vazgeçer ya da düşünmeden dener.
                    why = ("düşünme payın tamamını yedi, görünür yanıt yok" if not visible
                           else "yanıt düşünmeden sonra yarıda kesildi")
                    print(f"  Hata: {why} (reasoning_effort={reasoning_effort}, pay {max_out}) — "
                          f"yeniden denenmiyor, bu çağrı ATLANIYOR.")
                    return None
                if shrunk:
                    # Pay TPM yüzünden küçültülmüştü: aynı payla yeniden denemek aynı yerde keser,
                    # yalnızca dakikalık payı tüketir. Parça atlanır, çağıran böler.
                    print(f"  Hata: yanıt küçültülmüş paya ({max_out} token) sığmadı — "
                          f"bu parça ATLANACAK (üzerine yazılmayacak).")
                    return None
                # Görünür kısım boşsa (yalnızca kapanmamış <think> geldiyse de) düşünmeye dalmış demektir.
                if not visible:
                    # Görünür tek kelime yazmadan payı bitirdi: model reasoning_effort="none"a rağmen
                    # düşünmeye dalmış. knh-3'te (Aralık 2026) aynı parça art arda 2-4 hesapta
                    # 3.500 token boş döndü; payı büyütmek ya da aynısını tekrarlamak işe yaramıyor,
                    # her deneme ~9 bin token yakıyordu. Bir kez /no_think ile denenir, yine olursa
                    # vazgeçilir; çağıran parçayı böler (kısa metin bu döngüye daha az giriyor).
                    if not no_think:
                        no_think = True
                        print("  Model görünür bir şey yazmadan payı bitirdi — düşünmeyi kapatan "
                              "/no_think ile bir kez daha deneniyor.")
                        continue
                    print("  Hata: /no_think ile de görünür yanıt gelmedi — bu parça ATLANACAK "
                          "(üzerine yazılmayacak).")
                    return None
                if max_out < _DEFAULT_MAX_COMPLETION_TOKENS:
                    # Çağıran payı bilerek küçük başlatmıştı (beklenen yanıt boyutu); tahmin tutmadı.
                    # Kısa çağrı önce OTPM'e takılmayan en büyük paya, o da yetmezse tam paya çıkar.
                    max_out = SMALL_OUT if max_out < SMALL_OUT else _DEFAULT_MAX_COMPLETION_TOKENS
                    print(f"  Yanıt tahmin edilen paya sığmadı — {max_out} token payla yeniden deneniyor.")
                    continue
                empty_retries += 1
                if empty_retries <= retries:
                    wait = 5 * empty_retries
                    print(f"  Kesik yanıt — {wait}s sonra tekrar deneniyor "
                          f"({empty_retries}/{retries})...")
                    time.sleep(wait)
                    continue
                print(f"  Hata: yanıt yine kesildi ({empty_retries}. kez) — "
                      f"içerik korunacak, bu parça ATLANACAK (üzerine yazılmayacak).")
                return None

            if not raw or not raw.strip():
                print(f"  Uyarı: model boş yanıt döndürdü (key {info['id']})")
                _note_waste(model, response)
                if thinking:
                    # Düşünüp boş yanıt: yeniden göndermek düşünmeyi yeniden öder (bkz. kesilme dalı).
                    print("  Hata: düşünmeden sonra yanıt boş — yeniden denenmiyor, bu çağrı ATLANIYOR.")
                    return None
                empty_retries += 1
                if empty_retries <= retries:
                    wait = 5 * empty_retries
                    print(f"  Boş yanıt — {wait}s sonra tekrar deneniyor "
                          f"({empty_retries}/{retries})...")
                    time.sleep(wait)
                    continue
                print(f"  Hata: yanıt yine boş ({empty_retries}. kez) — "
                      f"içerik korunacak, bu parça ATLANACAK (üzerine yazılmayacak).")
                return None
            result = clean_output(raw)
            if not result:
                print(f"  Uyarı: clean_output sonrası boş — ham uzunluk: {len(raw)}")
                print(f"  Ham başlangıç: {raw[:200]!r}")
                _note_waste(model, response)
                if thinking:
                    print("  Hata: yanıtta düşünmeden başka bir şey yok — yeniden denenmiyor, bu çağrı ATLANIYOR.")
                    return None
                empty_retries += 1
                if empty_retries <= retries:
                    wait = 5 * empty_retries
                    print(f"  {wait}s sonra tekrar deneniyor "
                          f"({empty_retries}/{retries})...")
                    time.sleep(wait)
                    continue
                print(f"  Hata: yanıt yine boş ({empty_retries}. kez) — "
                      f"içerik korunacak, bu parça ATLANACAK (üzerine yazılmayacak).")
                return None
            return result
        except Exception as e:
            if _is_too_large_error(e):
                note = _numbers_note(e)
                if _bucket(e) == "ITPM":
                    # İstem tek başına girdi sınırını aşıyor; hesaplar aynı sınırda, anahtar gezmek
                    # ve yanıt payını küçültmek boşa istek harcar. Çağıran böler / vazgeçer.
                    print(f"  Hata: istem girdi sınırını aşıyor (413{note}) — bu parça ATLANIYOR.")
                    return None
                if _bucket(e) == "OTPM":
                    # Pay küçültülmez (bkz. OTPM_COOLDOWN notu). Key'in ikinci OTPM'si: günlük payı
                    # bitmek üzere, uzun kilitlenir. Başarılı yanıt sayacı sıfırlar.
                    info["otpm_strikes"] = info.get("otpm_strikes", 0) + 1
                    wait = OTPM_COOLDOWN if info["otpm_strikes"] == 1 else OTPM_LONG_LOCK
                    info["locked_until"] = time.time() + wait
                    key_index[0] = (idx + 1) % len(clients)
                    print(f"  Uyarı: key {info['id']} yanıt payı sınırında (413{note}) — {wait}s "
                          f"kilitlendi, aynı payla başka hesaba geçiliyor.")
                    continue
                tried_at_this_size.add(idx)
                now2 = time.time()
                untried = [i for i in range(len(clients))
                           if i not in tried_at_this_size and clients[i]["locked_until"] <= now2]
                if untried:
                    key_index[0] = untried[0]
                    print(f"  Uyarı: key {info['id']} bu boyut için TPM'e sığmadı (413{note}) — "
                          f"aynı max_completion_tokens ile başka bir hesaba geçiliyor.")
                    continue
                # Kalan key'ler ya bu boyutta zaten denendi ya da şu an rate-limit ile kilitli
                # (kilidin açılmasını beklemek dakikalar/saatler sürebilir) — küçültmeye geçiyoruz.
                # Hatadaki sayılar varsa yeni pay istemin gerçek boyutundan hesaplanır; istem tek
                # başına sınıra dayanıyorsa boşuna 1024'e inip kesik yanıt üretmek yerine parça
                # hemen atlanır (çağıran böler ya da sonra yeniden dener).
                tried_at_this_size = set()
                new_out = _shrunk_max_out(e, max_out)
                if new_out:
                    max_out = new_out
                    shrunk = True
                    print(f"  Uyarı: istek TPM limiti için çok büyük (413{note}) — TÜM "
                          f"key'lerde başarısız, max_completion_tokens {max_out}'a "
                          f"düşürülüp hemen tekrar deneniyor.")
                    continue
                print(f"  Hata: istem bu sınırla (TPM{note}) en az {_MIN_MAX_COMPLETION_TOKENS} "
                      f"token'lık yanıt payı bırakmıyor. Bu metin parçası ya da bağlamı tek "
                      f"başına çok uzun ya da Groq hesaplarının TPM tavanı (bkz. Groq konsolu > "
                      f"Settings > Billing) çok düşük. Bu parça ATLANIYOR.")
                return None
            if isinstance(e, RateLimitError):
                # 429: dakikalık ya da günlük pay dolmuş — beklenir, küçültülmez (bkz. yukarıdaki
                # _TOKEN_NUMBERS_RE notu).
                wait = _parse_retry_seconds(e)
                print(f"Key {info['id']} rate limit! {wait}s kilitlendi.{_numbers_note(e)}")
                info["locked_until"] = time.time() + wait
                key_index[0] = (idx + 1) % len(clients)
                continue
            status = getattr(e, "status_code", None)
            detail = _ORG_RE.sub("org_…", str(e))[:300]
            if status in (401, 403):
                print(f"Key {info['id']} reddedildi ({status}: anahtar geçersiz ya da yetkisiz) — "
                      f"{AUTH_LOCK // 3600} saat kullanılmayacak, diğer hesaplara geçiliyor.")
                info["locked_until"] = time.time() + AUTH_LOCK
                key_index[0] = (idx + 1) % len(clients)
                continue
            if status in (400, 404, 422):
                # İstek ya da model geçersiz: hangi hesapta denense aynı yanıt gelir.
                print(f"Hata: istek kabul edilmedi ({status}): {detail} — bu istek ATLANIYOR.")
                return None
            transient_errors += 1
            if transient_errors > MAX_TRANSIENT_ERRORS:
                print(f"Hata: {MAX_TRANSIENT_ERRORS} denemede de geçmedi ({detail}) — "
                      f"{TRANSIENT_RETRY_SECONDS}s sonra yeniden denenecek.")
                raise AllKeysLockedError(TRANSIENT_RETRY_SECONDS)
            print(f"Hata: {detail} — 30s sonra tekrar deneniyor ({transient_errors}/{MAX_TRANSIENT_ERRORS})...")
            key_index[0] = (idx + 1) % len(clients)
            time.sleep(30)
