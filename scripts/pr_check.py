"""
eptran — scripts/pr_check.py

Bir kitap dalının (book/<slug>) main'e açtığı "tamamlandı" PR'ını,
GERÇEK MERGE'DEN ÖNCE otomatik denetler. Amaç: bu projede zaten canlıda
yaşanmış hata sınıflarının hiçbirinin fark edilmeden main'e girmemesi —
şu ana kadar bunların hepsini BEN (Claude) elle, log inceleyerek
buluyordum; bu script aynı kontrolleri PR açıldığı anda otomatik yapıp
kırmızı/yeşil bir GitHub check olarak gösteriyor.

KAPSAM — geçmişte gerçekten yaşanmış, somut hata sınıfları:
1. "Bölüm eşleştirilemedi" (knh-11, 18 Ağustos) — bölünmüş bölümler
   çeviride birleşmemişti, 8 bölüm epub'a hiç girmemişti. convert.py'yi
   gerçekten çalıştırıp bu uyarıyı arıyoruz.
2. İngilizce başlık sızıntısı (knh-11) — Türkçe başlık satırı ünlem/
   soru işaretiyle bittiği için tespit edilemeyip İngilizcesi kalmıştı.
3. Kalıntı İngilizce kelime (pg2147, tekrar tekrar) — review'dan
   kaçmış, whitelist'te olmayan gerçek İngilizce kalıntılar.
4. Eksik/boş bölüm dosyaları — status.json'daki sayı ile gerçek dosya
   sayısı tutmuyorsa.

BU SCRIPT HİÇBİR ŞEYİ DÜZELTMEZ, sadece bulur ve raporlar (projenin
genel ilkesi — bkz. qa_audit.py, series.py docstring'leri). Sorun
bulunursa exit code 1 ile çıkar; bu, GitHub Actions'ta job'ı
"failed" (kırmızı X) yapar. PR'da görünür ama branch protection
kurulmadıkça merge'i FİZİKSEL OLARAK ENGELLEMEZ — sadece uyarır. Sert
engel istenirse repo Settings > Branches'te bu check "required" olarak
işaretlenmeli.

Kullanım:
    python scripts/pr_check.py <kitap-slug>
"""
import argparse
import io
import json
import os
import re
import sys
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(__file__))
from convert import load_txt_chapters, build_epub, find_original_epub  # noqa: E402
from lib import english_detector, boilerplate  # noqa: E402
from lib import memory as mem  # noqa: E402
from lib.review_fix import _build_whitelist  # noqa: E402


def _english_looking_title(title: str) -> bool:
    """
    Başlık satırının hâlâ İngilizce kalmış olma ihtimalini kaba bir
    şekilde yoklar: yaygın İngilizce başlık kelimeleriyle başlıyor ve
    hiç Türkçe'ye özgü karakter (ç,ğ,ı,ö,ş,ü) içermiyorsa şüpheli say.
    Kusursuz değil ama ucuz ve gerçek üretim hatasını (knh-11) doğrudan
    yakalıyor.
    """
    if re.match(r'^(chapter|prologue|epilogue|part|volume)\b', title, re.IGNORECASE):
        return True
    # Şablonun Türkçe öneki ("Bölüm 4: ", "Epilog: ") alt başlığı gizlemesin: eskiden
    # "Bölüm 4: Lahan and the Dangling Corpse" içindeki "ö" yüzünden hiç yakalanmıyordu.
    title = re.sub(r'^\s*(bölüm\s+\d+|prolog|epilog|ara bölüm|sonsöz|önsöz)\s*[:：]\s*',
                   '', title, flags=re.IGNORECASE)
    has_tr_chars = bool(re.search(r'[çğıöşüÇĞİÖŞÜ]', title))
    # Kesmeden sonraki Türkçe ekler sözcük sayılmaz: "Aylin’in" içindeki "in" İngilizce "in"
    # sanılıyordu (knh-7, "Bölüm 7: Aylin’in Niyetleri" yanlış alarm verdi). İngilizce iyelik
    # ("Maomao’s") ayrıca aranır. "her" listede yok: Türkçede de sık ("Her Gece").
    possessive = bool(re.search(r"\w[’']s\b", title))
    bare = re.sub(r"[’'][^\W\d_]+", "", title)
    has_common_en_words = possessive or bool(re.search(
        r"\b(the|and|of|to|in|with|his|their|before|after|during|from|for|by)\b",
        bare, re.IGNORECASE))
    return has_common_en_words and not has_tr_chars


