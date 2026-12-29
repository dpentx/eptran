"""
Çeviri Hafızası (Translation Memory)

Her kitap için output/<slug>/memory.json dosyasında tutulur:
  - characters : {"John": "John", "the innkeeper": "hancı"}
  - terms       : {"mana": "mana", "grimoire": "büyü kitabı"}
  - style_notes : "Anlatıcı kısa, kuru cümleler kullanıyor..."
  - summaries   : ["Bölüm 1: ...", "Bölüm 2: ..."]

İlk bölümden otomatik çıkarılır; her bölümün başında sözlükte olmayan yeni adlar eklenir
(learn_new_names).
"""
import json
import re
import os
import time

from . import groq_client as gc
from . import ner
from .ner import representative_sample

MEMORY_FILE = "memory.json"

_EXTRACT_SYSTEM = """Sen bir çeviri editörüsün. Sana verilen İngilizce metni analiz et ve aşağıdaki JSON formatında çıktı üret. SADECE JSON döndür, başka hiçbir şey ekleme:

{
  "characters": {"İngilizce isim veya lakap": "Türkçede kullanılacak karşılık"},
  "terms": {"özel terim": "Türkçe karşılık"},
  "style_notes": "Anlatıcının tonu, cümle yapısı, dikkat edilmesi gereken özellikler hakkında 1-2 cümle"
}

Kurallar:
- Kişi adları genellikle olduğu gibi korunur (John → John)
- Kültüre özgü terimler, büyü/güç adları, unvanlar önemlidir
- style_notes kısa ve net olsun"""

_LEARN_SYSTEM = """Sen bir çeviri editörüsün. Sana bir İngilizce roman bölümünden, çeviri
sözlüğünde henüz olmayan sözcükler ve geçtikleri birer cümle verilecek. Bunlardan özel isim
(kişi, yer, kurum, eser adı, unvan, takma ad) ya da kurgu dünyasına özgü terim olanları seç ve
Türkçe karşılıklarıyla JSON olarak döndür. SADECE JSON döndür, başka hiçbir şey ekleme:
{"characters": {"İsim": "Türkçe karşılığı"}, "terms": {"terim": "Türkçe karşılığı"}}

Kurallar:
- Adı cümlede geçtiği tam hâliyle yaz (sözcük cümlede "Amber Hall"un parçasıysa "Amber Hall").
- Kişi adları genellikle olduğu gibi kalır (Lo-en → Lo-en).
- Ünlem, ses yansıması, sıradan sözcük, cümle başı zarf gibi özel isim olmayanları DÖNDÜRME.
- Hiçbiri özel isim değilse: {"characters": {}, "terms": {}}"""

SUMMARY_OUT = 400  # 1-2 cümle; sığmazsa gc.call payı kendisi büyütür
_SUMMARY_SYSTEM = (
    "Sana verilen Türkçe çeviri metninin 1-2 cümlelik özetini yaz. "
    "Önemli olayları ve karakterleri belirt. "
    "SADECE özeti döndür, başka hiçbir şey ekleme."
)


# Hafızada tutulacak tek izin verilen alanlar
# alt_basliklar: çok parçalı bölümlerin Türkçe başlıkları (lib/chapter_titles.fix_part_marker);
# yalnızca başlık tutarlılığı için, prompta girmez.
_ALLOWED_KEYS = {"characters", "terms", "style_notes", "summaries", "alt_basliklar"}


def _sanitize(memory: dict) -> dict:
    """Model tarafından eklenen izinsiz alanları temizle (örn. book_info)."""
    return {k: v for k, v in memory.items() if k in _ALLOWED_KEYS}


def _memory_path(output_dir: str) -> str:
    return os.path.join(output_dir, MEMORY_FILE)


def load(output_dir: str) -> dict:
    """Hafızayı diskten yükle, yoksa boş yapı döndür. İzinsiz alanları temizler."""
    path = _memory_path(output_dir)
    if not os.path.exists(path):
        return {"characters": {}, "terms": {}, "style_notes": "", "summaries": []}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    data = _sanitize(data)
    # Eksik alanları tamamla
    data.setdefault("characters", {})
    data.setdefault("terms", {})
    data.setdefault("style_notes", "")
    data.setdefault("summaries", [])
    return data


