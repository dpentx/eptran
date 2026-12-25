"""
eptran — lib/calque_polish.py

Kalıp cilası: çeviri bitince yalnızca İngilizce kalıp taşıyan cümleler ("… tarafından", "… bir şekilde",
"-e sahip ol-", "görünüşe göre"; bkz. lib/style_metrics.py) topluca modele verilir ve kalıpsız yazdırılır.

NEDEN AYRI BİR ADIM (ölçüm, Aralık 2026): bu kalıplar hattın çıktısında 1000 kelimede ~3, elle düzeltilmiş
ciltlerde ~0,7. İsteme kural yazmak da örnek koymak da sonucu değiştirmedi (eval/README.md). Aynı modele tek
tek cümle gösterilince iş kolay: ne yapacağı belli, dikkati dağıtacak başka görev yok. Cilt başına ~180 cümle,
~20 bin token (çevirinin ~%2'si).

GÜVENLİK: model metne dokunmaz, cümle önerir; öneriyi kod denetler (check). Kalıp gerçekten azalmalı; adlar,
sayılar, tırnaklar ve olumsuzluk aynı kalmalı; yeni gelen her sözcük ya eskisinin başka bir çekimi olmalı
(kovulmuştu → kovmuştu) ya da o kalıp için izin verilen listede (ZARF, IKILEME, …). Liste şart: ilk denemede
model "netçe", "parlakça", "düzenli düzenli" gibi Türkçede olmayan zarflar uydurdu. Biri tutmazsa cümle olduğu
gibi kalır, yanıt gelmezse bölüm olduğu gibi kalır.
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
# "sakin ve nazik bir şekilde": iki sıfat ortak zarfa bağlı, tek sözcükle düzelmez; sorulmaz.
_PAIRED = re.compile(rf"[{_L}]+(?:,| ve| ama| veya) (?:[{_L}]+ )?[{_L}]+ bir şekilde")

_ADVERB = re.compile(r"(?:[cç][ae]|l[ae])$")
_ZAMIR = frozenset("o onu ona onun onlar onları bu bunu şunu beni bana benim seni sana senin bizi bize bizim sizi size "
                   "sizin kendisi kendisini kendini onda bunun".split())
_VAR = frozenset("var vardı varsa varmış vardır varken yok yoktu olan olur oldu olmuş olacak olsa olmasa".split())
_TAHMIN = frozenset("anlaşılan belli belliydi ki galiba herhalde demek meğer sanki".split())
# Türkçede yerleşik zarflar: elle düzeltilmiş ciltlerde geçenler ve yaygın olanlar.
ZARF = frozenset("""
açıkça hafifçe iyice sessizce kolayca kibarca yavaşça gizlice sıkıca kısaca akıllıca aptalca usulca huzursuzca
nazikçe acımasızca rahatça ustaca uysalca sertçe kabaca dostça çocukça istemsizce çaresizce düzgünce zarifçe
sinsice doğruca kayıtsızca beceriksizce düşmanca cesurca güzelce ifadesizce kusursuzca umursamazca topluca basitçe
gönülsüzce umutsuzca zekice düşüncesizce serbestçe hızlıca epeyce duygusuzca pervasızca cömertçe gereksizce
isteksizce küstahça dürüstçe sorunsuzca kahramanca bencilce alçakça zahmetsizce saygısızca sakince sabırsızca
masumca haince kurnazca vahşice çılgınca safça korkakça ürkekçe dikkatsizce dikkatlice açıktan kesintisizce
dikkatle özenle şaşkınlıkla hızla ustalıkla merakla öfkeyle telaşla güvenle kuvvetle hevesle neşeyle endişeyle
hayretle içtenlikle aceleyle keyifle bıkkınlıkla rahatlıkla gürültüyle titizlikle saygıyla ciddiyetle kararlılıkla
hüzünle hararetle kaygıyla güçlükle şiddetle inatla sevgiyle tereddütle hırsla memnuniyetle sevinçle dehşetle
coşkuyla hasretle gururla sıkıntıyla hayranlıkla sitemle hoşgörüyle sabırla şüpheyle kuşkuyla anlayışla incelikle
huzurla sinirle mahcubiyetle ilgiyle tutkuyla ısrarla sabırsızlıkla kinle minnetle soğukkanlılıkla umutla tiksintiyle
alayla iştahla zarafetle nezaketle heyecanla korkuyla acıyla üzüntüyle utançla şefkatle zevkle mutlulukla nefretle
kıskançlıkla başarıyla kolaylıkla samimiyetle cesaretle asaletle güçle zorlukla kesinlikle doğallıkla
""".split())
# "düşünceli düşünceli" gibi yinelenebilen sözcükler.
IKILEME = frozenset("""
ters ağır yavaş düşünceli şaşkın uzun açık ışıl pırıl parıl ciddi kolay sert derin ince sakin tedirgin üzgün dalgın
masum sıkı uslu tembel aptal manalı soğuk rahat hızlı uyuşuk sinirli gizli uykulu mahcup sersem anlamlı kırgın
utangaç hafif hüzünlü neşeli mutlu öfkeli kızgın bezgin bıkkın yorgun çaresiz sessiz umutsuz mahzun kederli kibar
nazik gergin endişeli telaşlı heyecanlı meraklı hevesli keyifli isteksiz kurnaz sinsi muzip imalı alaycı keyifsiz
kuru acı acele parlak
""".split())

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
    """Kalıp taşıyan ve sorulmaya değer cümlelerin aralıkları."""
    return [(a, b) for a, b in sentences(text)
            if b - a <= MAX_SENTENCE and not text[a:b].startswith(("#", "[")) and calques(text[a:b])
            and not _PAIRED.search(text[a:b])]


def _names(sentence: str) -> set:
    """Cümle başı dışında büyük harfle başlayan sözcükler (ek almadan)."""
    found = set()
    for m in _WORD.finditer(sentence):
        before = sentence[:m.start()].rstrip()
        initial = not before or before[-1] in ".!?…“‘\"—:"
        if m.group()[0].isupper() and not initial and sentence[m.start() - 1:m.start()] not in ("’", "'"):
            found.add(_lower(m.group()))
    return found


def _words(sentence: str) -> list:
    """Küçük harfli sözcükler; "Selin’in" → selin (kesmeden sonrası ektir)."""
    return [_lower(w) for w in _WORD.findall(re.sub(rf"[’'][{_L}]+", "", sentence))]


def _variant(a: str, b: str) -> bool:
    """İki sözcük aynı kökün çekimi olabilir mi: kovulmuştu/kovmuştu, açıldı/açtı, edilmişti/etmişti."""
    if a[:2] in ("et", "ed") and b[:2] in ("et", "ed"):
        return True
    same = 0
    for x, y in zip(a, b):
        if x != y:
            break
        same += 1
    return same >= 3 or (same == 2 and min(len(a), len(b)) <= 5)


def _allowed(kinds: Counter) -> frozenset:
    out = frozenset()
    if kinds["TARAFINDAN"] or kinds["SAHIP"]:
        out |= _ZAMIR
    if kinds["SAHIP"]:
        out |= _VAR
    if kinds["GORUNUSE"]:
        out |= _TAHMIN
    if kinds["SEKILDE"]:
        out |= ZARF | IKILEME
    return out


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
    removed = calques(old) - calques(new)
    a, b = _words(old), _words(new)
    if b.count("bir") != a.count("bir") - removed["SEKILDE"]:
        return "\"bir\" sayısı"
    allowed = _allowed(removed)
    for w in b:
        if w in a or w in allowed:
            continue
        if _ADVERB.search(w):
            return "zarf listede yok"      # "netçe", "parlakça": eskisinin çekimi gibi durur ama yok
        if not any(_variant(w, x) for x in a):
            return "yeni sözcük"
    if any(x == y and x not in IKILEME and (x, y) not in zip(a, a[1:]) for x, y in zip(b, b[1:])):
        return "ikileme"
    # Eski sözcüklerden en çok biri kaybolabilir (zarfa dönüşen sıfat gibi).
    if sum(1 for x in a if len(x) > 2 and x not in _CALQUE_WORDS and not any(_variant(x, w) or x == w for w in b)) > 1:
        return "eksik sözcük"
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
