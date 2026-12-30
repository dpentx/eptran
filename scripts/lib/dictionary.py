"""
Kademeli İngilizce kelime sözlüğü.

Lookup sırası:
  1. dictionary/learned_words.json  — kitaba özel öğrenilmiş mini sözlük
     (hızlı, küçük, repo'da version kontrollü)
  2. Büyük İngilizce sözlük (dwyl/english-words, ~370k kelime)
     — ilk ihtiyaçta indirilir, çalışma süresince bellekte tutulur,
       repo'ya commit edilmez (4MB şişirmemek için)

Bir kelime büyük sözlükte bulunursa sonuç mini sözlüğe yazılır —
bir dahaki sefere büyük sözlüğe hiç gidilmez.
"""
import json
import os
import urllib.request

LEARNED_PATH = "dictionary/learned_words.json"
BIG_WORDLIST_URL = (
    "https://raw.githubusercontent.com/dwyl/english-words/master/words_alpha.txt"
)
BIG_WORDLIST_CACHE = "/tmp/eptran_en_words_cache.txt"

# Büyük sözlük bir kez yüklenir, modül seviyesinde tutulur (process ömrü boyunca)
_big_wordlist_set = None
_learned_cache = None

# Hem İngilizce sözlükte hem Türkçede aynı (ya da neredeyse aynı) yazılışla,
# aynı anlamda GERÇEKTEN var olan kelimeler — bunlar review'da "İngilizce
# kalıntı" diye yanlış pozitif üretiyordu (bkz. is_english_word docstring'i).
# Bilinçli olarak küçük tutuluyor: sadece gerçek üretimde karşılaşılan,
# doğrulanmış kelimeler ekleniyor, "olabilir" diye tahmini kelime eklenmiyor.
_SHARED_TR_EN_WORDS = {
    "general",   # askeri rütbe; Shogi/satranç taşı adı olarak da kullanılıyor
    "beriberi",  # B1 vitamini eksikliği hastalığı — Türkçe tıpta da aynı ad
    # Aralık 2026: knh-8'in kitap PR'ını ("Kitap Bütünlük Kontrolü") bu dördü kırdı; dördü de
    # Türkçe metinde doğru kullanılmış Türkçe sözcük (TDK: program, mazur görmek, stabilize
    # etmek; kudzu bitki adı).
    "program",
    "mazur",
    "stabilize",
    "kudzu",
    # Yayımlanan knh-02/1 ve knh-6/7 metninde aynı sebeple işaretlenenler (TDK: minder, albinos).
    "minder",
    "albinos",
    # Büyük sözlük indirilebildiğinde knh-8'in ham ve düzeltilmiş metninde işaretlenenler
    # (TDK: alibi, feodal, malum, steno, ender; ginseng ve mahjong Türkçede de bu adla anılır).
    "alibi",
    "feodal",
    "malum",
    "steno",
    "ender",
    "ginseng",
    "mahjong",
    # knh-10 review'u (Aralık 2026): yayımlanan Kusuriya metninde (~5,9 MB) İngilizce kalıntı diye
    # işaretlenen ama hepsi doğru kullanılmış Türkçe sözcük ya da çekim (TDK: dobra, matara, jeton, burma,
    # villa, amber, pampas otu, engin, ultra, zinober; ses-ti, bol-du, galip-i, yirmi-lik, tart-ar, mor-du).
    "dobra",
    "matara",
    "jeton",
    "burma",
    "villa",
    "amber",
    "pampas",
    "sesti",
    "boldu",
    "galibi",
    "yirmilik",
    "tartar",
    "engin",
    "ultra",
    "zinober",
    "mordu",
}


def _load_learned() -> dict:
    """Mini sözlüğü diskten yükle, cache'le."""
    global _learned_cache
    if _learned_cache is not None:
        return _learned_cache
    if os.path.exists(LEARNED_PATH):
        with open(LEARNED_PATH, encoding="utf-8") as f:
            _learned_cache = json.load(f)
    else:
        _learned_cache = {}
    return _learned_cache


def _save_learned() -> None:
    """Mini sözlüğü diske yaz."""
    if _learned_cache is None:
        return
    os.makedirs(os.path.dirname(LEARNED_PATH), exist_ok=True)
    with open(LEARNED_PATH, "w", encoding="utf-8") as f:
        json.dump(_learned_cache, f, ensure_ascii=False, indent=2, sort_keys=True)