def save(output_dir: str, memory: dict) -> None:
    """Hafızayı diske kaydet. İzinsiz alanları filtrele."""
    path = _memory_path(output_dir)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(_sanitize(memory), f, ensure_ascii=False, indent=2)


def extract_from_source(source_text: str, clients: list, key_index: list) -> dict:
    """
    İlk bölümün kaynak (İngilizce) metninden hafıza çıkar.
    Karakter, terim ve stil notlarını döndürür.
    """
    # Baş+orta+son örnekleme — bkz. ner.representative_sample docstring'i.
    # Bu bölüm ilk parçadan çok daha uzunsa (çok parçalı), sadece baştan
    # bakmak sonradan tanıtılan karakterleri/üslup ipuçlarını kaçırabilirdi.
    sample = representative_sample(source_text, max_chars=8000)
    raw = gc.call(clients, key_index, _EXTRACT_SYSTEM, sample, temperature=0.1)
    time.sleep(1)

    try:
        # JSON bloğunu temizle (gc.call boş yanıtta None döndürebilir)
        raw = (raw or "").strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        data = json.loads(raw)
        result = {
            "characters": data.get("characters", {}),
            "terms": data.get("terms", {}),
            "style_notes": data.get("style_notes", ""),
            "summaries": [],
        }
        return _sanitize(result)
    except json.JSONDecodeError:
        print("  Hafıza çıkarılamadı (JSON parse hatası), boş başlanıyor.")
        return {"characters": {}, "terms": {}, "style_notes": "", "summaries": []}


def _merge_new_entries(memory: dict, raw: str):
    """Modelin JSON yanıtındaki karakter/terimleri hafızaya YALNIZCA eksikse ekler; var olan hiçbir
    kayıt (otomatik, seri sözlüğü ya da elle düzeltilmiş) değiştirilmez/silinmez. Döner:
    (hafıza, eklenen anahtarlar)."""
    raw = (raw or "").strip()
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    try:
        new_data = _sanitize(json.loads(m.group(0) if m else raw))
    except (json.JSONDecodeError, AttributeError):
        print("  Hafıza güncellenemedi (JSON parse hatası), mevcut korunuyor.")
        return memory, set()
    added = set()
    for section in ("characters", "terms"):
        entries = new_data.get(section)
        if not isinstance(entries, dict):
            continue
        target = memory.setdefault(section, {})
        for k, v in entries.items():
            if isinstance(k, str) and k.strip() and isinstance(v, str) and k not in target:
                target[k] = v
                added.add(k)
    if added:
        print(f"  Hafızaya {len(added)} yeni kayıt eklendi (mevcutlar korundu): "
              + ", ".join(sorted(added)[:12]))
    return memory, added


def learn_new_names(memory: dict, source_text: str, clients: list, key_index: list,
                    source_title: str = None):
    """Bölümün kaynak metnindeki, sözlükte olmayan özel ad/terimleri hafızaya ekler (çeviriden
    ÖNCE). Döner: (hafıza, eklenen anahtarlar).

    source_title verilirse ve bölüm telif sayfası, çevirmen notları gibi öykü dışı bir sayfaysa
    (chapter_titles.learns_names) tarama yapılmaz, istek de atılmaz: oradaki adlar hafızayı kirletip
    sonraki ciltlere taşınıyordu.

    Adaylar LLM'siz bulunur (ner.candidate_names); aday yoksa istek atılmaz, varsa modele
    yalnızca adaylar ve geçtikleri birer cümle gider. Eskiden bölüm başında NER (16 bin
    karakterlik örnek, ~4 bin token) ve bölüm sonunda "yeni adları bul" (bütün sözlük + 6 bin
    karakter, ~3 bin token) olmak üzere iki çağrı vardı; ikincisi çeviriden SONRA çalıştığı için
    bölümün kendisi yeni adların kaydedilen karşılığını göremiyordu. Birleştirme setdefault'la:
    var olan kayıt asla değişmez (knh-11'de "Vice Minister Lu" üç bölümde üç karşılığa dönüşmüştü)."""
    if source_title is not None:
        from .chapter_titles import learns_names
        if not learns_names(source_title):
            print("  Öykü dışı sayfa (telif, notlar vb.) — yeni ad taraması atlandı.")
            return memory, set()
    candidates = ner.candidate_names(source_text, memory)
    if not candidates:
        print("  Sözlükte olmayan ad adayı yok — istek atılmadı.")
        return memory, set()
    lines = "\n".join(f"- {word}: «{sentence}»" for word, sentence in candidates.items())
    print(f"  Sözlükte olmayan {len(candidates)} aday: {', '.join(list(candidates)[:12])}")
    raw = gc.call(clients, key_index, _LEARN_SYSTEM, lines, temperature=0.1, max_out=gc.SMALL_OUT)
    time.sleep(1)
    if not raw:
        print("  Yeni ad yanıtı alınamadı, hafıza olduğu gibi.")
        return memory, set()
    return _merge_new_entries(memory, raw)


