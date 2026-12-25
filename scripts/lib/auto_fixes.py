"""
eptran — lib/auto_fixes.py

KOTASIZ düzeltmeler (LLM yok): modelin sistemli yaptığı ve doğrusu kaynağa bakınca kesin olan hatalar.
Çeviriden hemen sonra (translate.translate_chapter) ve kitap bitince bir kez daha (review.py) uygulanır;
ikincisi bu düzeltmeden önce çevrilmiş bölümleri de kapsar. İkisi de idempotenttir.

  * BAŞ SALLAMA: "She shook her head" → "başını salladı". Türkçede bu EVET demektir; "hayır" için "başını iki
    yana salladı" denir. Yedi ciltte (Aralık 2026) kaynakta bu hareketin geçtiği 89 paragrafın 80'inde ham
    çeviri "evet"e dönmüş, yalnızca ikisi doğruydu. Elle düzeltilmiş ciltlerde hepsi "iki yana" yapılmış.
    Kaynakla paragraf paragraf hizalanır; aynı paragrafta "nodded" da varsa sıraya bakılır, sıra belli
    değilse metne dokunulmaz.
  * EĞER: "if" her seferinde "eğer" olmuş; Türkçede koşul eki yeter ("Eğer gelirsen haber ver" → "Gelirsen
    haber ver"). Beş ciltte 303 "eğer"in 300'ü elle silinmişti. Yalnızca aynı cümlede arkasından koşul eki
    geliyorsa silinir: cümle eksiksiz kalır, anlam değişmez.

Yeni bir kural eklemeden önce ölç: kaynak ↔ ham çeviri çiftlerinde kaç kez geçiyor, kaçı gerçekten yanlış.
Cümleyi yeniden kurmayı gerektiren şey ("tarafından", "-e sahip ol-") buraya girmez.
"""
import os
import re
from collections import Counter

_L = "A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû"

# ---------------------------------------------------------------- baş sallama

_WHOSE = r"(?:(?:his|her|their|my|your|our|its|[a-z]+'s) )?(?:own )?"
_SHAKE = re.compile(rf"\b(?:shook|shak(?:e|es|en|ing)) {_WHOSE}heads?\b|\bshakes? of (?:the|his|her|their|my) heads?\b", re.I)
_NOD = re.compile(rf"\bnod(?:s|ded|ding)?\b|\b(?:bobbed|bobbing|dipped|dipping|inclined) {_WHOSE}heads?\b", re.I)
_BAS_SALLA = re.compile(rf"\b((?:[Bb]aş|[Kk]afa)[{_L}]*)((?: [{_L}]+){{0,3}}?) (sall[aı])")
# Arada bunlar varsa ya zaten doğrudur ya da sallanan şey baş değildir.
_ZATEN = re.compile(r"\b(?:yana|yanlara|olumsuz|hayır|ret|elini|ellerini|el|parmağını|kuyruğunu)\b", re.I)


def _head_events(source: str) -> list:
    """Kaynaktaki baş hareketleri, sırayla: "hayır" ya da "evet"."""
    found = [(m.start(), "hayır") for m in _SHAKE.finditer(source)]
    found += [(m.start(), "evet") for m in _NOD.finditer(source)]
    return [kind for _, kind in sorted(found)]


def _fix_group(events: list, pieces: list, idx: list) -> int:
    """Hizalanmış bir gruptaki Türkçe paragrafları (pieces[i], i ∈ idx) yerinde düzeltir."""
    if "hayır" not in events:
        return 0
    total = sum(len(_BAS_SALLA.findall(pieces[i])) for i in idx)
    if not total:
        return 0
    if len(events) == total:
        kinds = list(events)              # sıra birebir tutuyor
    elif "evet" not in events and total <= len(events):
        kinds = ["hayır"] * total
    else:
        return 0
    fixed, order = 0, iter(kinds)

    def swap(m):
        nonlocal fixed
        if next(order) != "hayır" or _ZATEN.search(m.group(2)):
            return m.group()
        fixed += 1
        return f"{m.group(1)}{m.group(2)} iki yana {m.group(3)}"

    for i in idx:
        pieces[i] = _BAS_SALLA.sub(swap, pieces[i])
    return fixed


def head_shakes(source: str, text: str) -> tuple:
    """(metin, düzeltme sayısı). source: aynı parçanın/bölümün İngilizcesi."""
    source = (source or "").replace("’", "'")
    if not text or not _SHAKE.search(source) or not _BAS_SALLA.search(text):
        return text, 0
    from . import source_checks as sc
    en = sc.paragraphs(source)
    pieces = re.split(r"(\n+)", text)      # çift sıradakiler paragraf, tek sıradakiler satır sonları
    body = [i for i in range(0, len(pieces), 2) if sc.paragraphs(pieces[i])]
    groups = sc.align(en, [pieces[i].strip() for i in body])
    if groups:
        n = sum(_fix_group(_head_events(" ".join(en[k] for k in e)), pieces, [body[k] for k in t]) for e, t in groups)
    else:
        n = _fix_group(_head_events(source), pieces, body)
    return "".join(pieces), n