def _load_big_wordlist() -> set:
    """
    Büyük İngilizce sözlüğü yükle. Önce /tmp cache'ine bak,
    yoksa indir. Process içinde set olarak tutulur (O(1) lookup).
    """
    global _big_wordlist_set
    if _big_wordlist_set is not None:
        return _big_wordlist_set

    if os.path.exists(BIG_WORDLIST_CACHE):
        print("  Büyük sözlük /tmp cache'inden yükleniyor...")
        with open(BIG_WORDLIST_CACHE, encoding="utf-8") as f:
            _big_wordlist_set = set(line.strip().lower() for line in f if line.strip())
        return _big_wordlist_set

    print("  Büyük İngilizce sözlük indiriliyor (ilk kullanım, ~4MB)...")
    try:
        with urllib.request.urlopen(BIG_WORDLIST_URL, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
        with open(BIG_WORDLIST_CACHE, "w", encoding="utf-8") as f:
            f.write(raw)
        _big_wordlist_set = set(
            line.strip().lower() for line in raw.splitlines() if line.strip()
        )
        print(f"  Sözlük yüklendi: {len(_big_wordlist_set)} kelime.")
    except Exception as e:
        print(f"  Uyarı: büyük sözlük indirilemedi ({e}), boş set ile devam.")
        _big_wordlist_set = set()

    return _big_wordlist_set


def is_english_word(word: str) -> bool:
    """
    Kelime İngilizce sözlükte var mı?
    Önce mini (öğrenilmiş) sözlüğe bakar, yoksa büyük sözlüğe düşer,
    sonucu mini sözlüğe yazar.

    NOT (Ağustos 2026, gerçek üretim — knh-11): Bazı kelimeler HEM
    İngilizce sözlükte HEM de Türkçede aynı (ya da neredeyse aynı)
    yazılışla, aynı anlamda gerçekten var — "general" (askeri rütbe,
    Shogi taşı adı olarak da kullanılıyor), "beriberi" (B1 vitamini
    eksikliği hastalığı, Türkçe tıp literatüründe de aynı ad) gibi.
    Bunlar review'da "İngilizce kalıntı" diye YANLIŞ POZİTİF üretiyordu
    — gerçek üretimde "Altın General"/"Jade General" (Shogi taşları)
    ve "beriberi" (hastalık adı) böyle işaretlenmişti, oysa ikisi de
    zaten doğru Türkçe kullanımdı. _SHARED_TR_EN_WORDS bu tür bilinen
    ortak kelimeleri baştan eleyip büyük sözlüğe hiç sormuyor.
    """
    wl = word.lower().strip(".,;:!?\"'()[]")
    if not wl or not wl.isalpha():
        return False

    if wl in _SHARED_TR_EN_WORDS:
        return False

    learned = _load_learned()
    if wl in learned:
        return learned[wl]

    big = _load_big_wordlist()
    result = wl in big

    # Büyük sözlük indirilemediyse (boş küme) her kelime "İngilizce değil" çıkar; bu sonuç mini sözlüğe
    # YAZILMAMALI. Yazılınca kalıcı oluyor ve main'e de birleşiyordu. Bu yolla ya da review_fix'teki
    # koşulsuz mark_known'la learned_words.json'da "modest", "evening", "sweet", "waiting" gibi yüzü aşkın
    # gerçek İngilizce kelime False kalmış; knh-10'un ham çevirisindeki "Modest bir tuğla yapıydı" ne
    # review'da ne kitap PR'ının denetiminde yakalanmıştı.
    if big:
        learned[wl] = result
    return result


def mark_known(word: str, is_english: bool = False) -> None:
    """
    Bir kelimeyi mini sözlüğe elle işaretle.
    Örn: özel isimler ve terimler için is_english=False kaydedilir,
    böylece bir dahaki sefere İngilizce sanılmaz.
    """
    wl = word.lower().strip(".,;:!?\"'()[]")
    if not wl:
        return
    learned = _load_learned()
    learned[wl] = is_english


def flush() -> None:
    """Mini sözlükteki birikmiş değişiklikleri diske yaz. Bölüm/dosya sonunda çağrılır."""
    _save_learned()