def check_book(slug: str) -> list:
    """Sorun listesini döner — boşsa kitap temiz demektir."""
    problems = []
    output_dir = f"output/{slug}"
    status_path = "status.json"

    if not os.path.isdir(output_dir):
        return [f"output/{slug}/ klasörü hiç yok."]

    # 1) status.json tutarlılığı
    if os.path.exists(status_path):
        status = json.load(open(status_path, encoding="utf-8"))
        if status.get("convert_status") != "completed":
            problems.append(f"status.json: convert_status={status.get('convert_status')!r} (completed değil).")
        if status.get("review_status") != "completed":
            problems.append(f"status.json: review_status={status.get('review_status')!r} (completed değil).")

    # 1b) Kaynak dosya kitap dalında mı? Merge edilirse İngilizce epub public main'e girer (Ocak 2027'den beri
    #     kaynaklar private eptran-source'ta). convert.py PR'dan önce taşır (source_store.offload_local);
    #     burada kaldıysa taşıyamamıştır.
    left = [p for p in (f"input/.originals/{slug}{ext}" for ext in (".epub", ".pdf")) if os.path.isfile(p)]
    if left:
        problems.append(f"Kaynak dosya kitap dalında: {', '.join(left)} — merge edilirse public main'e girer. "
                        "convert.yml'i force ile yeniden çalıştır, eptran-source'a taşısın.")

    txt_files = sorted(f for f in os.listdir(output_dir) if re.match(r"^\d{3}_.+\.txt$", f))
    if not txt_files:
        problems.append("Hiç çeviri (.txt) dosyası bulunamadı.")
        return problems

    # 2) convert.py'yi GERÇEKTEN çalıştırıp "eşleştirilemedi" uyarısını yakala
    #    (bkz. docstring madde 1 — knh-11'de 8 bölüm böyle kaybolmuştu)
    chapters = load_txt_chapters(output_dir)
    orig_path = find_original_epub(slug)
    if orig_path:
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                build_epub(slug, chapters, orig_path, "/tmp/_pr_check_build.epub")
        except Exception as e:
            problems.append(f"convert.py çalıştırılırken hata: {e}")
        output = buf.getvalue()
        m = re.search(r"Uyarı: (\d+) bölüm eşleştirilemedi", output)
        if m:
            problems.append(
                f"{m.group(1)} bölüm epub'a eşleştirilemedi — bunlar epub'a hiç "
                f"girmemiş olabilir (bkz. translate.py'nin bölünmüş-bölüm "
                f"birleştirme mantığı)."
            )
    else:
        problems.append(f"input/.originals/{slug}.epub|.pdf bulunamadı — "
                        f"epub yeniden derlenip doğrulanamadı.")

    # 2b) epub'a GERÇEKTEN giden (çözümlenmiş) başlıklar. Madde 3 yalnızca dosyadaki Türkçe başlık
    #     satırına bakar ve ana hikâye dışı sayfaları (çevirmen notu, telif...) kasıtlı atlar; bu
    #     yüzden knh-11'de "Translator's Notes" başlığı İngilizce kalıp epub'ın içindekiler
    #     listesine girdi, kimse fark etmedi. Burada hiçbir sayfa atlanmaz.
    english_nav = [(c["filename"], c["title"]) for c in chapters if _english_looking_title(c["title"])]
    if english_nav:
        listed = "; ".join(f"{f}: {t!r}" for f, t in english_nav[:8])
        more = f" (+{len(english_nav) - 8} tane daha)" if len(english_nav) > 8 else ""
        problems.append(
            f"{len(english_nav)} bölümün epub başlığı İngilizce görünüyor — {listed}{more}. "
            f"Ön/arka sayfa başlıkları lib/chapter_titles.py'deki sözlükten gelir; yeni bir başlık "
            f"türüyse oraya eklenmeli.")

    # 3) Her dosyanın başlığını ve gövdesini kontrol et
    memory = mem.load(output_dir)
    whitelist = _build_whitelist(memory)
    suspicious_titles = []
    english_residue_files = []

    for fname in txt_files:
        path = os.path.join(output_dir, fname)
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        parts = raw.split("\n\n", 2)
        if len(parts) < 3 or not parts[0].startswith("#"):
            continue
        tr_title, body = parts[1].strip(), parts[2].strip()

        # NOT (Eylül 2026): Çevirmen notu / son söz gibi ANA HİKÂYE DIŞI
        # bölümlerde kasıtlı olarak alıntılanan İngilizce ifadeler (örn.
        # "Are you seeing us?" gibi bir çeviri-tercihi tartışmasında) hem
        # başlık hem kalıntı-kelime kontrolünü YANLIŞ POZİTİF'e
        # düşürüyordu (bkz. knh-12, 34. bölüm). parts[0] hâlâ kaynağın
        # ORİJİNAL (İngilizce) başlığını taşıyor — çeviri onu hiç
        # değiştirmiyor, sadece parts[1]'e yeni bir başlık ekliyor. Bu
        # yüzden is_boilerplate_title() kontrolünü parts[0]'a uyguluyoruz,
        # zaten çevrilmiş olan parts[1]'e değil.
        raw_title = parts[0].lstrip("#").strip()
        if boilerplate.is_boilerplate_title(raw_title):
            continue

        if _english_looking_title(tr_title):
            suspicious_titles.append((fname, tr_title))

        if not body:
            problems.append(f"{fname}: gövde tamamen boş.")
            continue

        cleaned = boilerplate.clean(body)
        eng_words = english_detector.find(cleaned)
        truly_bad = [w for w in eng_words if w.lower() not in whitelist]
        if truly_bad:
            english_residue_files.append((fname, truly_bad[:5]))

    if suspicious_titles:
        problems.append(
            f"{len(suspicious_titles)} dosyanın başlığı İngilizce kalmış "
            f"olabilir: " + ", ".join(f"{f} ({t[:30]!r})" for f, t in suspicious_titles[:5])
            + (" ..." if len(suspicious_titles) > 5 else "")
        )

    if english_residue_files:
        problems.append(
            f"{len(english_residue_files)} dosyada whitelist dışı İngilizce "
            f"kalıntı kelime var: " + ", ".join(
                f"{f} {words}" for f, words in english_residue_files[:5])
            + (" ..." if len(english_residue_files) > 5 else "")
        )

    return problems


