"""
Çeviri Hafızası (Translation Memory)

Her kitap için output/<slug>/memory.json dosyasında tutulur:
  - characters : {"John": "John", "the innkeeper": "hancı"}
  - terms       : {"mana": "mana", "grimoire": "büyü kitabı"}
  - style_notes : "Anlatıcı kısa, kuru cümleler kullanıyor..."
  - summaries   : ["Bölüm 1: ...", "Bölüm 2: ..."]

İlk bölümden otomatik çıkarılır, sonraki bölümlerde güncellenir.
"""
import json
import re
import os
import time

from . import groq_client as gc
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

_UPDATE_SYSTEM = """Sen bir çeviri editörüsün. Sana verilen bölüm metninde geçen,
henüz bilinmeyen YENİ özel isim/terimleri bul. SADECE bunları JSON olarak
döndür, başka hiçbir şey ekleme. Zaten bilinen isimleri/terimleri tekrar
döndürme."""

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


def update_from_translation(memory: dict, source_text: str,
                             clients: list, key_index: list) -> dict:
    """
    Yeni bölümün KAYNAK (İngilizce) metninden YENİ karakter/terim
    bilgileri çıkar, mevcut hafızaya ekle.

    NOT (Ağustos 2026, ilk versiyon): Bu fonksiyon eskiden ÇEVRİLMİŞ
    (Türkçe) metni alıyordu. characters/terms sözlüğü "İngilizce isim →
    Türkçe karşılık" formatında olduğu için modelin elinde zaten
    Türkçeye çevrilmiş bir metin varken orijinal İngilizce isimleri
    çıkarması imkansızdı — model de Türkçe cümle parçalarını kendi
    kendine eşleyip hafızayı çöp kayıtlarla dolduruyordu. Kaynak
    (İngilizce) metni vermek modelin gerçek İngilizce isim/terimleri
    doğru çıkarmasını sağladı.

    NOT (Ağustos 2026, ikinci düzeltme): İlk düzeltmeden SONRA bile
    ayrı bir kararlılık sorunu vardı — fonksiyon her bölümde hafızanın
    TAMAMINI ("Mevcut hafıza: {...tüm dict...}") LLM'e gönderip "güncelle"
    diyor, dönen JSON'u DOĞRUDAN memory'nin yerine koyuyordu
    (`return updated`). Prompt'ta "mevcut kayıtları silme" yazsa da bu
    hiçbir yerde KOD SEVİYESİNDE zorlanmıyordu — model her defasında
    tüm sözlüğü yeniden ürettiği için, dokunması istenmeyen kayıtları
    bile "iyileştireyim" diye değiştirebiliyor ya da unutup düşürebiliyordu.
    Gerçek üretimde (knh-11) "Vice Minister Lu" üç farklı bölümde üç
    farklı Türkçe karşılığa dönüştü ("Lu Vekil Bakanı" → admin'in elle
    düzelttiği "Lu Bakan Vekili" → sonra kendiliğinden "Başbakan Yardımcısı
    Lu"), ve "pleasure district"/"wet nurse" gibi bazı terimler sözlükten
    tamamen KAYBOLDU — admin'in serie/kitaba özel düzeltmeleri de dahil,
    HİÇBİR kayıt güvende değildi.

    Artık model'e sadece YENİ (henüz bilinmeyen) karakter/terimleri
    bulmasını söylüyoruz, ve birleştirmeyi KOD içinde `setdefault` ile
    yapıyoruz — var olan bir anahtarın değeri ne olursa olsun (otomatik
    çıkarım, seri glossary'si, ya da admin'in elle düzelttiği bir kayıt)
    ASLA otomatik olarak değiştirilmiyor/silinmiyor. Bir çeviriyi
    düzeltmek artık her zaman bilinçli bir insan/seri-glossary
    kararı — bu fonksiyonun kendisi asla "düzeltme" yapmıyor, sadece
    eksik olanı tamamlıyor.
    """
    sample = representative_sample(source_text, max_chars=6000)
    known_chars = ", ".join(sorted(memory.get("characters", {}).keys())) or "(henüz yok)"
    known_terms = ", ".join(sorted(memory.get("terms", {}).keys())) or "(henüz yok)"
    user_msg = (
        f"Zaten bilinen karakterler (bunları TEKRAR döndürme): {known_chars}\n"
        f"Zaten bilinen terimler (bunları TEKRAR döndürme): {known_terms}\n\n"
        f"Yeni bölümün İNGİLİZCE kaynak metni:\n{sample}\n\n"
        f"SADECE yukarıdaki listelerde OLMAYAN, bu bölümde geçen yeni "
        f'özel isim/terimleri şu formatta JSON olarak döndür: '
        f'{{"characters": {{"İsim": "Türkçe karşılığı"}}, '
        f'"terms": {{"terim": "Türkçe karşılığı"}}}}. '
        f"Hiç yeni bir şey yoksa boş sözlüklerle döndür."
    )
    raw = gc.call(clients, key_index, _UPDATE_SYSTEM, user_msg, temperature=0.1)
    time.sleep(1)

    try:
        raw = (raw or "").strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        new_data = json.loads(raw)
        new_data = _sanitize(new_data)
    except json.JSONDecodeError:
        print("  Hafıza güncellenemedi (JSON parse hatası), mevcut korunuyor.")
        return memory

    # KRİTİK: sadece EKSİK olan anahtarları ekliyoruz — var olan hiçbir
    # kayıt (otomatik ya da elle girilmiş) bu fonksiyon tarafından asla
    # değiştirilmiyor/silinmiyor.
    added = 0
    for k, v in new_data.get("characters", {}).items():
        if k not in memory["characters"]:
            memory["characters"][k] = v
            added += 1
    for k, v in new_data.get("terms", {}).items():
        if k not in memory["terms"]:
            memory["terms"][k] = v
            added += 1
    if added:
        print(f"  Hafızaya {added} yeni kayıt eklendi (mevcutlar korundu).")
    return memory