def add_summary(memory: dict, chapter_title: str, translated_text: str,
                clients: list, key_index: list) -> dict:
    """Bölüm özetini hafızaya ekle. Boilerplate bölümleri atla."""
    from . import boilerplate as bp

    # Başlık boilerplate ise özet ekleme
    if bp.is_boilerplate(chapter_title):
        print(f"  Özet atlandı (boilerplate başlık): {chapter_title[:60]}")
        return memory

    # Baş + orta + son: eskiden yalnızca ilk 3000 karakter gidiyordu ve 4 bin kelimelik bir bölümün
    # özeti ilk ~%12'sini anlatıyordu; özetler sonraki bölümlerin çevirisine hikâye bağlamı olarak
    # girdiği için olay sonuçları hiç görünmüyordu. Boyut (ve maliyet) aynı.
    sample = representative_sample(translated_text, max_chars=3000)

    # Çevrilmiş metin de büyük ölçüde boilerplate ise atla
    cleaned_sample = bp.clean(sample)
    if len(cleaned_sample) < 200:
        print(f"  Özet atlandı (boilerplate içerik): {chapter_title[:60]}")
        return memory

    summary = gc.call(clients, key_index, _SUMMARY_SYSTEM, cleaned_sample, temperature=0.1,
                      max_out=SUMMARY_OUT)
    time.sleep(1)
    if not summary:
        print(f"  Özet alınamadı (model boş yanıt döndürdü): {chapter_title[:60]}")
        return memory
    memory["summaries"].append(f"{chapter_title}: {summary}")
    # Son 5 özeti tut — context window'u şişirme
    memory["summaries"] = memory["summaries"][-5:]
    return memory


MAX_HITAP_LINES = 12


# Kaynak metinler (J-Novel Club vb.) tipografik kesme işareti (’) kullanıyor, sözlük anahtarları
# ise çoğunlukla düz (') yazılıyor ("Lahan's Brother", "En'en"). Eskiden bu anahtarlar hiçbir
# parçada eşleşmiyor, karşılıkları ve hitap satırları bağlama hiç girmiyordu.
_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})


def _fold(text: str) -> str:
    """Eşleştirme biçimi: büyük/küçük harf ve kesme işaretinin biçimi fark etmez."""
    return (text or "").translate(_APOSTROPHES).casefold()


def _mentions(source: str, name: str) -> bool:
    """Ad metinde sözcük olarak geçiyor mu ("Hao" "chaos" içinde, "Yoh" "Yohda" içinde sayılmaz)."""
    return bool(source) and bool(name) and _key_in(_fold(source), name)


def _key_in(source_cf: str, key: str) -> bool:
    """Sözlük anahtarı metinde bir sözcük olarak geçiyor mu (büyük/küçük harf duyarsız; çoğul
    -s/-es ve iyelik eki serbest: "eunuch" → "eunuchs", "Gyokuyou" → "Gyokuyou’s").
    source_cf _fold() ile hazırlanmış olmalı."""
    k = _fold(key).strip()
    if not k:
        return False
    return re.search(r"(?<!\w)" + re.escape(k) + r"(?:e?s)?(?!\w)", source_cf) is not None


def _note_anchor_sets(memory: dict):
    """Notları metne bağlayan adlar: (sözlük anahtarları, unvanlı anahtarların ad parçaları).
    "Consort Lihua" → anahtar "Consort Lihua", parçalar "Consort" ve "Lihua"."""
    full, parts = set(), set()
    for section in ("characters", "terms"):
        for key in (memory.get(section) or {}):
            if isinstance(key, str) and key.strip():
                full.add(key.strip())
    for section in ("characters", "terms"):
        for key in (memory.get(section) or {}):
            if not isinstance(key, str):
                continue
            for word in re.findall(r"[A-Za-z][\w'’-]*", key):
                if len(word) > 3 and word[:1].isupper() and word not in full:
                    parts.add(word)
    return full, parts


