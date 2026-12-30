"""
eptran — review.py
Çevrilmiş .txt dosyalarını review eder:
  1. Boilerplate temizle
  2. Sözlük destekli İngilizce kelime düzeltmesi (NER çağrısı YOK,
     hafızadaki whitelist + dictionary.py kullanılır) — LLM çağrısı
     SADECE gerçek bir sorun (yabancı kelime kalıntısı) bulunursa yapılır

NOT (Temmuz 2026): Eskiden burada bir de sliding_window.review_chunks()
adımı vardı — her chunk'ı (+ chunk sınırlarındaki "köprüleri") koşulsuz
olarak LLM'e tekrar yollayıp "düzelt" diyordu. Bu, translate.py'nin her
chunk'ı birbirinden bağımsız (önceki chunk'ın çevirisini GÖRMEDEN)
çevirmesinin yarattığı üslup/terim dikişlerini SONRADAN yamak içindi.
Artık translate_chapter() bir önceki parçanın çevrilmiş son birkaç
cümlesini bağlam olarak alıyor (bkz. queue_worker.py'deki prev_tail),
yani dikiş sorunu KAYNAĞINDA büyük ölçüde önleniyor. Bu da her bölümü
ikinci kez baştan sona LLM'e sokan (ve review'ı günler sürdüren)
koşulsuz geçişi gereksiz kıldı — kaldırdık. Kalan review_fix.fix_text()
zaten ucuz: sadece gerçek bir İngilizce kalıntı bulursa LLM çağırıyor.
"""
import os
import time

from lib import auto_fixes, boilerplate, groq_client as gc, memory as mem, review_fix, source_checks
from lib import qa_mode
from lib.git_utils import read_status, write_status, is_stale_running, trigger_workflow, current_branch
from lib import dictionary

STATUS_FILE = "status.json"
# review.yml'in job timeout'u 60 dakika — bunun biraz altında (50 dk)
# bir zaman bütçesi kullanıp, iş yarım kalırsa job'un ZORLA öldürülmesini
# beklemeden düzgün bir checkpoint bırakarak çıkıyoruz. Aradaki 10
# dakikalık pay: checkout/kurulum adımları + son commit için.
TIME_BUDGET_SECONDS = 50 * 60
# Anahtarlar kilitliyken (Groq günlük/dakikalık pay) bu kadarına kadar iş içinde beklenir, sonra
# kaldığı yerden sürülür. Daha uzunsa durum "paused" olur ve queue-retry.yml kilit açılınca review'u
# yeniden tetikler. Eskiden her kilitte iş durup translate.yml'in 6 saatlik taramasını bekliyordu
# (knh-3, 24 Aralık: 394 sn'lik kilit yüzünden; sıradaki kitap da onunla birlikte bekledi).
INLINE_LOCK_WAIT = 15 * 60


def review_file(filepath: str, clients: list, key_index: list, memory: dict,
                 checkpoint_path: str, deadline: float, source_text: str = None) -> bool:
    """Döner: bu dosyanın review'u TAMAMEN bitti mi (True/False)."""
    with open(filepath, encoding="utf-8") as f:
        raw = f.read()

    # Başlık satırını gövdeden ayır
    lines = raw.split("\n", 2)
    if lines[0].startswith("#"):
        title_line = lines[0]
        title_text = title_line.lstrip("#").strip()
        body = lines[2].strip() if len(lines) > 2 else ""

        # Başlık boilerplate VE gövde de boş/kısaysa dosyayı temizle
        if boilerplate.is_boilerplate(title_text) and len(body) < 100:
            print(f"  Boilerplate dosya temizleniyor: {title_text[:60]}")
            open(filepath, "w").close()
            return True
    else:
        title_line = None
        body = raw.strip()

    # Boilerplate blokları ve lisans bölümlerini temizle
    body = boilerplate.clean(body)
    if len(body) < 100:
        print(f"  İçerik kalmadı, dosya temizleniyor.")
        open(filepath, "w").close()
        return True

    # Sözlük destekli İngilizce kelime düzeltmesi (NER çağrısı yok, LLM
    # çağrısı SADECE gerçek bir yabancı-kelime kalıntısı bulunursa olur)
    print(f"  Paragraf taraması (sözlük destekli)...")
    fixed_body, is_complete = review_fix.fix_text(
        body, clients, key_index, memory,
        checkpoint_path=checkpoint_path, deadline=deadline, source_text=source_text,
    )
    if not is_complete:
        return False

    final = f"{title_line}\n\n{fixed_body}\n" if title_line else fixed_body + "\n"

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(final)
    return True


