"""
eptran — lib/style_metrics.py

KOTASIZ "çeviri kalıbı" ölçümü (LLM yok). İngilizceden birebir geçmiş beş Türkçe yapının sıklığı:

  * EGER: "if" → "eğer". Koşul eki çoğu zaman yeter ("gelirsen").
  * SAHIP: "have" → "-e sahip ol-". Türkçede çoğu zaman "-(s)I var" ("güçlü bir sesi var").
  * TARAFINDAN: edilgen "by" → "… tarafından". Çoğu zaman etken cümle daha doğal.
  * SEKILDE: "-ly" zarfı → "<sıfat> bir şekilde". Çoğu zaman "-ce/-ca" ya da zarf ("sessizce").
  * GORUNUSE: "apparently/it seems" → her yerde "görünüşe göre".

NEDEN BU BEŞİ (ayar, Aralık 2026): elle düzeltilmiş beş cilt (knh-1, 02, 11, 12, 15) ile hattın ham
çıktısı (knh-02'nin ilk hâli, 11, 12, 15 ve yeni hatla çevrilen knh-3) karşılaştırıldı. Toplamda ham
metinde 1000 kelimede 4,1 (cilt başına 3,9–4,5), düzeltilmişte 0,7 (0,4–0,9). Bölüm bölüm de ayırıyor:
1000 kelimede 2,5 ve üstü ham bölümlerin %88'i (107/121), düzeltilmişlerin %3'ü (4/132). Ölçüye bilerek
ALINMAYANLAR:

  * Yakın kelime tekrarı: aynı sözcüğün 15 kelimelik pencerede yinelenmesi ham ve düzeltilmiş
    metinde aynı sıklıkta (1000 kelimede ~8; ikilemeler hariç), üçlü tekrar ve art arda aynı sözcükle
    biten cümleler de öyle. Yani düzeltmeyi ayırt etmiyor, dedektörü yanlış alarm üretirdi.
    "yavaş yavaş", "ters ters" gibi ikilemeler düzeltilmiş metinde DAHA çok (doğal Türkçe).
  * Eşanlamlı tercihleri (sadece/yalnızca, tüm/bütün, diğer/öteki, garip/tuhaf, oldukça/epey):
    düzeltme bunları da değiştirdi, ama bu tek kişinin sözcük zevki. Düzeltilmiş metin de kendi
    seçtiğini aynı sıklıkla kullanıyor (hamda "sadece" 1000 kelimede ~3,1; düzeltilmişte "yalnızca" ~3).
  * "tuhaf bir şekilde" ("oddly"): iki tarafta da aynı sıklıkta, doğal deyim.

DANIŞMANLIKTIR: tek bir kullanım hata değildir; sayılar ciltleri ve prompt değişikliklerini
karşılaştırmak içindir (bkz. scripts/style_report.py). Rapor herkese açık PR'a düştüğü için metin
alıntılanmaz, yalnızca sayılar yazılır.
"""
import re
from collections import Counter

_LETTERS = "a-zçğıöşüâîû"
_WORD = re.compile(rf"[{_LETTERS}]+(?:'[{_LETTERS}]+)?")   # "jinshi'nin" tek kelime

KINDS = {
    "EGER": "“eğer” (koşul eki çoğu zaman yeter)",
    "SAHIP": "“-e sahip ol-” (çoğu zaman “-(s)I var”)",
    "TARAFINDAN": "“… tarafından” (çoğu zaman etken cümle daha doğal)",
    "SEKILDE": "“… bir şekilde” (sıfatla; çoğu zaman “-ce/-ca” zarfı)",
    "GORUNUSE": "“görünüşe göre”",
}

_EGER = re.compile(r"\beğer\b")
# "-e sahip ol-": "güce sahip olmak", "bilgiye sahipti", "sahip olduğu her şey". "sahip çık-" (korumak)
# ve "ev sahibi" gibi kullanımlar bu biçimlere uymaz.
_SAHIP = re.compile(rf"\bsahip\s+ol[{_LETTERS}]*|\bsahipti[{_LETTERS}]*|\bsahiptir[{_LETTERS}]*")
_TARAF = re.compile(rf"\b([{_LETTERS}]+)\s+tarafından\b")
# Önceki sözcük yön/yan bildiriyorsa edilgen değil: "öbür tarafından", "doğu tarafından".
_TARAF_SIDE = frozenset("öbür bir her arka ön sağ sol doğu batı kuzey güney iç dış üst alt yan öte karşı "
                        "diğer o bu şu kendi".split())
