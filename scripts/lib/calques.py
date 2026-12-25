"""
eptran — lib/calques.py

KOTASIZ düzeltme (LLM yok): gereksiz "eğer". Model her "if"i "eğer" diye yazıyor; Türkçede koşul eki
yeter ("Eğer gelirsen haber ver" → "Gelirsen haber ver").

NEDEN KODLA (ölçüm, Aralık 2026): elle düzeltilmiş beş ciltte ham çevirideki 303 "eğer"in 300'ü
kalkmış. İstemdeki "kalıpları kopyalama" kuralı ise işe yaramadı: kuralla çevrilen knh-04'te 1000 kelimede
3,92 kalıp var, kuralsız knh-3'te 4,00 (scripts/style_report.py). Kural istemden çıkarıldı, en sık ve en
güvenli kalıp burada düzeltiliyor. Ötekiler ("-e sahip ol-", "tarafından", "… bir şekilde") cümleyi yeniden
kurmayı gerektirir: kodla dokunulmaz, yalnızca sayılır (lib/style_metrics.py).

GÜVENLİK: "eğer" yalnızca aynı cümlede arkasından koşul eki ("-se/-sa", "ise", "olsaydı") geliyorsa silinir;
o zaman cümle dilbilgisi olarak eksiksiz kalır ve anlamı değişmez. Emin olunamayan yerde metne dokunulmaz.
"""
import re

_L = "A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû"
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


def drop_eger(text: str) -> str:
    """Koşul eki zaten duran cümlelerdeki "eğer"i siler. İdempotent; boş/None için girdiyi döner."""
    if not text or "ğer" not in text:
        return text
    out, pos = [], 0
    for m in _EGER.finditer(text):
        end = _SENTENCE_END.search(text, m.end())
        if not has_condition(text[m.end():end.start() if end else len(text)]):
            continue
        out.append(text[pos:m.start()])
        rest = m.end()
        if m.group(1) == "E" and text[rest:rest + 1] not in "“‘\"'":
            out.append(_upper_first(text[rest:rest + 1]))
            rest += 1
        pos = rest
    out.append(text[pos:])
    return "".join(out)