def _note_anchors(memory: dict) -> set:
    full, parts = _note_anchor_sets(memory)
    return full | parts


def _part_in(source_text: str, part: str) -> bool:
    """Ad parçası metinde BÜYÜK harfle, sözcük olarak geçiyor mu (iyelik/çoğul serbest)."""
    src = (source_text or "").translate(_APOSTROPHES)
    p = part.translate(_APOSTROPHES)
    return re.search(r"(?<!\w)" + re.escape(p) + r"(?:e?s)?(?!\w)", src) is not None


def _note_relevant(note: str, source_text: str, full: set, parts: set) -> bool:
    """Seri notu bu metinle ilgili mi: notun andığı adlardan biri metinde de geçiyorsa. Sözlükteki
    hiçbir adı anmayan genel bir not her zaman gösterilir.

    Sözlük anahtarı büyük/küçük harf duyarsız eşleşir ("consort" terimi); çok sözcüklü bir addan
    alınan parça ise yalnızca BÜYÜK harfle, yani ad olarak geçtiğinde sayılır. Gerçek üretim ölçümü
    (knh-3, Aralık 2026): "lady", "consort", "book", "general", "apothecary" gibi parçalar metinde
    küçük harfle hemen her yerde geçtiği için onlara bağlı notlar (291 token'lık seri adı notu,
    shogi notu, Gyokuyou'nun unvanı...) ilgisiz parçalara da giriyordu. Bu kural 11 gerçek parçada
    not bağlamını ~%20 küçülttü; düşen her notun metinde gerçekten karşılığı yoktu."""
    note_cf = _fold(note)
    mentioned_full = [a for a in full if _key_in(note_cf, a)]
    mentioned_parts = [a for a in parts if _key_in(note_cf, a)]
    if not mentioned_full and not mentioned_parts:
        return True
    source_cf = _fold(source_text)
    return (any(_key_in(source_cf, a) for a in mentioned_full)
            or any(_part_in(source_text, a) for a in mentioned_parts))


def relevant_entries(entries: dict, source_text: str | None) -> dict:
    """source_text verilmişse yalnızca anahtarı metinde geçen karşılıklar (sıra korunur)."""
    if not entries or source_text is None:
        return dict(entries or {})
    source_cf = _fold(source_text)
    return {k: v for k, v in entries.items() if isinstance(k, str) and _key_in(source_cf, k)}


def _row_in(text: str, row: dict) -> bool:
    """Hitap satırının iki tarafı da metinde geçiyor mu (Türkçe ad ya da kim_en/kime_en)."""
    return ((_mentions(text, row["kim"]) or _mentions(text, row.get("kim_en", "")))
            and (_mentions(text, row["kime"]) or _mentions(text, row.get("kime_en", ""))))


def hitap_lines(memory: dict, source_text: str | None = None) -> list:
    """Hitap tablosundan bu metne ilişkin satırlar. source_text verilirse yalnızca İKİ tarafı da
    metinde geçen çiftler (Groq'un TPM bütçesi dar; ilgisiz çiftler bağlamı şişirmesin).

    NOT (Aralık 2026): Tavan (MAX_HITAP_LINES) eskiden dosya sırasıyla doluyordu: tablonun başındaki
    Maomao/Jinshi satırları, iki adın parçanın farklı yerlerinde geçmesiyle bile yer kapıyor,
    gerçekten konuşan çiftin satırı sona kalıp düşüyordu. knh-5…8'in 356 parçasında aynı paragrafta
    birlikte geçen çiftlerin 463'ü (%18) bu yüzden düşüyordu; knh-8'in en sık hatası da hitaptı.
    Tavan aşılınca artık iki adın AYNI paragrafta geçtiği paragraf sayısı büyük olan satırlar
    seçiliyor (eşitlikte dosya sırası); düşen 463 → 213. Seçilenler dosya sırasıyla yazılır."""
    rows = [(i, row) for i, row in enumerate(memory.get("hitap") or [])
            if source_text is None or _row_in(source_text, row)]
    if source_text is not None and len(rows) > MAX_HITAP_LINES:
        paras = [p for p in source_text.split("\n\n") if p.strip()]
        score = {i: sum(1 for p in paras if _row_in(p, row)) for i, row in rows}
        keep = {i for i, _ in sorted(rows, key=lambda ir: (-score[ir[0]], ir[0]))[:MAX_HITAP_LINES]}
        rows = [(i, row) for i, row in rows if i in keep]
    lines = []
    for _, row in rows[:MAX_HITAP_LINES]:
        note = f" ({row['not']})" if row.get("not") else ""
        lines.append(f"{row['kim']} → {row['kime']}: {row['bicim']}{note}")
    return lines


