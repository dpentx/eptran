"""
eptran — lib/series.py

SERİ GENELİ HAFIZA (elle doldurulan glossary).

Neden bu var: knh-10'da "Lahan'ın Kardeşi" karakteri baştan yanlış
öğrenildi ("Lakan'ın Kardeşi" diye), memory.json'a öyle işlendi ve
sonra hem çeviri hem review bunu "doğru/tutarlı" sanıp 10 bölüm boyunca
165 yerde tekrarladı — sistem kendi hatasını kendi kendine büyüttü.
Bunun kökü: her kitap hafızayı SIFIRDAN, o kitabın kendi metninden
tahmin ederek öğreniyordu. Bir seri hakkında (karakterler, ilişkiler,
"bunu bununla karıştırma" gibi) zaten bilinen bir gerçek varsa, bunu
her kitapta yeniden keşfetmeye/tahmin etmeye zorlamak yerine, admin'in
BİR KEZ elle yazdığı bir dosyadan doğrudan vermek çok daha güvenli.

TASARIM İLKESİ — otomatik keşif OLUR, otomatik YAZMA OLMAZ: Bu modül
seriye ait bilgiyi kitabın memory.json'ına "besler" (seed + overlay),
ama TERSİNE hiçbir şey yapmaz — yani bir kitaptaki çeviri, seri
dosyasını KENDİLİĞİNDEN güncellemez. Otomatik iki yönlü senkronizasyon
knh-10'daki hatayı çözmek yerine artık TÜM seriye yayardı (blast radius
küçülmek yerine büyürdü). Seri dosyasını güncellemek her zaman admin'in
elle yapacağı, bilinçli bir adım olarak kalıyor.

DOSYA FORMATI (series/<slug>.json) — admin için mümkün olduğunca basit:

    {
      "series": "Kusuriya no Hitorigoto (Eczacı Günlükleri)",
      "characters": {
        "Jinshi": "Jinshi",
        "Lahan's Brother": "Lahan'ın Kardeşi"
      },
      "terms": {
        "Red Plum Village": "Kızıl Erik Köyü"
      },
      "notes": [
        "Lakan'ın evlatlık oğlu Lahan'dır. 'Lahan'ın Kardeşi' diye anılan kişi Lahan'ın çiftçi kardeşidir — İmparator'un kardeşi Jinshi ile KARIŞTIRILMAMALI."
      ]
    }

Opsiyonel "hitap" listesi karakterlerin birbirine sen/siz hitabını sabitler:
    "hitap": [{"kim": "Maomao", "kime": "Jinshi", "bicim": "siz", "not": "..."}]
Opsiyonel "kisa_ad" epub'a ve okuyucu kitaplıklarına yazılan kısa seri adıdır (bkz.
lib/epub_meta.py).

Sadece "characters" ve "terms" zorunlu değil, ikisi de opsiyonel;
"notes" da opsiyonel. Admin sadece bildiği kadarını yazar, geri kalanı
kitaplar biriktirdikçe zamanla eklenir. Şema esnektir: bilinmeyen ekstra
alanlar (örn. ileride "relationships" gibi) sessizce yok sayılır, hata
vermez.
"""
import json
import os

SERIES_DIR = "series"
# Kitap dalında çalışan iş akışları (queue-worker, review, qa, convert, pr-check...) kodu main'den
# alıyor; seri dosyaları da main'den gelmeli. Dalın kendi series/ kopyası dal açıldığı anki ESKİ
# sürümdür: admin'in main'de yaptığı bir sözlük düzeltmesi, yarıda kalan bir cilde bu ortam
# değişkeni olmadan hiç ulaşmaz (knh-02, seri dosyası düzeltilirken 24 bölümün 17'sindeydi).
SERIES_DIR_ENV = "EPTRAN_SERIES_DIR"


def series_dir() -> str:
    """Seri dosyalarının okunacağı klasör: EPTRAN_SERIES_DIR (main'deki kopya) ya da series/."""
    return os.environ.get(SERIES_DIR_ENV) or SERIES_DIR


def _path(slug: str) -> str:
    safe = "".join(c for c in slug if c.isalnum() or c in "-_")
    return os.path.join(series_dir(), f"{safe}.json")


def load(slug: str) -> dict:
    """
    series/<slug>.json'ı oku. Dosya yoksa (henüz o seri için bir
    glossary yazılmamışsa) sessizce boş sözlük döner — series alanı
    olan ama glossary'si olmayan bir kitap, eskisi gibi sıfırdan
    öğrenmeye devam eder, hata almaz.
    """
    path = _path(slug)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        print(f"  Uyarı: series/{slug}.json okunamadı ({e}), göz ardı ediliyor.")
        return {}
    return {
        "characters": data.get("characters", {}) or {},
        "terms": data.get("terms", {}) or {},
        "notes": data.get("notes", []) or [],
        "hitap": clean_hitap(data.get("hitap")),
    }


HITAP_FORMS = ("sen", "siz")


def clean_hitap(raw) -> list:
    """Seri dosyasındaki hitap tablosunu doğrular: [{"kim", "kime", "bicim": sen|siz, "not"?}].

    Türkçede en sık tutarsızlık karakterlerin birbirine sen/siz diye hitabının bölümden bölüme
    kaymasıdır (İngilizcede "you" ayrım yapmaz, model her parçada yeniden tahmin eder).
    Bozuk kayıtlar sessizce atlanır."""
    out = []
    for row in raw or []:
        if not isinstance(row, dict):
            continue
        kim, kime, bicim = row.get("kim"), row.get("kime"), str(row.get("bicim", "")).lower()
        if isinstance(kim, str) and isinstance(kime, str) and kim.strip() and kime.strip() \
                and bicim in HITAP_FORMS:
            item = {"kim": kim.strip(), "kime": kime.strip(), "bicim": bicim}
            # Kaynak (İngilizce) metinde ad farklı geçiyorsa: "kime_en": "Emperor" (süzme için).
            for k in ("kim_en", "kime_en"):
                if isinstance(row.get(k), str) and row[k].strip():
                    item[k] = row[k].strip()
            if isinstance(row.get("not"), str) and row["not"].strip():
                item["not"] = row["not"].strip()[:120]
            out.append(item)
    return out