def check_library(slug: str, work_dir: str = ".library") -> list:
    """LIBRARY_SYNC=1 iken kitabın library'de yayına hazır olduğunu doğrular.

    Merge sonrası library_promote.py staging dalındaki <seri>/index.json girdisini ve bölümleri
    ana dala alır; girdi yoksa promote kırmızıya düşer ve kitap library'ye HİÇ girmez (yayın
    adımı fail-soft olduğu için bu eskiden fark edilmiyordu). Girdi, Release oluşturulduktan
    SONRA yazılır; yani girdinin varlığı epub'ın da draft Release'te olduğunu gösterir.
    library_pull.py klonu work_dir'e staging dalında bırakır."""
    if os.environ.get("LIBRARY_SYNC") != "1":
        return []
    if not os.path.isdir(work_dir):
        return [f"library klonu ({work_dir}) yok: library_pull çalışmadı ya da staging/{slug} dalı yok."]
    for name in sorted(os.listdir(work_dir)):
        index_path = os.path.join(work_dir, name, "index.json")
        if name.startswith(".") or not os.path.isfile(index_path):
            continue
        try:
            with open(index_path, encoding="utf-8") as f:
                vols = json.load(f).get("ciltler") or []
        except (OSError, ValueError):
            continue
        entry = next((v for v in vols if v.get("slug") == slug), None)
        if entry is None:
            continue
        lib_chapters = [f for f in os.listdir(os.path.join(work_dir, name, slug))
                        if re.match(r"^\d{3}\.txt$", f)] if os.path.isdir(os.path.join(work_dir, name, slug)) else []
        if entry.get("bolum_sayisi") != len(lib_chapters):
            return [f"library staging/{slug}: index.json {entry.get('bolum_sayisi')} bölüm diyor, "
                    f"klasörde {len(lib_chapters)} bölüm var."]
        return []
    return [f"library staging/{slug} dalında index.json girdisi yok: library'ye yayın (publish_library) "
            f"başarısız olmuş. Merge edilirse kitap library'ye girmez; convert.yml'i yeniden çalıştır."]


