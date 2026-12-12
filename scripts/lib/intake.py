"""
eptran — lib/intake.py

ÇEVİRİYE BAŞLAMADAN ÖNCE (translate.py, kitap dalı açılmadan) Gemini ile kitabı tanır:

  1. Hangi seriye ait? (series/<slug>.json'daki bilinen serilerle eşleşir; yoksa
     yeni bir seri slug'ı önerir.)
  2. Kaçıncı cilt? -> kitabın library uyumlu kısa adı: <önek>-<cilt> (örn. knh-2).
  3. İlk bölümlerden çeviri hafızası tohumu (memory.json: karakter, terim, üslup).

Tek bir Gemini isteğidir (günlük ücretsiz kota ~20 istek/proje olduğu için bilinçli
olarak az çağrı). FAIL-SOFT: Gemini anahtarı yoksa, kota bittiyse, yanıt bozuksa ya da
güven düşükse None döner ve translate.py eskisi gibi (dosya adından türetilmiş slug,
Groq ile hafıza çıkarma) devam eder.

TASARIM İLKELERİ (bkz. lib/series.py'deki knh-10 dersi):
- Mevcut bir seriyi OTOMATİK uygulamak (series/<slug>.json'ı hafızaya bindirmek) yalnızca
  güven "high" ise yapılır; aksi halde seri bilinmiyor sayılır.
- series/<slug>.json'a ASLA yazmaz. Hafıza tohumu yalnızca bu kitabın kendi
  memory.json'ına gider; seri glossary'si her çalıştırmada üstüne bindirilir (seri kazanır).
- Emin olmayan karakter/terim çevirisi orijinal bırakılır (prompt'ta istenir).
"""
import json
import os
import re

from . import boilerplate, series as series_lib
from .ner import representative_sample

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PREFIX_RE = re.compile(r"^[a-z]{2,6}$")
MAX_SLUG_LEN = 32
MAX_CHARACTERS = 40
MAX_TERMS = 30

_SYSTEM = """Sen bir kitap serisi editörüsün. Sana bir İngilizce kitabın (epub) metadata'sı,
dosya adı, bölüm başlıkları ve ilk bölümlerinden örnekler verilecek. Ayrıca "bilinen_seriler"
listesi var. Görevin:

1) series_slug: Kitap bilinen_seriler listesindeki bir seriye aitse O SERİNİN slug'ını aynen
   yaz. Listede yoksa ama bir serinin parçası olduğunu biliyorsan kısa, küçük harfli, ASCII,
   tire ayraçlı yeni bir slug uydur (örn. "mushoku-tensei"). Bağımsız tek kitapsa ya da
   emin değilsen null.
2) series_name: serinin bilinen adı (ya da null).
3) volume: cilt numarası, tam sayı. Emin değilsen null. Tahmin yürütme.
4) short_prefix: Yeni bir seri için 2-6 küçük harfli kısaltma (örn. "Kusuriya no Hitorigoto"
   için "knh"). Bilmiyorsan null.
5) confidence: "high" (seriyi ve cildi kesin biliyorsun), "medium" ya da "low".
6) characters: kitaptaki önemli karakterler, {"İngilizce ad": "Türkçede kullanılacak ad"}.
   Kişi adlarını olduğu gibi koru; emin olmadığın hiçbir adı çevirme. En fazla 40.
7) terms: dünyaya özgü terimler, unvanlar, yer adları: {"terim": "Türkçe karşılık"}.
   Karşılıktan emin değilsen terimi olduğu gibi bırak. En fazla 30.
8) style_notes: anlatıcının üslubu hakkında 1-2 kısa cümle.

SADECE şu JSON'u döndür, başka hiçbir şey ekleme:
{"series_slug": null, "series_name": null, "volume": null, "short_prefix": null,
 "confidence": "low", "characters": {}, "terms": {}, "style_notes": ""}"""


