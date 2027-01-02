"""
eptran — queue_worker.py

Hydra tarzı kuyruk işleyicisi: output/<kitap>/.originals/ altındaki
parçaları SIRAYLA, HER ÇALIŞTIRMADA TEK BİR TANESİNİ işler, commit'ler
ve sırada başka parça varsa kendini yeniden tetikler (gh workflow run).

Bir bölümün TÜM parçaları çevrildiğinde, onları birleştirip normal
output/<kitap>/NNN_<slug>.txt dosyasını yazar (review.py/convert.py bu
dosyaları eskisi gibi, hiçbir değişiklik gerekmeden kullanır).

Neden bu tasarım: eskiden tek bir run bir kitabın TÜMÜNÜ (360 dakikaya
kadar) işlemeye çalışıyordu. Chunk checkpoint'i olsa bile bu, uzun
job'ları concurrency/timeout risklerine açık bırakıyordu. Artık her run
sadece birkaç dakika sürüyor — kaybedilebilecek en fazla şey tek bir
parçanın o anki denemesi, hiçbir zaman saatlerce ilerleme değil.

Rate limit durumunda (tüm key'ler uzun süre kilitli): bu run'da hiçbir şey
commit'lenmez, self-trigger da yapılmaz; onun yerine queue-retry.yml kilidin
açılacağı ana kadar bekleyip queue-worker'ı yeniden tetikler (_schedule_retry).
Parça çevrilemez ve bölünemezse de zincir kopmaz: queue-retry.yml 15 dk sonra yeniden dener;
aynı parça art arda düşerse kuyruk durur ve haber verilir (lib/queue_state.py).
Zincir başka bir nedenle koparsa (zaman aşımı, tetikleme hatası) saatlik
queue-nudge.yml ve translate.yml'in 6 saatlik taraması güvenlik ağıdır.
"""
import glob
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone

from lib import groq_client as gc, memory as mem, ner, series as series_lib
from lib import chapter_titles, notify, previous_volume, queue_state, repetition
from lib.library_publish import _slug as _library_slug
from lib.git_utils import write_status, trigger_workflow, current_branch
from translate import (translate_chapter, refine_translation, refine_mode, review_model, _chunk,
                       CHUNK_TARGET_WORDS)


_SUBTITLE_SYSTEM = (
    "Sen bir çevirmensin. Verilen İngilizce bölüm alt başlığını doğal, kısa "
    "bir Türkçe başlığa çevir. YALNIZCA çevrilmiş başlığı yaz: tırnak işareti, "
    "açıklama, sondaki nokta ya da 'Bölüm' ön eki EKLEME. Özel isimleri "
    "(karakter/yer adları) olduğu gibi bırak."
)



def _schedule_retry(wait_seconds, where: str) -> None:
    """Tüm Groq anahtarları kabul edilebilir bekleme süresinden (gc.MAX_ACCEPTABLE_WAIT) uzun
    kilitliyken çıkmadan önce queue-retry.yml'i tetikler: o iş, kilidin açılacağı ana kadar bekleyip
    queue-worker'ı yeniden başlatır. Eskiden zincir burada kopar, sonraki deneme translate.yml'in
    6 saatlik cron'unu beklerdi; GitHub o cron'u saatlerce geciktirip bazen hiç çalıştırmadığı için
    kitap yarım gün durabiliyordu (knh-3, Aralık 2026). Tetikleme başarısız olursa saatlik
    queue-nudge.yml ile 6 saatlik tarama yine güvenlik ağı olarak kalır."""
    try:
        wait = max(int(wait_seconds or 0), 0)
    except (TypeError, ValueError):
        wait = 0
    print(f"Tüm keyler kilitli ({wait}s) — {where}; kilit açılınca queue-retry.yml yeniden deneyecek.")
    trigger_workflow("queue-retry.yml", branch=current_branch(), wait_seconds=str(wait))


def _retry_failed_part(status: dict, part_key: str) -> None:
    """Parça çevrilemedi ve bölünemiyor: zinciri koparmadan queue_state.FAILED_RETRY_SECONDS sonra
    yeniden dene. Aynı parça art arda MAX_FAILED_RETRIES kez düşerse dur ve haber ver; durmuş kuyruğu
    dürtme işleri de yeniden başlatmaz (bkz. lib/queue_state.py)."""
    tries = queue_state.note_failure(status, part_key)
    limit = queue_state.MAX_FAILED_RETRIES
    if queue_state.halted(status):
        write_status(status, f"parça {part_key} {limit} denemede çevrilemedi; kuyruk durdu")
        print(f"Parça {part_key} art arda {limit} kez çevrilemedi — kuyruk durduruldu, "
              f"elle bakılması gerekiyor (queue-worker elle tetiklenince bir kez daha dener).")
        notify.send("eptran: çeviri durdu",
                    f"{status.get('book', '?')}: parça {part_key} {limit} denemede çevrilemedi. "
                    f"Kuyruk bekliyor; Actions loguna bak.", tags=["warning"])
        return
    wait = queue_state.FAILED_RETRY_SECONDS
    write_status(status, f"parça {part_key} çevrilemedi, {wait // 60} dk sonra yeniden "
                         f"({tries}/{limit})")
    print(f"Parça çevrilemedi — {wait // 60} dk sonra queue-retry.yml yeniden deneyecek "
          f"({tries}/{limit}).")
    trigger_workflow("queue-retry.yml", branch=current_branch(), wait_seconds=str(wait))