# ---------------------------------------------------------------- eğer

# "eğer" + boşluk + bir kelime (ya da açılış tırnağı). "Eğer…" ve "Eğer, …" duraksamadır: dokunulmaz.
_EGER = re.compile(rf"(?<![{_L}’'])([Ee])ğer[ \t]+(?:ki[ \t]+)?(?=[“‘\"']?[{_L}])")
_SENTENCE_END = re.compile(r"[.!?…\n]")
_WORD = re.compile(rf"[{_L}]+(?:[’'][{_L}]+)?")
_KISI = r"(?:m|n|k|n[ıi]z|l[ae]r)?"
_KOSUL = re.compile(rf"(?:s[ae]{_KISI}|s[ae](?:l[ae]r[dt][ıi]|yd[ıi]{_KISI}))$")
# Koşul eki gibi biten ama koşul olmayan sık kelimeler.
_DEGIL = frozenset(
    # zamir, zarf ve sıfat
    "sen esen kimse kimsem kimsen herkes herkese neredeyse nedense nasılsa oysa esasen şahsen kısa devasa "
    "yüksek yasak tutsak aksak neyse "
    # ad (yalın ya da yönelme eki almış)
    "masa masam masan kasa kasam tasa tasam yasa asa basen kâse kese kesem elbise elbisem elbisen hisse hissem "
    "hissen ense ensem ensen cüsse cüssen vesvese hadise müessese kilise lise insan ihsan lisan nisan noksan "
    "seksen eksen desen aksan susam bağırsak sese nefese kafese hapse prense prensese adrese ofise polise meclise "
    "bahse süse herife makasa "
    # eylem (sıfat-fiil, geçmiş)
    "kesen esen basan susan kusan basa kusa asan".split())


def _lower(word: str) -> str:
    return word.replace("I", "ı").replace("İ", "i").lower()


def _upper_first(text: str) -> str:
    first = text[:1]
    return {"i": "İ", "ı": "I"}.get(first, first.upper()) + text[1:]


def has_condition(clause: str) -> bool:
    """Cümle parçasında koşul eki almış bir kelime var mı."""
    for m in _WORD.finditer(clause):
        word = _lower(m.group()).replace("'", "’")
        if word not in _DEGIL and _KOSUL.search(word):
            return True
    return False


def drop_eger(text: str) -> tuple:
    """(metin, silinen sayısı): koşul eki zaten duran cümlelerdeki "eğer"."""
    if not text or "ğer" not in text:
        return text, 0
    out, pos, n = [], 0, 0
    for m in _EGER.finditer(text):
        end = _SENTENCE_END.search(text, m.end())
        if not has_condition(text[m.end():end.start() if end else len(text)]):
            continue
        out.append(text[pos:m.start()])
        rest = m.end()
        if m.group(1) == "E" and text[rest:rest + 1] not in "“‘\"'":
            out.append(_upper_first(text[rest:rest + 1]))
            rest += 1
        pos, n = rest, n + 1
    out.append(text[pos:])
    return "".join(out), n


# ---------------------------------------------------------------- hepsi

def apply(source: str, text: str) -> tuple:
    """(metin, Counter{tür: adet}). Boş/None metinde olduğu gibi döner."""
    if not text:
        return text, Counter()
    text, heads = head_shakes(source, text)
    text, egers = drop_eger(text)
    return text, Counter({k: v for k, v in (("baş sallama", heads), ("eğer", egers)) if v})


def fix_book(slug: str, output_dir: str, originals_dir: str = "input/.originals") -> Counter:
    """output/<slug>/NNN*.txt dosyalarını yerinde düzeltir. Kaynak okunamazsa ya da bölüm sayısı tutmuyorsa
    yalnızca kaynak istemeyen düzeltme ("eğer") yapılır. Bir hata kitabı durdurmaz: çağıran yakalar."""
    from . import boilerplate, source_checks as sc
    names = sorted(f for f in os.listdir(output_dir) if re.match(r"^\d{3}.*\.txt$", f))
    en = sc.source_chapters(slug, originals_dir)
    total = Counter()
    for name in names:
        no, path = int(name[:3]), os.path.join(output_dir, name)
        chapter = en[no - 1] if 1 <= no <= len(en) else {}
        if boilerplate.is_boilerplate_title(chapter.get("title") or ""):
            continue
        with open(path, encoding="utf-8") as f:
            old = f.read()
        new, done = apply(chapter.get("text") or "", old)
        if new != old:
            with open(path, "w", encoding="utf-8") as f:
                f.write(new)
        total.update(done)
    return total


def describe(done: Counter) -> str:
    return ", ".join(f"{v} {k}" for k, v in done.items())
