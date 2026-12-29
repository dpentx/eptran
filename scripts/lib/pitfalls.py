"""
eptran — lib/pitfalls.py

KİTAP/SERİ BAĞIMSIZ, GENEL çeviri tuzakları.

series.py'den farkı: series glossary'si BU KİTABA/SERİYE özel gerçekleri
(karakter isimleri, ilişkiler) tutar; bu modül ise HANGİ KİTAP OLURSA
OLSUN geçerli, Qwen'in tekrar tekrar düştüğü GENEL çeviri tuzaklarını
tutar (bkz. common_pitfalls.json'daki _meta alanı).

TASARIM İLKESİ — series.py ile AYNI: otomatik keşif OLUR, otomatik
YAZMA OLMAZ. Bu modül common_pitfalls.json'ı okuyup sistem prompt'una
ekler, ama TERSİNE hiçbir şey yapmaz — bir kitabın çevirisi bu dosyayı
kendiliğinden güncellemez. Yeni bir tuzak örüntüsü keşfedilirse
(genelde bir kitabın Gemini QA denetiminde tekrarlayan bir hata
görülünce), common_pitfalls.json'a ELLE eklenmesi gerekir.

NOT: build_context() ayrıca lib/fewshot.py'nin örnek bloğunu da (varsa)
sonuna ekler. translate.py zaten tek noktadan bu fonksiyonu çağırdığı
için few-shot desteği için translate.py'ye dokunmak gerekmedi.
"""

import json
import os
import re

from . import fewshot

PITFALLS_FILE = "common_pitfalls.json"


def _load_entries() -> list:
    path = fewshot.main_file(PITFALLS_FILE)
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return []
    return data.get("entries", [])


# Parçaya göre süzme (Aralık 2026). Liste her isteğe tamamen giriyordu (~1.300 token); 800-1.000
# kelimelik bir parçada 29 kayıttan çoğu zaman 3-6'sının kalıbı geçiyor. Ölçüm (knh-3'ün 43 parçası):
# ortalama ~370 token kalıyor. Kural bilerek gevşek, yani kaçırmaktansa fazla gösterir: kalıbın
# 4+ harfli anlamlı sözcüklerinden HERHANGİ biri (ekleriyle: glance → glanced, neigh → neighing)
# metinde geçiyorsa kayıt gösterilir; süzülecek sözcüğü olmayan kalıp ("let (oneself) go",
# "Boy!") her zaman gösterilir. Parantez içi açıklamalar ve yer tutucular (X, someone) sayılmaz.
_PATTERN_STOP = {"someone", "someone's", "oneself", "their", "this", "that", "with", "from", "into",
                 "what's"}


def _pattern_stems(alternative: str) -> list:
    alternative = re.sub(r"\([^)]*\)", " ", alternative)
    stems = []
    for w in re.findall(r"[A-Za-z][A-Za-z'’-]*", alternative):
        w = w.lower().strip("'’")
        if len(w) < 4 or w in _PATTERN_STOP:
            continue
        for suffix in ("ing", "ed", "es", "s"):
            if w.endswith(suffix) and len(w) - len(suffix) >= 4:
                w = w[: -len(suffix)]
                break
        stems.append(w)
    return stems


def entry_relevant(pattern: str, source_words: set) -> bool:
    """Kayıt bu metinle ilgili mi (bkz. yukarıdaki not). source_words: metnin küçük harfli sözcükleri."""
    alternatives = [a for a in (pattern or "").split(" / ") if a.strip()] or [pattern or ""]
    for alt in alternatives:
        stems = _pattern_stems(alt)
        if not stems:
            return True
        if any(word.startswith(stem) for stem in stems for word in source_words):
            return True
    return False


def entry_matches(entry: dict, source_text: str, words: set) -> bool:
    """Kayıt bu parçaya gösterilsin mi: 'match' (düzenli ifade) varsa ona, yoksa kalıbın sözcüklerine bakılır.
    'match' (Aralık 2026) gevşek süzgeçten çok daha dar: "by all rights" artık her "right"ta görünmez."""
    rx = entry.get("match")
    if rx:
        try:
            return re.search(rx, source_text.replace("’", "'"), re.MULTILINE) is not None
        except re.error:
            pass   # bozuk ifade kaydı saklamasın: gevşek süzgeç
    return entry_relevant(entry.get("pattern", ""), words)


def source_words(text: str) -> set:
    return set(re.findall(r"[a-z][a-z'’-]*", (text or "").lower()))


def _build_pitfalls_block(source_text: str | None = None) -> str:
    entries = _load_entries()
    if source_text is not None:
        words = source_words(source_text)
        entries = [e for e in entries if entry_matches(e, source_text, words)]
    if not entries:
        return ""

    lines = [
        "BİLİNEN GENEL ÇEVİRİ TUZAKLARI (farklı kitaplarda tekrar tekrar "
        "görülmüş hatalar — aşağıdaki örüntülerden biriyle karşılaşırsan "
        "'avoid' ile işaretlenen yanlışa DÜŞME, 'correct' ile verilen "
        "karşılığı kullan):"
    ]
    for entry in entries:
        pattern = entry.get("pattern", "").strip()
        avoid = entry.get("avoid", "").strip()
        correct = entry.get("correct", "").strip()
        if not pattern or not correct:
            continue
        if avoid:
            lines.append(f"- \"{pattern}\" → \"{avoid}\" DEĞİL, \"{correct}\"")
        else:
            lines.append(f"- \"{pattern}\" → \"{correct}\"")

    return "\n".join(lines)


def build_context(source_text: str | None = None, examples: bool = False) -> str:
    """
    common_pitfalls.json'daki genel tuzakları, sistem prompt'una eklenecek okunabilir bir blok olarak
    döner; examples=True ise fewshot.json'daki örnek çeviriler de eklenir (yalnızca çeviri çağrısında:
    gözden geçirme üslup değil hata arar, örnekler orada boşuna kota yer). İkisi de yoksa/boşsa ""
    döner (çağıran taraf zaten falsy kontrolü yapıyor). source_text verilirse tuzaklar süzülür.
    """
    blocks = [b for b in (_build_pitfalls_block(source_text), fewshot.build_context() if examples else "") if b]
    return "\n\n".join(blocks)