# Gözden geçirme anahtarlar kilitliyken ATLANMAZ: parçanın çevirisi taslak olarak saklanır, kilit açılınca
# (queue-retry.yml) çeviri isteği atılmadan yalnızca gözden geçirme yapılır. Düşünme açık gözden geçirme
# (REVIEW_REASONING=medium) uzun yanıtlarıyla OTPM'e sık çarpıyor; atlamak kaliteyi sessizce düşürürdü
# (eval/README.md, Ocak 2027). Sonsuz ertelemeye karşı: bu kadar ertelenen parça gözden geçirilmeden yazılır.
MAX_REVIEW_DEFERRALS = 3


def _draft_path(translated_dir: str, chapter_idx: int, part_idx: int) -> str:
    # .txt değil: _next_part ve bölüm birleştirme yalnızca NNN_PP.txt'yi "bitti" sayar.
    return f"{translated_dir}/{chapter_idx:03d}_{part_idx:02d}.taslak.json"


def _source_key(chunk_text: str) -> str:
    return hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()[:16]


def _drop_draft(path: str) -> None:
    if os.path.exists(path):
        os.remove(path)
        subprocess.run(["git", "rm", "-f", "--ignore-unmatch", path])


def _load_draft(path: str, chunk_text: str):
    """Gözden geçirmesi bekleyen taslak; kaynak parça değiştiyse (yeniden bölünme) geçersizdir, silinir."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            draft = json.load(f)
    except (OSError, ValueError):
        draft = None
    if not isinstance(draft, dict) or draft.get("kaynak") != _source_key(chunk_text) or not draft.get("ceviri"):
        print("Uyarı: gözden geçirme taslağı bu parçaya ait değil ya da bozuk; yok sayılıyor.")
        _drop_draft(path)
        return None
    return draft


def _save_draft(path: str, chunk_text: str, translation: str, deferrals: int) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"kaynak": _source_key(chunk_text), "erteleme": deferrals, "ceviri": translation},
                  f, ensure_ascii=False, indent=2)
    subprocess.run(["git", "add", path])


def _translate_subtitle(clients, key_index, subtitle: str) -> str:
    """Model bölüm başlığını yazmadığında alt başlığı ayrıca çevirir
    (tek kısa çağrı). Hata/boş yanıtta '' döner — çağıran sadece 'Bölüm N' yazar."""
    return gc.call(clients, key_index, _SUBTITLE_SYSTEM, subtitle, temperature=0.1, max_out=128) or ""

STATUS_FILE = "status.json"
PART_RE = re.compile(r"^(\d{3})_(\d{2})\.txt$")


def _load_status():
    if not os.path.exists(STATUS_FILE):
        return None
    with open(STATUS_FILE, encoding="utf-8") as f:
        return json.load(f)


def _originals_dir(output_dir: str) -> str:
    return f"{output_dir}/.originals"


def _translated_dir(output_dir: str) -> str:
    return f"{output_dir}/.translated"


def _next_part(originals_dir: str, translated_dir: str):
    """Sırada bekleyen ilk (chapter_idx, part_idx, dosya_yolu) üçlüsünü bulur."""
    for path in sorted(glob.glob(f"{originals_dir}/*_*.txt")):
        name = os.path.basename(path)
        m = PART_RE.match(name)
        if not m:
            continue
        translated_path = os.path.join(translated_dir, name)
        if not os.path.exists(translated_path):
            return int(m.group(1)), int(m.group(2)), path
    return None


def _chapter_meta_path(originals_dir: str, chapter_idx: int) -> str:
    return f"{originals_dir}/{chapter_idx:03d}_meta.json"


def _load_chapter_meta(originals_dir: str, chapter_idx: int) -> dict:
    with open(_chapter_meta_path(originals_dir, chapter_idx), encoding="utf-8") as f:
        return json.load(f)


def _save_chapter_meta(originals_dir: str, chapter_idx: int, meta: dict) -> None:
    path = _chapter_meta_path(originals_dir, chapter_idx)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)


def _reconstruct_source(originals_dir: str, chapter_idx: int, total_parts: int) -> str:
    """Bir bölümün TÜM kaynak parçalarını birleştirir (NER/hafıza taraması için)."""
    parts = []
    for p in range(total_parts):
        path = f"{originals_dir}/{chapter_idx:03d}_{p:02d}.txt"
        with open(path, encoding="utf-8") as f:
            parts.append(f.read())
    return "\n\n".join(parts)


# Bölmenin alt sınırı (parça en az bunun iki katıysa bölünür). Eskiden 500'dü: "bundan küçük
# parçayı bölmek fayda etmez" varsayımı, istemin büyük kısmının parçanın kendisi olduğu zamandandı.
# Artık bağlam (kurallar, örnekler, seri notları, özetler) tek başına ~5-6 bin token; knh-3'ün
# 883 kelimelik bir parçası çevirisiyle birlikte 8 bin TPM'e sığmıyordu. Yarıya bölmek kaynağı ve
# gereken yanıtı yarıya indirip sığdırır.
MIN_SPLIT_WORDS = 200


def _split_and_requeue(originals_dir: str, chapter_idx: int, part_idx: int,
                        total_parts: int, chunk_text: str, meta: dict) -> bool:
    """
    Bir parça, gc.call()'ın kendi retry/küçültme mekanizmasına rağmen
    ISRARLA başarısız oluyorsa, bunun sebebi genelde ARTIK reasoning
    token'ları değil — parçanın kendisi (girdi + gereken çıktı) hesabın
    TPM tavanı için tek başına fazla büyük demektir. Bu durumda parçayı
    paragraf sınırında ikiye bölüp kuyruğa GERİ KOYUYORUZ.

    Sıradaki (part_idx'ten sonraki) parçalar henüz hiç işlenmediği için
    (kuyruk her zaman sırayla ilerliyor) numaralarını 1 kaydırmak
    güvenlidir — hiçbir çevrilmiş içerik kaybolmaz, sadece yeniden
    numaralandırılır.

    Böler ve kuyruğa koyarsa True, (kelime sayısı zaten düşükse, bölmenin
    faydası olmayacağı için) bölmeden False döner.
    """
    words = chunk_text.split()
    if len(words) < MIN_SPLIT_WORDS * 2:
        print(f"  Parça zaten küçük ({len(words)} kelime) — bölmenin faydası "
              f"yok, sorun büyüklükten kaynaklanmıyor olabilir.")
        return False

    paragraphs = [p for p in chunk_text.split("\n\n") if p.strip()]
    half_words = len(words) / 2

    if len(paragraphs) < 2:
        # Tek bir devasa paragraf (bkz. Poe'nun "Marie Rogêt" gibi
        # bölümleri — bazı paragrafları tek başına 700+ kelime). Doğal
        # bir paragraf sınırı yoksa cümle sınırında bölmeyi dene.
        sentences = re.split(r'(?<=[.!?”"\'])\s+(?=[A-ZÀ-Ý])', paragraphs[0]) if paragraphs else []
        if len(sentences) < 2:
            print("  Parça tek bir paragraf/cümle — doğal bir bölme sınırı yok.")
            return False
        first, second, running = [], [], 0
        for sent in sentences:
            sent_words = len(sent.split())
            # İkinci yarı başladıysa sonraki HER cümle oraya gider (sıra bozulmasın; bkz. aşağıdaki
            # paragraf bölmesindeki not).
            if not second and (not first or running + sent_words <= half_words):
                first.append(sent)
                running += sent_words
            else:
                second.append(sent)
        if not second:
            print("  Cümle bazlı bölme de ikinci yarıyı boş bıraktı — bölünemedi.")
            return False
        first_text = " ".join(first)
        second_text = " ".join(second)
    else:
        # Paragrafları BİRİKTİREREK ikiye ayır. NOT: eskiden burada
        # "running < half_words ise ekle" mantığı vardı — ama bir paragraf
        # TEK BAŞINA yarıdan büyükse (örn. 723 kelimelik bir paragraf),
        # bu paragraf eklendiğinde running yarıyı çoktan geçmiş oluyor
        # ANCAK zaten "içeri alınmış" oluyordu, ondan sonra eklenecek
        # paragraf kalmıyordu — "second" boş kalıp SESSİZCE False
        # dönüyordu (bu bug'ı gerçek bir Poe bölümünde yakaladık: 5
        # paragraf, biri 723 kelime, hepsi "first"e gitmişti). Artık her
        # paragraf eklenmeden ÖNCE "eklersem yarıyı aşar mıyım" diye
        # kontrol ediyoruz — aşıyorsa (ve "first" zaten boş değilse) bu
        # paragrafı ve sonrasını "second"e bırakıyoruz.
        #
        # SIRA HATASI (Aralık 2026, gerçek üretim hatası): yukarıdaki nottaki "bu paragrafı VE
        # SONRASINI" kısmı kodda yoktu. Bir paragraf ikinci yarıya düştükten sonra gelen KISA
        # paragraflar ("Evet?", "Küçük Lin?") yine "yarıya sığıyor" diye birinci yarıya ekleniyordu:
        # bölünen her parçada kısa diyalog satırları yerinden kopup öne toplanıyordu (knh-11/005'te
        # üç satır ~30 paragraf öne kaymıştı). Artık ikinci yarı başlayınca geri dönülmez.
        first, second, running = [], [], 0
        for para in paragraphs:
            para_words = len(para.split())
            if not second and (not first or running + para_words <= half_words):
                first.append(para)
                running += para_words
            else:
                second.append(para)
        if not second:
            print("  Paragraf bazlı bölme ikinci yarıyı boş bıraktı — "
                  "bölünemedi (tüm paragraflar tek yarıya sığdı).")
            return False
        first_text = "\n\n".join(first)
        second_text = "\n\n".join(second)

    # Sonraki (henüz işlenmemiş) parçaların dosya adlarını SONDAN BAŞA
    # doğru 1 kaydır (üzerine yazmayı önlemek için ters sırayla).
    for p in range(total_parts - 1, part_idx, -1):
        old = f"{originals_dir}/{chapter_idx:03d}_{p:02d}.txt"
        new = f"{originals_dir}/{chapter_idx:03d}_{p+1:02d}.txt"
        if os.path.exists(old):
            os.rename(old, new)
            subprocess.run(["git", "add", new])
            subprocess.run(["git", "rm", "--cached", "--ignore-unmatch", old])

    with open(f"{originals_dir}/{chapter_idx:03d}_{part_idx:02d}.txt",
              "w", encoding="utf-8") as f:
        f.write(first_text)
    with open(f"{originals_dir}/{chapter_idx:03d}_{part_idx+1:02d}.txt",
              "w", encoding="utf-8") as f:
        f.write(second_text)
    subprocess.run(["git", "add", originals_dir])

    meta["total_parts"] = total_parts + 1
    _save_chapter_meta(originals_dir, chapter_idx, meta)
    subprocess.run(["git", "add", _chapter_meta_path(originals_dir, chapter_idx)])

    print(f"  Parça {part_idx+1}/{total_parts} ısrarla başarısız oldu "
          f"({len(words)} kelime) — muhtemelen hesabın TPM tavanı için tek "
          f"başına çok büyük. İkiye bölünüp kuyruğa geri konuldu "
          f"(bölüm artık {total_parts + 1} parça).")
    return True


# Eski hedefle (4.500 kelime) önceden bölünmüş, yarıda kalan kitapların parçaları istek sınırına
# (ITPM 7.000) hiç sığmıyor: her biri önce bir isteği 413'e çarptırıp ikiye bölünüyor, sonra yine.
# Hedefin bu katından büyük parça, istek atılmadan yeni hedefle (translate.CHUNK_TARGET_WORDS)
# yeniden bölünür.
OVERSIZE_FACTOR = 1.3


def _resplit_oversized(originals_dir: str, chapter_idx: int, part_idx: int,
                       total_parts: int, chunk_text: str, meta: dict) -> int:
    """Parça hedefe göre çok büyükse paragraf sınırlarında hedef boyutta parçalara böler, sonraki
    (henüz işlenmemiş) parçaları kaydırır ve meta'yı günceller. Döner: yeni parça sayısı ya da 0."""
    words = len(chunk_text.split())
    if words <= CHUNK_TARGET_WORDS * OVERSIZE_FACTOR:
        return 0
    pieces = _chunk(chunk_text)
    if len(pieces) < 2:
        return 0
    extra = len(pieces) - 1
    for p in range(total_parts - 1, part_idx, -1):
        old = f"{originals_dir}/{chapter_idx:03d}_{p:02d}.txt"
        new = f"{originals_dir}/{chapter_idx:03d}_{p + extra:02d}.txt"
        if os.path.exists(old):
            os.rename(old, new)
            subprocess.run(["git", "add", new])
            subprocess.run(["git", "rm", "--cached", "--ignore-unmatch", "-q", old])
    for j, piece in enumerate(pieces):
        with open(f"{originals_dir}/{chapter_idx:03d}_{part_idx + j:02d}.txt", "w", encoding="utf-8") as f:
            f.write(piece)
    subprocess.run(["git", "add", originals_dir])
    meta["total_parts"] = total_parts + extra
    _save_chapter_meta(originals_dir, chapter_idx, meta)
    subprocess.run(["git", "add", _chapter_meta_path(originals_dir, chapter_idx)])
    print(f"  Parça {part_idx+1}/{total_parts} ({words} kelime) parça hedefinin ({CHUNK_TARGET_WORDS}) "
          f"çok üstünde — istek atmadan {len(pieces)} parçaya bölündü (bölüm artık "
          f"{meta['total_parts']} parça).")
    return len(pieces)


def _refresh_previous(status: dict, book_slug: str) -> None:
    """status["onceki_cilt"]'i günceller (kota harcamaz, üç küçük dosya okunur). Hata çeviriyi durdurmaz."""
    if not status.get("series"):
        return
    old = status.get("onceki_cilt") or {}
    try:
        new = previous_volume.refresh(old, _library_slug(status["series"]), book_slug, status.get("volume"))
    except Exception as e:
        print(f"Uyarı: önceki cilt bağlamı tazelenemedi ({e}); eldeki kullanılıyor.")
        return
    if not new or new == old:
        return
    if new["slug"] != old.get("slug"):
        print(f"Önceki cilt bağlamı: {old.get('slug') or 'yok'} → {new['slug']} (çeviri sürerken yayımlandı).")
    else:
        print(f"Önceki cilt bağlamı tazelendi: {new['slug']} hafızası ya da özeti değişmiş.")
    status["onceki_cilt"] = new


def _late_summary(status: dict, memory: dict, output_dir: str, book_slug: str, clients, key_index) -> dict:
    """Bölüm biterken yazılamayan özeti (bütün anahtarlar kilitliydi) sonraki bölüm başlarken tamamlar.

    Eskiden o özet hiç yazılmıyordu: knh-04'ün 26 bölümünün altısında sonraki bölüm, öncekinde ne olduğunu
    bilmeden çevrildi. Anahtarlar yine kilitliyse AllKeysLockedError çağırana gider (çeviri de yapılamazdı);
    işaret status.json'da kaldığı için sonraki run yeniden dener."""
    late = status.get("ozeti_eksik")
    if not late:
        return memory
    text = ""
    try:
        with open(f"{output_dir}/{late['no']:03d}_{book_slug}.txt", encoding="utf-8") as f:
            text = f.read()
    except (OSError, KeyError, TypeError, ValueError):
        pass
    if text.strip():
        print(f"  Önceki bölümün eksik özeti tamamlanıyor: {late.get('baslik', '')[:60]}")
        body = text.split("\n\n", 1)[-1] if text.startswith("# ") else text
        memory = mem.add_summary(memory, late.get("baslik", ""), body, clients, key_index)
    status.pop("ozeti_eksik", None)
    return memory


def main():
    status = _load_status()
    if status is None or status.get("status") != "running" or not status.get("queue_mode"):
        print("Aktif bir kuyruk yok, çıkılıyor.")
        return

    book_slug = status["book"]
    total = status["total"]
    output_dir = f"output/{book_slug}"
    originals_dir = _originals_dir(output_dir)
    translated_dir = _translated_dir(output_dir)
    os.makedirs(translated_dir, exist_ok=True)

    next_part = _next_part(originals_dir, translated_dir)
    if next_part is None:
        print("Kuyrukta bekleyen parça yok — kitap tamamlanmış olmalı.")
        status["status"] = "completed"
        status["current_chapter"] = ""
        write_status(status, "status: completed")
        return

    chapter_idx, part_idx, part_path = next_part
    with open(part_path, encoding="utf-8") as f:
        chunk_text = f.read()

    meta = _load_chapter_meta(originals_dir, chapter_idx)
    total_parts = meta["total_parts"]
    title = meta["title"]
    if _resplit_oversized(originals_dir, chapter_idx, part_idx, total_parts, chunk_text, meta):
        total_parts = meta["total_parts"]
        with open(part_path, encoding="utf-8") as f:
            chunk_text = f.read()
    # Uzun tekrar (Nekomonogatari'de 573 kez "just die"): model sayıyı tutturamayıp yanıt payı bitene
    # dek yazıyor, parça hiç çevrilemiyordu. Çeviri ve gözden geçirme tekrarın 3 kopyasını görür,
    # yazmadan önce asıl sayısına açılır (lib/repetition). Taslak anahtarı asıl parçadan kalır.
    model_text, repeat_runs = repetition.collapse(chunk_text)
    if repeat_runs:
        print("  Uzun tekrar modele kısaltılarak gidiyor: "
              + ", ".join(f"{r['sayi']} kopya → {repetition.KEEP}" for r in repeat_runs))

    clients = gc.get_clients()
    key_index = [0]

    memory = mem.load(output_dir)
    if memory.get("characters") and not memory.get("_book_memory_seeded"):
        # Bu özellikten ÖNCE başlamış eski bir kitap: hafıza zaten dolu,
        # sıfırdan çıkarmaya gerek yok — sadece bayrağı işaretle.
        memory["_book_memory_seeded"] = True

    # Seri geneli hafıza (bkz. lib/series.py): bu kitap bir seriye
    # bağlıysa (status.json'da "series"), admin'in elle yazdığı
    # series/<slug>.json'ı hafızaya işle. BİR KEZE MAHSUS değil — her
    # run'da (ucuz, LLM çağrısı yok) tekrar uygulanıyor ki kitabın
    # kendi öğrenme süreci (extract_from_source/learn_new_names)
    # seri düzeyinde zaten doğrulanmış bir değeri YANLIŞLIKLA ezemesin
    # (knh-10'da "Lahan'ın Kardeşi"nin "Lakan'ın Kardeşi"ye dönüşüp 10
    # bölüme yayılması tam olarak böyle önlenmek isteniyor).
    series_data = series_lib.load(status["series"]) if status.get("series") else {}
    # Ciltler arası bağlam (bkz. lib/previous_volume.py): önceki cildin karşılıkları kitabın
    # kendi tahminini ezer; seri dosyası ikisini de ezer (sıra önemli). Her bölümün başında tazelenir.
    if part_idx == 0 and meta.get("protected_str") is None:
        _refresh_previous(status, book_slug)
    previous = status.get("onceki_cilt")
    memory = series_lib.apply_previous_volume(memory, previous)
    if series_data:
        memory = series_lib.apply_overlay(memory, series_data)

    # Kitabın ilk bölümünün ilk parçasıysa ve hafıza boşsa, hafızayı
    # kaynak metinden çıkar (bir kereye mahsus). Seri glossary'si zaten
    # bazı karakterleri doldurmuş olabilir — extract_from_source yine de
    # çalışır, çünkü amaç SADECE seride olmayan, bu kitaba özel yeni
    # karakter/terimleri bulmak; overlay az önce uygulandığı ve aşağıda
    # tekrar uygulanacağı için seriden gelenler ezilemez.
    if chapter_idx == 0 and part_idx == 0 and not memory.get("_book_memory_seeded"):
        print("Çeviri hafızası çıkarılıyor...")
        full_source = _reconstruct_source(originals_dir, chapter_idx, total_parts)
        try:
            memory = mem.extract_from_source(full_source, clients, key_index)
        except gc.AllKeysLockedError as e:
            _schedule_retry(e.wait_seconds, "hafıza çıkarılamadı")
            return
        memory = series_lib.apply_previous_volume(memory, previous)
        memory = series_lib.apply_overlay(memory, series_data)  # seri her zaman kazanır
        memory["_book_memory_seeded"] = True
        mem.save(output_dir, memory)
        print(f"  Hafıza: {len(memory['characters'])} karakter, "
              f"{len(memory['terms'])} terim"
              + (f" (+ seri: {status['series']})" if series_data else ""))

    # Bu bölümün ilk parçasıysa: sözlükte olmayan yeni adları çeviriden ÖNCE hafızaya ekle
    # (bkz. memory.learn_new_names; aday yoksa istek atılmaz) ve sonucu bölümün meta dosyasına
    # önbelleğe al — diğer parçalar tekrar hesaplamadan aynen kullanır.
    if part_idx == 0 and meta.get("protected_str") is None:
        print(f"[{chapter_idx+1}/{total}] Yeni ad taraması: {title}")
        full_source = _reconstruct_source(originals_dir, chapter_idx, total_parts)
        try:
            memory = _late_summary(status, memory, output_dir, book_slug, clients, key_index)
            memory, chapter_entities = mem.learn_new_names(memory, full_source, clients, key_index,
                                                           source_title=title)
        except gc.AllKeysLockedError as e:
            _schedule_retry(e.wait_seconds, "yeni adlar ya da önceki bölümün özeti çıkarılamadı")
            return
        # Seri ve önceki cilt her zaman kazanır (learn_new_names zaten yalnızca eksikleri ekler).
        memory = series_lib.apply_previous_volume(memory, previous)
        memory = series_lib.apply_overlay(memory, series_data)
        mem.save(output_dir, memory)
        # İstek bağlamı (korunan adlar + hafıza) aşağıda HER PARÇA için o parçada geçenlere göre
        # süzülerek yeniden kurulur.
        meta["entities"] = sorted(chapter_entities)
        meta["protected_str"] = ner.build_protected_str(memory, chapter_entities)
        meta["memory_ctx"] = mem.build_context(memory, source_text=full_source)
        _save_chapter_meta(originals_dir, chapter_idx, meta)
        subprocess.run(["git", "add", _chapter_meta_path(originals_dir, chapter_idx)])

    # Parça başına bağlam: yalnızca bu parçada geçen karakter/terim karşılıkları, notlar ve
    # korunacak adlar. Bölümün tamamına göre kurulan bağlam (eski davranış) uzun bölümlerde
    # Groq'un dakikalık token sınırını aşıyor, istek hiçbir anahtarda kabul edilmiyordu.
    # Hafıza bölüm boyunca değişmediği için parçalar arasında tutarlılık bozulmaz. entities
    # alanı olmayan eski meta'larda (bu değişiklikten önce başlamış bölüm) ad listesi kayıtlı
    # protected_str'den geri çıkarılır.
    entities = meta.get("entities")
    if entities is None:
        entities = ner.parse_protected_str(meta.get("protected_str") or "")
    protected_str = ner.build_protected_str(memory, set(entities), source_text=chunk_text)
    memory_ctx = mem.build_context(memory, source_text=chunk_text)
    # Gözden geçirme için hikâyesiz ve notsuz bağlam (bkz. memory.build_context).
    review_ctx = mem.build_context(memory, source_text=chunk_text, include_story=False, include_notes=False)

    # Bir önceki parçanın çevirisinin son ~600 karakterini bağlam olarak
    # al — bu, chunk sınırlarında üslup/terim dikişini KAYNAĞINDA önlüyor
    # (bkz. translate_chapter'daki prev_tail açıklaması). İlk parça için
    # (part_idx==0) doğal olarak önceki parça yok.
    prev_tail = ""
    if part_idx > 0:
        prev_path = f"{translated_dir}/{chapter_idx:03d}_{part_idx-1:02d}.txt"
        if os.path.exists(prev_path):
            with open(prev_path, encoding="utf-8") as f:
                prev_text = f.read().strip()
            prev_tail = prev_text[-600:]

    status["current_chapter"] = title
    draft_path = _draft_path(translated_dir, chapter_idx, part_idx)
    draft = _load_draft(draft_path, chunk_text)
    if draft:
        translated = draft["ceviri"]
        print(f"[{chapter_idx+1}/{total}] Gözden geçirmesi bekleyen taslak: {title} — parça "
              f"{part_idx+1}/{total_parts} (çeviri isteği atılmıyor, {draft.get('erteleme', 0)}. erteleme)")
    else:
        print(f"[{chapter_idx+1}/{total}] Çevriliyor: {title} "
              f"— parça {part_idx+1}/{total_parts}")
        try:
            translated = translate_chapter(
                {"title": title, "text": model_text}, clients, key_index,
                memory_ctx, protected_str, part_idx, total_parts,
                prev_tail=prev_tail,
            )
        except gc.AllKeysLockedError as e:
            _schedule_retry(e.wait_seconds, "bu parça bu run'da çevrilemedi")
            return

    if translated is None:
        print("Hata: parça çevrilemedi (model ısrarla boş/kesik yanıt döndürdü).")
        split_ok = _split_and_requeue(originals_dir, chapter_idx, part_idx,
                                       total_parts, chunk_text, meta)
        if split_ok:
            write_status(status, f"parça bölündü: bölüm {chapter_idx+1}/{total} "
                                  f"({total_parts}→{total_parts + 1} parça)")
            print("Bölünen (artık daha küçük) parça için hemen tekrar deneniyor...")
            trigger_workflow("queue-worker.yml", branch=current_branch())
        else:
            _retry_failed_part(status, f"{chapter_idx:03d}_{part_idx:02d}")
        return

    translated_path = f"{translated_dir}/{chapter_idx:03d}_{part_idx:02d}.txt"
    # Gemini denetiminin bulduğu en tehlikeli hata sınıflarını (olumsuzlama
    # ters çevirme, atlanmış/uydurma cümle, karakter/zamir karışıklığı —
    # bkz. translate.py'deki refine_translation docstring'i) yakalamak için
    # ayrı, odaklı bir ikinci geçiş. refine_translation() kendi içinde
    # zaten güvenli (API hatası/kilitli key/şüpheli uzunlukta orijinali
    # korur); burada AYRICA sarmalıyoruz ki öngörülmedik bir hata bile
    # olsa bu OPSİYONEL iyileştirme adımı ana çeviri akışını ASLA
    # bozamasın — translated zaten başarıyla üretildi, kaybedilmemeli.
    deferrals = int(draft.get("erteleme", 0)) if draft else 0
    try:
        mode = refine_mode()
        if mode != "off":
            rmodel = review_model()
            # Başka model: paylar model başına, kilit durumu da ayrı tutulmalı (ayrı istemci listesi).
            rclients, rkey = ((clients, key_index) if rmodel == gc.MODEL
                              else (gc.get_clients(quiet=True), [0]))
            if mode == "apply" and deferrals >= MAX_REVIEW_DEFERRALS:
                print(f"    Gözden geçirme {deferrals} kez ertelendi; anahtarlar yine kilitliyse atlanacak.")
            translated = refine_translation(
                model_text, translated, rclients, rkey, title,
                memory_ctx=review_ctx, protected_str=protected_str,
                model=rmodel, dry_run=(mode == "dry"),
                defer_on_lock=(mode == "apply" and deferrals < MAX_REVIEW_DEFERRALS),
            )
    except gc.AllKeysLockedError as e:
        # Yalnızca defer_on_lock ile gelir: çeviri kaybolmasın, gözden geçirme de atlanmasın.
        _save_draft(draft_path, chunk_text, translated, deferrals + 1)
        write_status(status, f"parça: bölüm {chapter_idx+1}/{total} - {part_idx+1}/{total_parts} çevrildi, "
                             f"gözden geçirme bekliyor ({deferrals + 1}/{MAX_REVIEW_DEFERRALS})")
        _schedule_retry(e.wait_seconds, "gözden geçirme yapılamadı, çeviri taslak olarak saklandı")
        return
    except Exception as e:
        print(f"    Uyarı: gözden geçirme adımında beklenmeyen hata ({e}), "
              f"orijinal çeviri korunuyor.")

    if repeat_runs:
        expanded = repetition.expand(translated, repeat_runs)
        if expanded is None:
            # Model kopyaları birleştirmiş ya da başka biçimde yazmış: kısaltılmış çeviri yazılır
            # (kitap durmasın), parça kitap sonu incelemesi için not edilir.
            part_key = f"{chapter_idx:03d}_{part_idx:02d}"
            print(f"  Uyarı: tekrar çeviride bulunamadı, {part_key} kısaltılmış hâliyle yazılıyor.")
            notes = status.setdefault("tekrar_acilamadi", [])
            if part_key not in notes:
                notes.append(part_key)
        else:
            translated = expanded
    with open(translated_path, "w", encoding="utf-8") as f:
        f.write(translated)
    subprocess.run(["git", "add", translated_path])
    _drop_draft(draft_path)
    queue_state.clear(status)
    write_status(status, f"parça: bölüm {chapter_idx+1}/{total} "
                          f"- {part_idx+1}/{total_parts}")

    # Bölümün tüm parçaları bitti mi?
    all_done = all(
        os.path.exists(f"{translated_dir}/{chapter_idx:03d}_{p:02d}.txt")
        for p in range(total_parts)
    )
    if all_done:
        pieces = []
        for p in range(total_parts):
            with open(f"{translated_dir}/{chapter_idx:03d}_{p:02d}.txt",
                      encoding="utf-8") as f:
                pieces.append(f.read())
        full_translation = "\n\n".join(pieces)

        # Bölüm başlığını TEK şablona oturt ("Bölüm N: Başlık", bkz.
        # lib/chapter_titles.py). Model başlık satırını bazen "Chapter N",
        # bazen "Bölüm N" yazıyor, bazen de hiç yazmıyor — bunu burada
        # kodla düzeltiyoruz. Başlık düzeltmesi hiçbir koşulda bölümün
        # yazılmasını engellemez (hata olursa metin olduğu gibi kalır).
        try:
            full_translation, title_warn = chapter_titles.enforce_title_line(
                title, full_translation,
                translate_fn=lambda sub: _translate_subtitle(clients, key_index, sub),
                known=memory.setdefault("alt_basliklar", {}),
            )
            if title_warn:
                print(f"  Başlık: {title_warn}")
        except Exception as e:
            print(f"  Uyarı: başlık şablonu uygulanamadı ({e}); metin olduğu gibi yazılıyor.")

        out_path = f"{output_dir}/{chapter_idx+1:03d}_{book_slug}.txt"
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(f"# {title}\n\n{full_translation}\n")

        # Yeni adlar bölüm BAŞINDA öğrenildi (learn_new_names); sonda yalnızca özet kalır.
        try:
            memory = mem.add_summary(memory, title, full_translation,
                                      clients, key_index)
        except gc.AllKeysLockedError:
            status["ozeti_eksik"] = {"no": chapter_idx + 1, "baslik": title}
            print("Uyarı: bölüm özeti yazılamadı (tüm keyler kilitli); sonraki bölüm başlarken tamamlanacak.")
        # Seri her zaman kazanır: overlay'i bölüm sonunda yine (LLM'siz) uyguluyoruz.
        memory = series_lib.apply_previous_volume(memory, previous)
        memory = series_lib.apply_overlay(memory, series_data)
        mem.save(output_dir, memory)

        # Bu bölümün kuyruk dosyalarını temizle (artık gerekmiyorlar)
        for p in range(total_parts):
            for d in (originals_dir, translated_dir):
                fp = f"{d}/{chapter_idx:03d}_{p:02d}.txt"
                if os.path.exists(fp):
                    os.remove(fp)
                    subprocess.run(["git", "rm", "-f", "--ignore-unmatch", fp])
        meta_path = _chapter_meta_path(originals_dir, chapter_idx)
        if os.path.exists(meta_path):
            os.remove(meta_path)
            subprocess.run(["git", "rm", "-f", "--ignore-unmatch", meta_path])

        status["completed"] = chapter_idx + 1
        subprocess.run(["git", "add", out_path,
                        os.path.join(output_dir, mem.MEMORY_FILE)])
        write_status(status, f"status: {chapter_idx+1}/{total}")
        print(f"[{chapter_idx+1}/{total}] Bölüm tamamlandı: {title}")

    # Sırada başka parça var mı? Varsa kendimi tetikle, yoksa kitap bitti
    # — review.yml'e açıkça devrediyoruz (workflow_run zincirlemesi yerine
    # açık tetikleme kullanıyoruz, geçmişte çift-tetiklenme sorunlarına yol
    # açmıştı).
    branch = current_branch()
    if _next_part(originals_dir, translated_dir) is not None:
        print("Sıradaki parça için kendimi tetikliyorum...")
        trigger_workflow("queue-worker.yml", branch=branch)
    else:
        status["status"] = "completed"
        status["current_chapter"] = ""
        write_status(status, "status: completed")
        print("Kitabın çevirisi tamamlandı! Review'e devrediliyor...")
        trigger_workflow("review.yml", branch=branch)


if __name__ == "__main__":
    try:
        main()
    finally:
        summary = gc.usage_summary()
        if summary:
            print(summary)