def _catalog() -> list:
    """series/*.json'dan bilinen seri listesi (slug, ad, takma adlar, kitap öneki)."""
    out = []
    for slug in series_lib._list_slugs():
        if "." in slug:  # *.suggested.json gibi yardımcı dosyalar
            continue
        try:
            with open(series_lib._path(slug), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        out.append({
            "slug": slug,
            "name": data.get("series", ""),
            "aliases": list(data.get("aliases", []) or []),
            "book_prefix": data.get("book_prefix") or None,
        })
    return out


def _sample(chapters: list, max_chapters: int = 3, per_chapter: int = 4000) -> str:
    parts = []
    for ch in chapters:
        title = ch.get("title", "")
        text = ch.get("text", "")
        if len(text) < 1500 or boilerplate.is_boilerplate_title(title):
            continue
        parts.append(f"### {title}\n{representative_sample(text, max_chars=per_chapter)}")
        if len(parts) >= max_chapters:
            break
    return "\n\n".join(parts)


def _valid_slug(s) -> bool:
    return isinstance(s, str) and len(s) <= MAX_SLUG_LEN and bool(SLUG_RE.match(s))


def _clean_map(d, limit: int) -> dict:
    if not isinstance(d, dict):
        return {}
    out = {}
    for k, v in d.items():
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
            out[k.strip()] = v.strip()
        if len(out) >= limit:
            break
    return out


def normalize(raw: dict, catalog: list, hint_series, taken: list) -> dict | None:
    """Gemini yanıtını doğrular. Hiçbir şey güvenilir değilse None döner."""
    if not isinstance(raw, dict):
        return None
    by_slug = {c["slug"]: c for c in catalog}
    confidence = str(raw.get("confidence", "low")).lower()

    series = None
    if hint_series:
        # Admin eşlik dosyası ya da metadata eşleşmesi zaten seri belirlemiş; Gemini'nin
        # farklı bir cevabına göre değiştirmiyoruz.
        series = hint_series
    else:
        cand = raw.get("series_slug")
        if _valid_slug(cand):
            if cand in by_slug:
                if confidence == "high":
                    series = cand
            elif confidence in ("high", "medium"):
                series = cand  # yeni seri (series/<slug>.json yok; sadece library klasörü adı olur)

    volume = raw.get("volume")
    if not (isinstance(volume, int) and not isinstance(volume, bool) and 1 <= volume <= 99):
        volume = None

    book_slug = None
    if series and volume:
        prefix = None
        entry = by_slug.get(series)
        if entry and _valid_slug(entry.get("book_prefix")):
            prefix = entry["book_prefix"]
        elif not entry and isinstance(raw.get("short_prefix"), str) and PREFIX_RE.match(raw["short_prefix"]):
            prefix = raw["short_prefix"]
        prefix = prefix or series
        cand_slug = f"{prefix}-{volume}"
        if _valid_slug(cand_slug) and cand_slug not in taken:
            book_slug = cand_slug

    memory = None
    characters = _clean_map(raw.get("characters"), MAX_CHARACTERS)
    terms = _clean_map(raw.get("terms"), MAX_TERMS)
    style = raw.get("style_notes") if isinstance(raw.get("style_notes"), str) else ""
    if characters or terms:
        memory = {"characters": characters, "terms": terms,
                  "style_notes": style.strip()[:400], "summaries": []}

    if not (series or book_slug or memory):
        return None
    return {"series": series, "volume": volume, "book_slug": book_slug,
            "series_name": raw.get("series_name") if isinstance(raw.get("series_name"), str) else None,
            "confidence": confidence, "memory": memory}


def _default_llm():
    """Gemini anahtarı varsa (system, user) -> str|None çağrılabilir, yoksa None."""
    from . import gemini_client as gem
    clients = gem.get_clients()
    if not clients:
        return None
    key_index = [0]

    def llm(system: str, user: str):
        try:
            return gem.call(clients, key_index, system, user, temperature=0.1)
        except gem.AllKeysExhausted:
            print("  Gemini günlük kotası tükenmiş, ön tanıma atlanıyor.")
            return None
    return llm


def run(chapters: list, book_meta: dict, filename: str, hint_series, taken: list,
        llm=None) -> dict | None:
    """Ana giriş noktası. llm testlerde verilir; None ise Gemini kullanılır."""
    if llm is None:
        llm = _default_llm()
        if llm is None:
            print("Gemini anahtarı yok, ön tanıma atlandı.")
            return None
    catalog = _catalog()
    payload = {
        "dosya_adi": filename,
        "epub_baslik": (book_meta or {}).get("title", ""),
        "epub_yazar": (book_meta or {}).get("author", ""),
        "bilinen_seriler": catalog,
        "bolum_basliklari": [c.get("title", "") for c in chapters[:60]],
        "ornek_metin": _sample(chapters),
    }
    raw_text = llm(_SYSTEM, json.dumps(payload, ensure_ascii=False))
    if not raw_text:
        print("Gemini yanıt vermedi, ön tanıma atlandı.")
        return None
    try:
        raw = _extract_json(raw_text)
    except (json.JSONDecodeError, ValueError):
        print("Gemini yanıtı JSON değil, ön tanıma atlandı.")
        return None
    result = normalize(raw, catalog, hint_series, taken)
    if result:
        mem = result["memory"] or {}
        print(f"Ön tanıma: seri={result['series']} cilt={result['volume']} "
              f"kısa ad={result['book_slug']} (güven: {result['confidence']}), "
              f"hafıza: {len(mem.get('characters', {}))} karakter, {len(mem.get('terms', {}))} terim")
    return result


def _extract_json(raw: str):
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw)