def add_summary(memory: dict, chapter_title: str, translated_text: str,
                clients: list, key_index: list) -> dict:
    """Bölüm özetini hafızaya ekle. Boilerplate bölümleri atla."""
    from . import boilerplate as bp

    # Başlık boilerplate ise özet ekleme
    if bp.is_boilerplate(chapter_title):
        print(f"  Özet atlandı (boilerplate başlık): {chapter_title[:60]}")
        return memory

    sample = translated_text[:3000]

    # Çevrilmiş metin de büyük ölçüde boilerplate ise atla
    cleaned_sample = bp.clean(sample)
    if len(cleaned_sample) < 200:
        print(f"  Özet atlandı (boilerplate içerik): {chapter_title[:60]}")
        return memory

    summary = gc.call(clients, key_index, _SUMMARY_SYSTEM, cleaned_sample, temperature=0.1,
                      max_out=1024)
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


def hitap_lines(memory: dict, source_text: str | None = None) -> list:
    """Hitap tablosundan bu metne ilişkin satırlar. source_text verilirse yalnızca İKİ tarafı da
    metinde geçen çiftler (Groq'un TPM bütçesi dar; ilgisiz çiftler bağlamı şişirmesin)."""
    lines = []
    for row in memory.get("hitap") or []:
        if source_text is not None and not (
                (_mentions(source_text, row["kim"]) or _mentions(source_text, row.get("kim_en", "")))
                and (_mentions(source_text, row["kime"]) or _mentions(source_text, row.get("kime_en", "")))):
            continue
        note = f" ({row['not']})" if row.get("not") else ""
        lines.append(f"{row['kim']} → {row['kime']}: {row['bicim']}{note}")
        if len(lines) >= MAX_HITAP_LINES:
            break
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