def _review_waiting_for_locks(run, deadline: float, fname: str, sleep=None, now=None):
    """run()'ı çalıştırır; anahtarlar kısa süre kilitliyse (INLINE_LOCK_WAIT ve zaman bütçesi içinde)
    bekleyip yeniden dener (review_fix checkpoint'ten sürer). Uzun kilitte AllKeysLockedError'ı
    çağırana bırakır."""
    sleep = sleep or time.sleep
    now = now or time.time
    while True:
        try:
            return run()
        except gc.AllKeysLockedError as e:
            wait = max(int(e.wait_seconds or 0), 1)
            if wait > INLINE_LOCK_WAIT or now() + wait + 180 > deadline:
                raise
            print(f"  Tüm keyler kilitli ({wait}s) — bekleniyor, sonra '{fname}' kaldığı yerden sürecek.")
            sleep(wait + 5)


def main():
    status = read_status()

    if status.get("status") != "completed":
        print("Çeviri henüz tamamlanmamış.")
        return

    review_status = status.get("review_status")
    if review_status == "paused":
        print("Review anahtar kilidi yüzünden durmuştu, kaldığı yerden devam ediliyor.")
    elif review_status == "running":
        if not is_stale_running(status):
            print("Review zaten aktif çalışıyor.")
            return
        print("Review stale, kaldığı yerden devam ediliyor.")
    elif review_status == "completed":
        print("Review zaten tamamlanmış.")
        return

    book_slug = status.get("book")
    if not book_slug:
        print("status.json'da book bilgisi yok.")
        return

    output_dir = f"output/{book_slug}"
    txt_files = sorted(f for f in os.listdir(output_dir) if f.endswith(".txt"))
    if not txt_files:
        print("Düzeltilecek .txt dosyası bulunamadı.")
        return

    clients = gc.get_clients()
    key_index = [0]

    # Hafızayı yükle (whitelist/sözlük düzeltmesi için)
    memory = mem.load(output_dir)
    print(f"Hafıza yüklendi: {len(memory.get('characters', {}))} karakter, "
          f"{len(memory.get('terms', {}))} terim, "
          f"{len(memory.get('summaries', []))} özet")

    # Terim tutarlılığı bayrağı İngilizce kaynakta kanıt ister (lib/review_fix.source_windows); kaynak
    # okunamazsa yalnızca o denetim atlanır, İngilizce kalıntı düzeltmesi sürer.
    try:
        en_chapters = source_checks.source_chapters(book_slug)
    except Exception as e:
        print(f"Uyarı: İngilizce kaynak okunamadı ({e}); terim tutarlılığı denetlenmeyecek.")
        en_chapters = []

    review_done = status.get("review_completed", 0)
    total = len(txt_files)

    status.update({"review_status": "running", "review_total": total,
                   "review_completed": review_done})
    write_status(status, f"review: {review_done}/{total}")

    print(f"Review başlıyor: {book_slug} — {total} dosya ({review_done} tamamlandı)")

    deadline = time.time() + TIME_BUDGET_SECONDS

    for i, fname in enumerate(txt_files):
        if i < review_done:
            print(f"[{i+1}/{total}] Atlanıyor: {fname}")
            continue

        filepath = os.path.join(output_dir, fname)
        checkpoint_path = f"{output_dir}/.review_checkpoint_{fname}.json"
        no = int(fname[:3]) if fname[:3].isdigit() else 0   # n. İngilizce bölüm n numaralı dosyadır
        source_text = source_checks._en_body(en_chapters[no - 1]) if 1 <= no <= len(en_chapters) else None
        print(f"[{i+1}/{total}] Review: {fname}")
        try:
            completed = _review_waiting_for_locks(
                lambda: review_file(filepath, clients, key_index, memory, checkpoint_path, deadline,
                                    source_text),
                deadline, fname)
        except gc.AllKeysLockedError as e:
            # review_fix.fix_paragraph() içindeki gc.call() bunu fırlatabilir
            # (bkz. groq_client.py) — eskiden bu, review.py'yi yakalanmamış
            # bir exception olarak ÇÖKERTİYORDU (job kırmızı X ile bitiyordu),
            # ama her çöküşten önce o ana kadarki dosyalar zaten commit'lendiği
            # için ilerleme kayboldu değil, sadece her seferinde gereksiz bir
            # hata + yeniden başlatma döngüsü oluşuyordu. Artık burada
            # yakalayıp run'ı TEMİZ bir şekilde durduruyoruz (review_status
            # "running" kalır) — bir sonraki tetiklemede bu dosyadan devam
            # edilecek. Aşağıdaki "review tamamlandı" finalizasyonuna
            # gitmemesi için doğrudan return ediyoruz.
            wait = max(int(e.wait_seconds or 0), 1)
            status["review_status"] = "paused"
            write_status(status, f"review: {i}/{total} (anahtarlar kilitli, {wait}s sonra sürecek)")
            print(f"  Tüm keyler kilitli ({wait}s) — bu run burada duruyor; kilit açılınca "
                  f"queue-retry.yml review'u '{fname}'den sürdürecek.")
            trigger_workflow("queue-retry.yml", branch=current_branch(),
                             wait_seconds=str(wait), workflow="review.yml")
            return

        if not completed:
            # Zaman bütçesi doldu (büyük dosya, tek run'da bitmedi).
            # review_fix.fix_text() zaten paragraf-bazlı checkpoint'i
            # commit'e hazır hale getirdi (git add edildi) — burada
            # sadece status'u "running" bırakıp run'ı düzgünce
            # sonlandırıyoruz. Bir sonraki tetiklemede bu dosya AYNI
            # noktadan (baştan değil) devam edecek. Eskiden bu senaryo
            # hiç ele alınmıyordu — job 60 dk'da zorla öldürülüyordu ve
            # hiçbir checkpoint olmadığı için bir sonraki run dosyayı
            # SIFIRDAN deniyordu, büyük dosyalar asla bitmiyordu (gerçek
            # bir kitapta 4 gün boyunca aynı dosyada takılı kalmıştık).
            # Eskiden durum "running" kalıp run bitiyordu; review'u sürdüren tek şey translate.yml'in
            # 6 saatlik taramasıydı (30 dk bayatlık eşiği, GitHub cron'u da saatlerce gecikebiliyor) ve
            # sıradaki kitap da onu bekliyordu. Artık "paused" yazılıp review.yml aynı dal için yeniden
            # tetikleniyor: eşzamanlılık grubu (review.yml) yüzünden bu run bitince başlar, "paused"ı
            # görür ve checkpoint'ten sürer. Her run en az bir paragraf ilerlediği için döngü sonludur.
            status["review_status"] = "paused"
            write_status(status, f"review: {i}/{total} (parça bazlı devam ediyor: {fname})")
            print(f"  Bu run'da zaman bitti, '{fname}' henüz tamamlanmadı — "
                  f"review.yml yeniden tetikleniyor, kaldığı paragraftan devam edecek.")
            trigger_workflow("review.yml", branch=current_branch())
            return

        status["review_completed"] = i + 1
        status["review_current"] = fname
        write_status(status, f"review: {i+1}/{total}")
        # Not: dictionary.flush() review_fix.fix_text() içinde her dosya
        # sonunda çağrılır, learned_words.json güncellenmiş olur.
        # write_status() -> git_push() "git add -A" kullandığı için
        # learned_words.json değişikliği otomatik commit'e dahil olur.

    # Boş kalan dosyaları sil
    for fname in txt_files:
        fp = os.path.join(output_dir, fname)
        if os.path.exists(fp) and os.path.getsize(fp) == 0:
            os.remove(fp)
            print(f"  Boş dosya silindi: {fname}")

    # Kotasız düzeltmeler (lib/auto_fixes.py). Çeviri sırasında da uygulanıyor; burada bir kez daha:
    # düzeltme eklenmeden önce çevrilmiş bölümler ve yukarıdaki LLM düzeltmelerinin yazdıkları için.
    try:
        fixed = auto_fixes.fix_book(book_slug, output_dir)
        print(f"Kodla düzeltildi: {auto_fixes.describe(fixed) or 'bir şey yok'}.")
    except Exception as e:
        print(f"Uyarı: kotasız düzeltmeler uygulanamadı ({e}); review sürüyor.")

    status.update({"review_status": "completed", "review_current": ""})
    write_status(status, "review: completed")
    # NOT (Eylül 2026): eskiden burada doğrudan convert.yml tetiklenirdi —
    # yani Gemini QA denetimi (qa.yml) hiçbir zaman kendiliğinden
    # başlamıyordu, sadece elle tetiklenirse çalışıyordu ve genelde
    # convert.py çoktan PR'ı açtıktan SONRA yetişiyordu. Artık review
    # bitince önce qa.yml tetikleniyor; o da (denetim + Qwen düzeltmeleri +
    # seri önerisi bitince) convert.yml'i kendisi tetikliyor — böylece
    # epub, QA düzeltmeleri UYGULANMIŞ haliyle ciltleniyor.
    # QA (Gemini) varsayılan olarak otomatik zincirde DEĞİL (QA_AUTO=1 ile açılır): bir kitapta
    # bölüm başına bir istek harcayıp günlük kotayı tüketiyor (bkz. lib/qa_mode.py).
    if qa_mode.qa_auto_enabled():
        print("Review tamamlandı. QA denetimi (Gemini) tetikleniyor...")
        trigger_workflow(
            "qa.yml",
            branch=current_branch(),
            slug=book_slug,
            apply_fixes="true",
            run_series_suggest="true",
        )
    else:
        print("Review tamamlandı. QA otomatik değil (QA_AUTO=1 değil); ciltleme tetikleniyor. "
              "QA gerekirse qa.yml elle çalıştırılabilir.")
        trigger_workflow("convert.yml", branch=current_branch())


if __name__ == "__main__":
    main()