def build_context(memory: dict, source_text: str | None = None, include_story: bool = True,
                  include_notes: bool = True) -> str:
    """
    Hafızayı translate/review prompt'larına eklenecek context string'e dönüştür.
    Boşsa boş string döner. source_text verilirse hitap tablosu o metne göre süzülür.
    include_story=False: önceki cilt özeti, stil notu ve bölüm özetleri eklenmez. Gözden geçirme
    (refine) ad/terim/ilişki hatası arar, akışı yeniden kurmaz; bu bölümler onun isteğini girdi
    sınırının (ITPM 7000) üstüne çıkarıp adımı sessizce atlatıyordu (knh-3, Aralık 2026).
    include_notes=False: seri notları da eklenmez. Notlar çevirmenin terim seçimleri içindir ve
    gözden geçirme isteğinin en büyük kalemiydi (knh-3'te parça başına ~1.200 token); gözden geçirme
    yalnızca dört somut hata türünü arar, düzelttiği cümlede ilk çevirinin terimlerine uyar.
    """
    hitap = hitap_lines(memory, source_text)
    # source_text verildiğinde (çevrilecek parça) yalnızca o metinde geçen karakter/terim
    # karşılıkları ve notlar gönderilir. Eskiden kitabın bütün sözlüğü her isteğe ekleniyordu:
    # knh-02'nin 18. bölümünde bağlam 8 bin karaktere ulaştı, istek Groq'un dakikalık token
    # sınırına (8000; istem + yanıt payı) hiçbir anahtarda sığmadı ve çeviri saatlerce durdu.
    chars = relevant_entries(memory.get("characters"), source_text)
    terms = relevant_entries(memory.get("terms"), source_text)
    notes = list(memory.get("series_notes") or []) if include_notes else []
    if source_text is not None and notes:
        anchor_full, anchor_parts = _note_anchor_sets(memory)
        notes = [n for n in notes if _note_relevant(n, source_text, anchor_full, anchor_parts)]
    story = include_story and any([memory.get("style_notes"), memory.get("summaries"),
                                   memory.get("onceki_cilt")])
    if not any([chars, terms, notes, hitap, story]):
        return ""

    parts = ["=== ÇEVİRİ HAFIZASI ==="]

    if chars:
        parts.append("Karakterler: " + ", ".join(f"{k} → {v}" for k, v in chars.items()))

    if terms:
        parts.append("Terimler: " + ", ".join(f"{k} → {v}" for k, v in terms.items()))

    if notes:
        # Seri glossary'sinden gelen, admin'in elle yazdığı notlar (bkz.
        # lib/series.py) — "X ile Y'yi karıştırma" türü uyarılar burada
        # modele doğrudan gösteriliyor, sadece isim eşlemesi değil.
        parts.append("Seri notları (dikkat et):")
        for note in notes:
            parts.append(f"  - {note}")

    if hitap:
        # Türkçede sen/siz ayrımı İngilizcede yok; model her parçada yeniden tahmin edip
        # kaydırıyordu. Seri dosyasındaki tablo bu yüzden açıkça veriliyor.
        parts.append("Hitap (konuşan → dinleyen: sen/siz; buna uy):")
        for line in hitap:
            parts.append(f"  - {line}")

    if include_story and memory.get("onceki_cilt"):
        prev = memory["onceki_cilt"]
        parts.append(f"Önceki cilt ({prev.get('slug', '')}) özeti: {prev.get('ozet', '')}")

    if include_story and memory.get("style_notes"):
        parts.append(f"Stil: {memory['style_notes']}")

    if include_story and memory.get("summaries"):
        parts.append("Önceki bölümler:")
        for s in memory["summaries"]:
            parts.append(f"  - {s}")

    parts.append("======================")
    return "\n".join(parts)