def _list_slugs() -> list:
    folder = series_dir()
    if not os.path.isdir(folder):
        return []
    return [os.path.splitext(f)[0] for f in os.listdir(folder) if f.endswith(".json")]


def detect_from_metadata(title: str, author: str = "", filename: str = "") -> str | None:
    """
    Epub'ın kendi DC metadata'sından (başlık/yazar) ya da dosya adından
    hangi seriye ait olduğunu tahmin etmeye çalışır — admin'in her
    kitapta ayrıca bir .series eşlik dosyası bırakmasına GEREK
    KALMASIN diye (knh-11'de tam olarak bu unutulup series hiç
    uygulanmamıştı; GitHub web'den tek dosya sürükleyip bırakan bir
    admin için ikinci bir dosya oluşturmak pratik değil).

    Her series/<slug>.json, "aliases" adında bir liste tutabilir —
    epub'ın başlığında/yazarında/dosya adında GEÇEN (küçük/büyük harf
    duyarsız alt-dize) herhangi bir alias, o seriyi işaret eder. "series"
    (görünen ad) alanı da otomatik olarak alias sayılır.

    GÜVENLİK İLKESİ: Sadece TEK VE NET bir eşleşme varsa slug döner.
    Hiç eşleşme yoksa ya da BİRDEN FAZLA seri eşleşiyorsa None döner —
    yanlış seriyi otomatik uygulamak (örn. iki serinin ortak bir isim
    paylaşması), hiç uygulamamaktan daha kötü bir hata olurdu. Böyle
    durumlarda admin status.json'a "series" alanını elle ekleyebilir.
    """
    haystack = f"{title} {author} {filename}".lower()
    if not haystack.strip():
        return None

    matches = []
    for slug in _list_slugs():
        path = _path(slug)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        aliases = list(data.get("aliases", []) or [])
        if data.get("series"):
            aliases.append(data["series"])
        for alias in aliases:
            if alias and alias.lower() in haystack:
                matches.append(slug)
                break

    matches = list(dict.fromkeys(matches))  # tekrarları at, sırayı koru
    if len(matches) == 1:
        return matches[0]
    return None


def _apply_winning(memory: dict, source: dict) -> None:
    """source'un karakter/terim karşılıkları memory'yi EZER. Ezmek yalnızca birebir aynı anahtarı
    değiştirmek değildir: kitabın kendi öğrendiği, yalnızca büyük/küçük harfi farklı bir anahtar
    ("Chief lady-in-waiting" ↔ "chief lady-in-waiting") ya da aynı adın öteki bölümdeki kaydı
    (karakterlerde "Empress Dowager", seride terimlerde) da silinir. Yoksa modele aynı ad için iki
    çelişkili karşılık gider ve kazanması gereken taraf kazanamaz."""
    chars = {k: v for k, v in (source.get("characters") or {}).items() if isinstance(k, str)}
    terms = {k: v for k, v in (source.get("terms") or {}).items() if isinstance(k, str)}
    folded = {k.casefold() for k in (*chars, *terms)}
    for section, own in (("characters", chars), ("terms", terms)):
        target = memory.setdefault(section, {})
        for key in list(target):
            if key not in own and isinstance(key, str) and key.casefold() in folded:
                del target[key]
        target.update(own)


def apply_previous_volume(memory: dict, previous: dict | None) -> dict:
    """Önceki cildin çeviri hafızasını (bkz. lib/previous_volume.py) kitabın hafızasına bindirir.

    Önceki ciltte yerleşmiş bir karşılık bu cildin kendi tahminini EZER (ciltler arası tutarlılık);
    seri dosyası ise ikisini de ezer, bu yüzden apply_overlay bundan SONRA çağrılmalıdır.
    Özet yalnızca çalışma anında bağlama girer (memory.json'a yazılmaz)."""
    if not previous:
        return memory
    _apply_winning(memory, previous)
    if previous.get("ozet"):
        memory["onceki_cilt"] = {"slug": previous.get("slug", ""), "ozet": previous["ozet"]}
    return memory


def apply_overlay(memory: dict, series_data: dict) -> dict:
    """
    Seri glossary'sini kitabın memory'sine uygula. Seri verisi HER ZAMAN
    KAZANIR — yani bir karakter hem kitabın kendi NER/review sürecinde
    hem seri dosyasında varsa, seri dosyasındaki değer geçerli olur.
    Bu fonksiyon, kitap ilerledikçe (update_from_translation sonrası
    dahil) TEKRAR TEKRAR çağrılmalı — böylece kitabın kendi öğrenme
    süreci seri düzeyinde zaten doğrulanmış bir bilgiyi YANLIŞLIKLA
    ezemez (knh-10'daki hatanın tam olarak önlenmesi istenen türü).
    """
    if not series_data:
        return memory
    _apply_winning(memory, series_data)
    if series_data.get("hitap"):
        memory["hitap"] = series_data["hitap"]  # yalnızca çalışma anında (memory.json'a yazılmaz)
    if series_data.get("notes"):
        # notes tekrar tekrar eklenip şişmesin diye sıralı+tekilleştirilmiş tutuyoruz.
        existing = set(memory.get("series_notes", []))
        existing.update(series_data["notes"])
        memory["series_notes"] = sorted(existing)
    return memory
