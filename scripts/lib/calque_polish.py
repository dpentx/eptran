"""
eptran — lib/calque_polish.py

Kalıp cilası: çeviri bitince yalnızca İngilizce kalıp taşıyan cümleler ("… tarafından", "… bir şekilde",
"-e sahip ol-", "görünüşe göre"; bkz. lib/style_metrics.py) topluca modele verilir ve kalıpsız yazdırılır.

NEDEN AYRI BİR ADIM (ölçüm, Aralık 2026): bu kalıplar hattın çıktısında 1000 kelimede ~3, elle düzeltilmiş
ciltlerde ~0,7. İsteme kural yazmak da örnek koymak da sonucu değiştirmedi (eval/README.md). Aynı modele tek
tek cümle gösterilince iş kolay: ne yapacağı belli, dikkati dağıtacak başka görev yok. Cilt başına ~180 cümle,
~20 bin token (çevirinin ~%2'si).

GÜVENLİK: model metne dokunmaz, cümle önerir; öneriyi kod denetler (check). Adlar, sayılar, tırnaklar ve
olumsuzluk sözcükleri aynı kalmalı, sözcüklerin çoğu korunmalı, uzunluk yakın olmalı, kalıp gerçekten
azalmalı. Biri tutmazsa o cümle olduğu gibi kalır. Yanıt gelmezse bölüm olduğu gibi kalır.
"""
import re
from collections import Counter

from . import groq_client as gc, style_metrics as sm, typography, unicode_cleaner

KINDS = ("TARAFINDAN", "SEKILDE", "SAHIP", "GORUNUSE")
BATCH = 12
MAX_SENTENCE = 400

_L = "A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû"
# Cümle sonu: noktalama + (kapanış tırnağı) + boşluk + büyük harf ya da açılış tırnağı. "Gel!” dedi" bölünmez.
_BOUNDARY = re.compile(rf"(?<!\bDr)(?<!\bSn)([.!?…]+[”’\"]?)\s+(?=[“‘\"—]?\s?[A-ZÇĞİÖŞÜÂÎÛ])")
_LINE = re.compile(r"^\s*(\d+)\s*[).:\-]\s*(.+?)\s*$")
_WORD = re.compile(rf"[{_L}]+")
_NEGATIVE = re.compile(r"\b(değil\w*|yok\w*|hiç\w*|asla|kimse\w*|hayır|ne)\b")
_CALQUE_WORDS = {"tarafından", "bir", "şekilde", "görünüşe", "göre", "sahip"}

SYSTEM = (
    "Sen Türkçe roman editörüsün. Aşağıdaki numaralı cümleler bir çeviriden ve her birinde İngilizceden kalma "
    "bir kalıp var. Her cümleyi o kalıbı kullanmadan, doğal Türkçeyle yeniden yaz:\n"
    "- \"… tarafından\": cümleyi etken kur. \"Kapı bekçi tarafından açıldı.\" → \"Kapıyı bekçi açtı.\"\n"
    "- \"… bir şekilde\": zarf ya da ikileme kullan. \"öfkeli bir şekilde baktı\" → \"öfkeyle baktı\"; "
    "\"üzgün bir şekilde\" → \"üzgün üzgün\"; \"açık bir şekilde\" → \"açıkça\".\n"
    "- \"-e sahip\": \"Güçlü bir sese sahipti.\" → \"Güçlü bir sesi vardı.\"\n"
    "- \"görünüşe göre\": \"anlaşılan\", \"belli ki\" ya da \"galiba\".\n"
    "Anlamı, kimin kime ne yaptığını, zamanı, olumsuzluğu ve tonu DEĞİŞTİRME. Kalıbın dışındaki sözcükleri olduğu "
    "gibi bırak; bir şey ekleme, çıkarma. Emin olamadığın cümleyi aynen yaz.\n"
    "Yanıt: her satırda numara ve cümle (\"1. …\"), başka hiçbir şey yazma."
)


def _lower(text: str) -> str:
    return text.replace("I", "ı").replace("İ", "i").lower()


def sentences(text: str) -> list:
    """[(başlangıç, bitiş)] — paragraf sınırını aşmayan cümle aralıkları."""
    out = []
    for para in re.finditer(r"[^\n]+", text):
        start, body = para.start(), para.group()
        pos = 0
        for m in _BOUNDARY.finditer(body):
            out.append((start + pos, start + m.end(1)))
            pos = m.end()
        out.append((start + pos, start + len(body)))
    return [(a, b) for a, b in out if text[a:b].strip()]