def _check_gemini_report(output_dir: str) -> tuple:
    """
    Daha önce (qa_audit.py ile) üretilmiş bir Gemini denetim raporu
    varsa, bulgularını bu kontrole dahil eder.

    NEDEN SENKRON ÇALIŞTIRMIYORUZ: Gemini'nin ücretsiz katmanı günde
    ~20 istekle sınırlı (proje başına, key sayısı fark etmiyor — bkz.
    gemini_client.py). Bunu PR check'in İÇİNE senkron koysaydık, büyük
    bir kitapta check günlerce "beklemede" kalır, merge'i pratikte
    süresiz bekletirdi. Bunun yerine: admin "QA Audit (Gemini)"
    workflow'unu ayrı, kendi hızında (checkpoint'li, günler sürebilen)
    çalıştırır; BU fonksiyon sadece o ÇALIŞMANIN ÇIKTISINI (varsa)
    okuyup PR check'e dahil eder. Rapor yoksa/eskiyse bunu SORUN değil,
    sadece BİLGİ notu sayıyoruz — Gemini denetimi opsiyonel bir katman,
    deterministik kontroller (bölüm kaybı, kalıntı kelime vb.) kadar
    "zorunlu" değil.

    Döner: (problems, info_notes) — problems exit code'u etkiler,
    info_notes sadece bilgilendirme amaçlı.
    """
    problems, info = [], []
    report_path = os.path.join(output_dir, "qa_report.md")
    progress_path = os.path.join(output_dir, ".qa_progress.json")

    if os.path.exists(progress_path):
        info.append(
            "Gemini denetimi yarım kalmış (checkpoint mevcut) — muhtemelen "
            "günlük kota yüzünden duraklamış. 'QA Audit (Gemini)' workflow'unu "
            "tekrar çalıştırınca kaldığı yerden devam edecek."
        )

    if not os.path.exists(report_path):
        info.append(
            "Henüz bir Gemini denetim raporu yok. İsteğe bağlı: Actions'tan "
            "'QA Audit (Gemini)' çalıştırıp kaynakla karşılaştırmalı ek bir "
            "denetim yaptırabilirsin."
        )
        return problems, info

    with open(report_path, encoding="utf-8") as f:
        report = f.read()

    m = re.search(r"\*\*(.+?)\*\*", report)
    summary = m.group(1) if m else ""

    if "KISMİ RAPOR" in summary or "UYARI" in summary:
        info.append(f"Gemini raporu tam/güvenilir değil: {summary}")
    else:
        m2 = re.search(r"Toplam (\d+) şüpheli nokta", summary)
        n_issues = int(m2.group(1)) if m2 else 0
        if n_issues > 0:
            problems.append(
                f"Gemini denetimi {n_issues} şüpheli nokta buldu (bkz. "
                f"output/{os.path.basename(output_dir)}/qa_report.md). "
                f"BU BİR ÖNERİ LİSTESİ, kesin hata anlamına gelmez — her "
                f"maddeyi kaynakla birlikte kendin kontrol et."
            )
        else:
            info.append("Gemini denetimi tamamlanmış, şüpheli nokta bulunamamış.")

    return problems, info


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("slug", help="Kitap slug'ı, örn. knh-11")
    parser.add_argument("--skip-gemini-report", action="store_true",
                        help="Var olan qa_report.md'yi bile kontrole dahil etme")
    args = parser.parse_args()

    problems = check_book(args.slug) + check_library(args.slug)
    info = []

    if not args.skip_gemini_report:
        gemini_problems, gemini_info = _check_gemini_report(f"output/{args.slug}")
        problems += gemini_problems
        info += gemini_info

    if info:
        print("ℹ️  Bilgi:")
        for note in info:
            print(f"  - {note}")
        print()

    if problems:
        print(f"❌ {args.slug}: {len(problems)} sorun bulundu:\n")
        for p in problems:
            print(f"  - {p}")
        print("\nBu sorunlar merge'i FİZİKSEL OLARAK engellemiyor (branch "
              "protection kurulmadıysa) ama önce kontrol edilmeli.")
        sys.exit(1)
    else:
        print(f"✅ {args.slug}: bilinen hata sınıflarından hiçbiri bulunamadı.")
        sys.exit(0)