_SEKILDE = re.compile(rf"\b([{_LETTERS}]+)\s+bir\s+şekilde\b")
# Önceki sözcük bunlardansa "somehow" anlamında ("ama bir şekilde") ya da doğal deyim ("tuhaf bir şekilde").
_SEKILDE_OK = frozenset("tuhaf garip ama ve yine ancak fakat de da ki bunu onu şunu her o bu şu öyle böyle "
                        "aynı ne nasıl hâlâ belki".split())
_GORUNUSE = re.compile(r"\bgörünüşe\s+göre\b")

MIN_WORDS = 300   # daha kısa bölümde (ön/arka sayfa, ara bölüm) yoğunluk anlamsız dalgalanır

# Ayar sayıları (1000 kelimede, beş yapının toplamı; bölüm ortalaması değil, cilt toplamı üzerinden).
# Yalnızca sayı: metin repoya girmez.
REFERENCE = {
    "ham": 4.1,           # hattın ham çıktısı: knh-02 (ilk hâl), 11, 12, 15, 3 — cilt başına 3,9–4,5
    "duzeltilmis": 0.7,   # elle düzeltilmiş: knh-1, 02, 11, 12, 15 — cilt başına 0,4–0,9
}


def _lower(text: str) -> str:
    return text.replace("I", "ı").replace("İ", "i").lower()


def count(text: str) -> tuple:
    """(kelime sayısı, Counter{tür: adet}) — metin Türkçe gövde (başlıksız) olmalı."""
    low = _lower(text).replace("’", "'")
    found = Counter()
    found["EGER"] = len(_EGER.findall(low))
    found["SAHIP"] = len(_SAHIP.findall(low))
    found["TARAFINDAN"] = sum(1 for m in _TARAF.finditer(low) if m.group(1) not in _TARAF_SIDE)
    found["SEKILDE"] = sum(1 for m in _SEKILDE.finditer(low) if m.group(1) not in _SEKILDE_OK)
    found["GORUNUSE"] = len(_GORUNUSE.findall(low))
    return len(_WORD.findall(low)), found


def density(words: int, found: Counter) -> float:
    """1000 kelimede toplam kalıp sayısı."""
    return 1000.0 * sum(found.values()) / words if words else 0.0


def _body(text: str) -> str:
    from lib import chapter_format
    return chapter_format.parse_chapter("000.txt", text)[1]


def book_stats(chapters: list) -> dict:
    """chapters: [(no, kaynak_başlığı, metin)] (consistency_report._read_chapters biçimi).
    Döner: {"words", "found", "density", "chapters": [(no, kelime, yoğunluk, found)], "skipped"}."""
    from lib import boilerplate
    total_words, total, rows, skipped = 0, Counter(), [], 0
    for no, title, text in chapters:
        if boilerplate.is_boilerplate_title(title or ""):
            skipped += 1   # çevirmen notu, telif sayfası: hikâye metni değil
            continue
        words, found = count(_body(text))
        if words < MIN_WORDS:
            skipped += 1
            continue
        total_words += words
        total.update(found)
        rows.append((no, words, density(words, found), found))
    return {"words": total_words, "found": total, "density": density(total_words, total),
            "chapters": rows, "skipped": skipped}


def _fmt(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def render(stats: dict, top: int = 5) -> str:
    head = "#### Çeviri kalıpları (kotasız)"
    if not stats["chapters"]:
        return ""
    lines = [head, "",
             f"_İngilizceden birebir geçen beş yapı {len(stats['chapters'])} bölümde 1000 kelimede "
             f"**{_fmt(stats['density'])}** kez geçiyor (hattın önceki ciltlerinde ~{_fmt(REFERENCE['ham'])}, "
             f"elle düzeltilmiş ciltlerde ~{_fmt(REFERENCE['duzeltilmis'])}). Tek bir kullanım hata değildir; "
             f"sayı ciltleri karşılaştırmak içindir._", ""]
    for kind, label in KINDS.items():
        n = stats["found"][kind]
        if n:
            lines.append(f"- {label}: {n}")
    worst = sorted(stats["chapters"], key=lambda r: -r[2])[:top]
    if worst:
        lines.append("- En yoğun bölümler: " + ", ".join(f"{no} ({_fmt(d)})" for no, _, d, _ in worst))
    return "\n".join(lines)


def section(chapters: list) -> str:
    """Tutarlılık raporuna eklenecek bölüm; ölçülecek bölüm yoksa boş dizgi."""
    return render(book_stats(chapters))