def calques(sentence: str) -> Counter:
    found = sm.count(sentence)[1]
    return Counter({k: found[k] for k in KINDS if found[k]})


def find(text: str) -> list:
    """Kalıp taşıyan cümlelerin aralıkları."""
    return [(a, b) for a, b in sentences(text)
            if b - a <= MAX_SENTENCE and not text[a:b].startswith(("#", "[")) and calques(text[a:b])]


def _names(sentence: str) -> set:
    """Cümle başı dışında büyük harfle başlayan sözcükler (ek almadan)."""
    found = set()
    for m in _WORD.finditer(sentence):
        before = sentence[:m.start()].rstrip()
        initial = not before or before[-1] in ".!?…“‘\"—:"
        if m.group()[0].isupper() and not initial and sentence[m.start() - 1:m.start()] not in ("’", "'"):
            found.add(_lower(m.group()))
    return found


def _stems(sentence: str) -> list:
    return [w[:4] for w in map(_lower, _WORD.findall(sentence)) if len(w) > 2 and w not in _CALQUE_WORDS]


def check(old: str, new: str):
    """Öneri kullanılabilir mi: None ya da reddetme nedeni."""
    if new == old:
        return "değişmedi"
    if sum(calques(new).values()) >= sum(calques(old).values()):
        return "kalıp duruyor"
    if not 0.55 <= len(new) / max(1, len(old)) <= 1.3:
        return "uzunluk"
    low_old, low_new = _lower(old), _lower(new)
    if any(n not in low_new for n in _names(old)) or any(n[:4] not in low_old for n in _names(new)):
        return "ad"
    if re.findall(r"\d+", old) != re.findall(r"\d+", new):
        return "sayı"
    if any(old.count(q) != new.count(q) for q in "“”[]*"):
        return "tırnak ya da işaret"
    if old.rstrip("”’\"")[-1:] != new.rstrip("”’\"")[-1:]:
        return "noktalama"
    if Counter(x[:4] for x in _NEGATIVE.findall(low_old)) != Counter(x[:4] for x in _NEGATIVE.findall(low_new)):
        return "olumsuzluk"
    stems = _stems(old)
    if stems and sum(1 for s in stems if s[:3] in {x[:3] for x in _stems(new)}) / len(stems) < 0.7:
        return "sözcükler"
    if unicode_cleaner.find_foreign_words(new):
        return "yabancı yazı"
    return None


def _match_case(old: str, new: str) -> str:
    """Cümle küçük harfle ya da tırnakla başlıyorsa öneri de öyle başlasın."""
    return new if old[:1].isupper() or not new[:1].isupper() or old[:1] in "“‘" else new[:1].lower() + new[1:]


def _ask(clients, key_index, batch: list) -> dict:
    user = "\n".join(f"{i}. {s}" for i, s in enumerate(batch, 1))
    reply = gc.call(clients, key_index, SYSTEM, user, temperature=0.2,
                    max_out=min(900, int(sum(map(len, batch)) / 2.2) + 80), retries=0)
    out = {}
    for line in (reply or "").splitlines():
        m = _LINE.match(line)
        if m and 1 <= int(m.group(1)) <= len(batch) and int(m.group(1)) not in out:
            out[int(m.group(1))] = typography.turkish(m.group(2))
    return out


def polish(text: str, clients: list, key_index: list, log=None) -> tuple:
    """(metin, Counter): "cila" uygulanan, "kaldı" reddedilen ya da yanıtsız kalan cümle sayısı.
    gc.AllKeysLockedError çağırana gider (review bekleyip dosyayı sürdürür)."""
    spans = find(text)
    done, edits = Counter(), []
    for i in range(0, len(spans), BATCH):
        batch = spans[i:i + BATCH]
        old = [typography.turkish(text[a:b]) for a, b in batch]
        new = _ask(clients, key_index, old)
        for n, ((a, b), before) in enumerate(zip(batch, old), 1):
            after = _match_case(before, new.get(n, before))
            why = check(before, after) if n in new else "yanıt yok"
            if log:
                log(before, after, why)
            done["kaldı" if why else "cila"] += 1
            if not why:
                edits.append((a, b, after))
    for a, b, after in reversed(edits):
        text = text[:a] + after + text[b:]
    return text, done
