"""
eptran — translate.py

Artık çeviri yapmıyor: epub/pdf'ten bölümleri çıkarır, kelime-hedefli
parçalara böler ve output/<slug>/.originals/ altına yazar ("ön-bölme").
Gerçek çeviriyi parça parça yapan queue_worker.py'yi tetikleyip çıkar.
Ayrıca kuyrukta iş varken bir güvenlik ağı görevi de görür (bkz. main()).
"""
import os
import re
import json
import shutil
import subprocess
from datetime import datetime, timezone

import ebooklib
from ebooklib import epub
from bs4 import BeautifulSoup

from lib import auto_fixes, boilerplate, groq_client as gc, unicode_cleaner, series as series_lib, pitfalls, qa_mode, existing_books, queue_state, typography, source_store, epub_read
from lib.git_utils import (
    write_status, trigger_workflow, create_book_branch,
    list_active_book_branches, peek_remote_file, is_stale_running, git_push,
)

STATUS_FILE = "status.json"

# QA denetimi bittikten sonra COZULMEMIS bulgu kalirsa (apply_qa_fixes duzeltemedi)
# periyodik tarama kac kez daha duzeltme denesin? Sonra kitap cozulmemis bulgularla
# ciltlenip PR'a gider (pr_check kirmizi gosterir, karar insana kalir) —
# aksi halde sonsuza kadar yeniden dener ve Gemini kotasini yer.
MAX_QA_ATTEMPTS = 3


# ── Bölüm çıkarma ─────────────────────────────────────────────────────────────

# Bir paragraf içindeki satırların ortalama uzunluğu bu eşiğin
# ÜZERİNDEYSE düzyazı hard-wrap kalıntısı sayılır (kaynağın 70-75
# karakarde sert satır kaydırması, satır sonlarını ANLAMSIZ kılar);
# ALTINDAYSA şiir/dize sayılır (satır sonları KASITLI, korunmalı).
# Gerçek verilerle doğrulandı (pg2147): kırık düzyazı paragrafı ~59
# karakter/satır, "The Raven" epigrafı ~49.5, "Haunted Palace" dizesi
# ~30.5 — 55 eşiği ikisini net ayırıyor.
_HARDWRAP_AVG_LEN_THRESHOLD = 55


def _reflow_hardwrapped(text: str) -> str:
    """
    NOT (Ağustos 2026): Bazı epub'larda (özellikle eski/otomatik
    üretilmiş Gutenberg dönüştürmelerinde) bir alıntı/blok paragraf,
    kaynak düz metnin 70-75 karakterlik sert satır kaydırmasını AYNEN
    koruyan <br/> etiketleriyle işaretleniyor. extract_epub()'daki
    soup.get_text(separator="\\n") bunları TEK satır içi "\\n" olarak
    metne döküyor — ki bu, gerçek bir şiir/dize için doğru davranış
    (convert.py bunları <br/>'a geri çevirip dizeleri korur), ama
    düzyazı için YANLIŞ: model çeviri sırasında bu anlamsız satır
    sonlarını olduğu gibi yansıtabiliyor, convert.py da her birini
    <br/>'a çevirince okuyucuda tek bir cümle sanki birden fazla
    paragrafmış gibi (büyük dikey boşluklarla) görünüyor (gerçek örnek:
    pg2147/003, "Perhaps there is no task more difficult..." paragrafı).

    Burada, çeviriye gitmeden ÖNCE, kaynaktaki her paragrafın satır
    ortalama uzunluğuna bakıp düzyazı-gibi olanları (uzun ortalama) tek
    akan satıra katlıyoruz; şiir-gibi olanları (kısa ortalama) olduğu
    gibi bırakıyoruz. Kusursuz bir sınıflandırıcı değil ama gerçek
    üretim verisiyle doğrulanmış net bir eşiğe dayanıyor.
    """
    paragraphs = text.split("\n\n")
    out = []
    for para in paragraphs:
        lines = [l for l in para.split("\n")]
        non_empty = [l.strip() for l in lines if l.strip()]
        if len(non_empty) >= 2:
            avg_len = sum(len(l) for l in non_empty) / len(non_empty)
            if avg_len > _HARDWRAP_AVG_LEN_THRESHOLD:
                para = " ".join(non_empty)
        out.append(para)
    return "\n\n".join(out)

# Satır içi biçim etiketleri: paragrafı bölmemeleri gerekir.
# ruby/rt/rp bilerek yok (okunuş ayrı satırda kalsın).
_INLINE_TAGS = (
    "em", "i", "b", "strong", "span", "a", "small", "big", "u", "sup",
    "sub", "font", "cite", "q", "abbr", "mark", "s", "strike", "tt",
    "code", "var", "dfn", "kbd", "samp", "bdi", "bdo", "time", "del", "ins",
)


def _merge_inline_text(soup) -> None:
    """
    NOT (Aralık 2026, knh-7/knh-8): get_text(separator="\\n") her metin
    düğümünün arasına "\\n" koyuyor. <p>Önce <i>italik</i> sonra.</p>
    bu yüzden "Önce \\nitalik\\n sonra." diye üç satıra bölünüyordu.
    Kısa satırlar _reflow_hardwrapped eşiğinin (55) altında kalınca şiir
    sanılıp birleştirilmiyor, model bölünmeyi aynen çeviriyor, convert
    de her birini <br/>'a çeviriyordu: kitapta cümle ortasında satır
    kırılıyordu (knh-8'de 254, knh-7'de 205 kırık). Satır içi etiketleri
    açıp (unwrap) yan yana kalan metin düğümlerini birleştiriyoruz
    (smooth); <br/> ve blok etiketler yerinde kaldığı için gerçek dize
    ve paragraf sonları korunuyor.
    """
    for tag in soup.find_all(_INLINE_TAGS):
        tag.unwrap()
    soup.smooth()


def extract_epub(epub_path: str) -> tuple:
    """
    NOT (Temmuz 2026): Eskiden bu fonksiyon SADECE metni çıkarıyordu
    (soup.get_text()) — epub içindeki <img> etiketleri sessizce
    kayboluyordu, çünkü [EPUB_IMAGE:...] yer tutucu mekanizması sadece
    extract_pdf()'te vardı. Epub kaynaklı kitaplarda (çoğu light novel
    gibi) illüstrasyonlar bu yüzden hiç çıkarılmıyordu. Artık <img>
    etiketleri metne dönüştürülmeden ÖNCE bulunup BELLEKTE tutuluyor
    (diske YAZILMIYOR — bu fonksiyon main dalındayken, kitap dalı henüz
    oluşturulmadan önce çağrılıyor; diske yazsaydık bir sonraki
    git_push()'un 'git add -A'sı bu resimleri main'e commit'leyebilirdi).
    Görüntüler, main() içinde kitap dalına geçildikten SONRA diske
    yazılıyor. Yerlerine aynı [EPUB_IMAGE:...] yer tutucusu konuyor —
    chunking ve çeviri bunu olduğu gibi bırakıyor, convert.py da geri
    <img>'e çeviriyor (zaten vardı).

    Döner: (chapters, images) — images = {dosya_adı: bytes}
    """
    book = epub_read.read_epub(epub_path)

    # Kitabın başlık/yazar metadata'sı — seri otomatik tanıma için
    # (bkz. lib/series.py: detect_from_metadata). DC metadata yoksa
    # (bazı ham/eksik epub'larda olabilir) sessizce boş kalır.
    def _dc(name):
        vals = book.get_metadata("DC", name)
        return vals[0][0] if vals else ""
    book_meta = {"title": _dc("title"), "author": _dc("creator")}
    images = {}
    saved_names = {}  # epub-içi href -> atanan dosya adı
    img_counter = [0]

    def _capture_image(href: str):
        if href in saved_names:
            return saved_names[href]
        item = book.get_item_with_href(href)
        if item is None:
            return None
        ext = os.path.splitext(href)[1] or ".jpg"
        img_counter[0] += 1
        name = f"img_{img_counter[0]:03d}{ext}"
        images[name] = item.get_content()
        saved_names[href] = name
        return name

    # NOT (Ağustos 2026): Eskiden burada book.get_items() ile TÜM
    # ITEM_DOCUMENT'lar dolaşılıyordu — ama bu, epub'ın gerçek okuma
    # sırasını (<spine>) DEĞİL, ebooklib'in dahili/manifest sırasını
    # verir; çoğu epub'da bu iki sıra birbirinden tamamen farklıdır
    # (özellikle bölümü ikiye bölen resim ekleri olan kitaplarda, örn.
    # "chapterN.xhtml" + "chapterN_1.xhtml"). Gerçek üretimde
    # (knh-10) bu, "Bölüm 20'den sonra Bölüm 1 gelmesi" ve "(2. Bölüm)
    # önce (1. Bölüm) sonra" gibi ciddi bir bölüm karışıklığına yol
    # açtı — kitabın TAMAMI çevrildi ama İçindekiler'de doğru sırada
    # değildi. Artık book.spine'ı (idref, linear) kullanıp gerçek
    # okuma sırasını izliyoruz; spine'da olmayan (ör. bozuk/eksik
    # referanslı) itemlar için eskisi gibi get_items() sırasına
    # (spine'dan SONRA) düşüyoruz, hiçbir içerik kaybolmasın diye.
    spine_ids = [idref for idref, _ in book.spine]
    ordered_items = []
    seen_ids = set()
    for idref in spine_ids:
        item = book.get_item_with_id(idref)
        if item is not None and item.get_type() == ebooklib.ITEM_DOCUMENT:
            ordered_items.append(item)
            seen_ids.add(id(item))
    for item in book.get_items():
        if item.get_type() == ebooklib.ITEM_DOCUMENT and id(item) not in seen_ids:
            ordered_items.append(item)

    chapters = []
    last_chapter_base = None  # örn. 'chapter2' — son EKLENEN gerçek bölümün taban adı
    for item in ordered_items:
        if item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue

        # Bazı epub'larda gerçek (ebooklib'in ürettiği) nav.xhtml'e ek
        # olarak, düz metin bir "İçindekiler" kopyası da AYRI bir sayfa
        # olarak bulunuyor (örn. "toc.xhtml") — sadece bölüm başlıklarının
        # alt alta dizildiği, 300+ karaktere kolayca ulaşan ama gerçek
        # anlatı içermeyen bir liste. Bu yüzden hem eski hem yeni mantıkta
        # "gerçek bölüm" sanılıp gereksiz yere çevriliyordu (knh-10'da bu
        # yüzden TÜM bölüm numaraları bir kayıyordu — gerçek kaynak: bu
        # sayfa chapters[] listesinin başında fazladan bir slot açıyordu).
        # Dosya adı "toc"/"contents" içeriyorsa atla.
        base_lower = os.path.basename(item.get_name()).lower()
        if re.search(r"\btoc\b|contents", base_lower):
            continue

        # NOT (Ağustos 2026, İKİNCİ bir gerçek üretim hatası — knh-11):
        # Bazı bölümler ortadaki bir resim eki yüzünden epub'da İKİ ayrı
        # dosyaya bölünüyor (örn. "chapter2.xhtml" + [resim] +
        # "chapter2_1.xhtml" — ikisi de AYNI hikâye bölümünün parçası).
        # convert.py bunu render sırasında zaten fark edip tek sayfa
        # olarak birleştiriyordu, AMA extract_epub() burada hâlâ bunları
        # İKİ AYRI "bölüm" olarak çeviriyordu — 35 bölümlük knh-11'de bu
        # yüzden 8 çift oluştu, çeviri BİTTİ ama convert.py bu 8 "fazladan"
        # çeviriyi hiçbir spine slotuna eşleştiremedi ve epub'a hiç
        # koyamadı ("Uyarı: 8 bölüm eşleştirilemedi" — aslında 8 bölümün
        # TAMAMI sessizce kitaptan düşmüştü). Kökten çözüm: birleştirmeyi
        # convert.py'de değil, BURADA (çeviriye gitmeden önce) yapmak —
        # böylece hem tek bir çeviri birimi olarak (daha tutarlı) çevrilir
        # hem de convert.py'nin zaten bildiği mantıkla birebir örtüşür.
        base_noext = os.path.splitext(os.path.basename(item.get_name()))[0]
        is_continuation = bool(
            last_chapter_base
            and re.match(rf'^{re.escape(last_chapter_base)}_\d+$', base_noext)
        )

        soup = BeautifulSoup(item.get_content(), "html.parser")
        for tag in soup(["script", "style", "nav"]):
            tag.decompose()
        # Görseller yer tutucuya çevrilmeden ÖNCE: yer tutucu kendi
        # paragrafında kalsın, birleşen metne karışmasın.
        _merge_inline_text(soup)

        # <img> etiketlerini metin-içi yer tutucuyla değiştir — get_text()
        # çağrılmadan ÖNCE yapılmalı ki placeholder doğru paragraf
        # konumunda kalsın (chunking paragraf sınırlarını koruyor, bu
        # yüzden resim, metinde neredeyse olduğu yerde kalır).
        for img in soup.find_all("img"):
            src = img.get("src") or img.get("xlink:href") or ""
            if not src:
                img.decompose()
                continue
            href = os.path.normpath(
                os.path.join(os.path.dirname(item.get_name()), src)
            ).replace("\\", "/")
            saved_name = _capture_image(href)
            if saved_name:
                img.replace_with(f"\n[EPUB_IMAGE:{saved_name}]\n")
            else:
                img.decompose()

        heading = soup.find(["h1", "h2", "h3"])

        text = soup.get_text(separator="\n").strip()
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = _reflow_hardwrapped(text)
        text = boilerplate.clean(text)
        if len(text) < 300:
            continue

        if is_continuation:
            # Yeni bir chapters[] girdisi AÇMIYORUZ — bir öncekinin
            # gövdesine ekliyoruz. Başlık zaten önceki girdiden geliyor,
            # burada başlık belirleme mantığına hiç girmiyoruz.
            chapters[-1]["text"] = chapters[-1]["text"].rstrip() + "\n\n" + text
            continue

        if heading:
            raw_title = heading.get_text().strip()
        else:
            # Bazı epub'larda bölüm başlıkları <h1-h3> değil, düz bir
            # paragraf olarak biçimlendiriliyor. Eskiden bu durumda
            # item.get_name() (ham epub iç dosya yolu, örn.
            # "Text/chapter1_1.xhtml") kullanılıyordu — bu, kullanıcıya
            # başlık olarak AYNEN böyle çirkin bir haliyle görünüyordu.
            # Onun yerine: metnin ilk satırı "Chapter N" gibi tanıdık bir
            # kalıba uyuyorsa ya da kısa/başlık-gibi görünüyorsa onu
            # başlık olarak kullan (ve gövdeden çıkar, tekrar etmesin);
            # hiçbiri uymuyorsa ham dosya adı yerine nötr, sıralı bir
            # "Bölüm N" kullan.
            first_line = text.split("\n", 1)[0].strip()
            chapter_pattern = re.compile(
                r'^(chapter\s+\w+|prologue|epilogue|interlude|afterword|'
                r'foreword|preface)\b', re.IGNORECASE
            )
            looks_like_title = len(first_line) < 100 and not first_line.endswith(
                (".", "!", "?", "…", ":", ",")
            )
            if chapter_pattern.match(first_line) or looks_like_title:
                raw_title = first_line
                text = text.split("\n", 1)[1].strip() if "\n" in text else text
            else:
                # NOT (Ağustos 2026): Eskiden burada f"Bölüm {len(chapters)+1}"
                # kullanılıyordu — yani listedeki HAM SIRA numarası. Bu,
                # kaynakta gerçek başlığı olmayan (numarasız kısa ara
                # sahne/interlude) bölümler için YANILTICI: hikâyenin
                # kendi numaralandırmasıyla hiç alakası yok. Gerçek
                # üretimde (knh-11) "Bölüm 15: Şiddet" hemen ardından
                # "Bölüm 23" geliyordu, sonra "Bölüm 16" ile devam
                # ediyordu — okuyucuya sanki 16-22 arası bölümler
                # silinmiş/kayıp gibi görünüyordu, oysa hiçbir şey eksik
                # değildi, sadece bu ara sahnenin numarası anlamsızdı.
                # Artık numaralı bir bölümmüş GİBİ görünen hiçbir şey
                # üretmiyoruz — nötr bir sahne-arası işareti kullanıyoruz.
                raw_title = "* * *"

        # Başlığı ayıkla — "The Project Gutenberg eBook of X" → "X"
        title = re.sub(
            r'^the\s+project\s+gutenberg\s+e[\-\s]?book\s+of\s+',
            '', raw_title, flags=re.IGNORECASE
        ).strip() or raw_title
        chapters.append({"name": item.get_name(), "title": title, "text": text})
        last_chapter_base = base_noext
    return chapters, images, book_meta


def extract_pdf(pdf_path: str, book_slug: str) -> tuple:
    """
    Döner: (chapters, images) — images = {dosya_adı: bytes}. Aynı
    extract_epub() gibi, main dalındayken diske YAZMIYORUZ (bkz. o
    fonksiyonun docstring'i) — main() kitap dalına geçtikten sonra yazar.
    """
    import pdfplumber, fitz

    patterns = [
        re.compile(r'^(chapter\s+\w+[\s:\-–—]?.*)$', re.IGNORECASE),
        re.compile(r'^(prologue|epilogue|interlude|afterword|foreword|preface)$', re.IGNORECASE),
        re.compile(r'^(\d+\.\s+.{3,60})$'),
        re.compile(r'^([IVX]+\.\s+.{3,60})$'),
    ]
    images = {}
    all_lines, doc = [], fitz.open(pdf_path)

    with pdfplumber.open(pdf_path) as pdf:
        for pi, page in enumerate(pdf.pages):
            if page.extract_text():
                all_lines.extend(page.extract_text().split("\n"))
            for ii, img in enumerate(doc[pi].get_images(full=True)):
                base = doc.extract_image(img[0])
                name = f"page_{pi+1}_img_{ii+1}.{base['ext']}"
                images[name] = base["image"]
                all_lines.append(f"[EPUB_IMAGE:{name}]")
            all_lines.append("")

    starts = []
    for i, line in enumerate(all_lines):
        s = line.strip()
        if s and any(p.match(s) for p in patterns):
            starts.append((i, s))

    if not starts:
        text = boilerplate.clean(_reflow_hardwrapped(
            re.sub(r"\n{3,}", "\n\n", "\n".join(all_lines).strip())))
        chapters = [{"name": "chapter_001",
                 "title": os.path.splitext(os.path.basename(pdf_path))[0],
                 "text": text}] if len(text) >= 300 else []
        return chapters, images, {}

    starts.append((len(all_lines), None))
    chapters = []
    for idx in range(len(starts) - 1):
        sl, title = starts[idx]
        body = boilerplate.clean(_reflow_hardwrapped(re.sub(r"\n{3,}", "\n\n",
                                        "\n".join(all_lines[sl+1:starts[idx+1][0]]).strip())))
        if len(body) >= 300:
            chapters.append({"name": f"chapter_{idx+1:03d}", "title": title, "text": body})
    # PDF'lerde güvenilir DC metadata genelde yok — seri otomatik
    # tanıma için boş dönüyoruz, dosya adı üzerinden .series eşlik
    # dosyası ya da elle status.json düzenlemesi hâlâ çalışır.
    return chapters, images, {}


# ── Çeviri ─────────────────────────────────────────────────────────────────────

# Parça hedefi (Aralık 2026). Eskiden 4.500'dü; Groq bu modelde istemi ITPM 7.000 token ile sınırlıyor.
# 4.500 kelimelik parçalar hiç sığmıyor, çalışırken 2-3 kez yarılanıp her yarılamada boşa istek
# harcıyordu. knh-3'ün kalan 9 bölümünde (32 parça, Qwen tokenizer) 1.000 kelimede çeviri istemi en
# çok ~5,5 bin, gözden geçirme ~5,0 bin token; 1.200'de en büyük parçalar (~1.500 kelime) sınıra
# dayanıyor. Daha küçük parça, her istekte tekrar giden sabit bağlam yüzünden kelime başına pahalı.
CHUNK_TARGET_WORDS = 1000


def _chunk(text: str, target_words: int = CHUNK_TARGET_WORDS) -> list:
    """
    Metni paragraf sınırlarını koruyarak parçalara böler.

    Sabit bir parça SAYISI değil, parça başına HEDEF KELİME SAYISI
    (CHUNK_TARGET_WORDS; neden bu değer: tanımının üstündeki not) kullanılıyor. Bu sayede kısa
    bölümler tek parça kalırken, çok uzun bölümler gerektiği kadar parçaya bölünüyor — sabit bir
    üst sınır yok.
    NER taraması zaten bölümün TAMAMI üzerinde (parçalardan önce, ayrıca)
    çalıştığı için isim/terim tutarlılığı parça sayısından bağımsız olarak
    korunuyor.
    """
    total_words = len(text.split())
    # %15 tolerans: hedefi az aşan bölümler için anlamsızca küçük bir
    # son parça oluşturmaktansa tek parça bırakmak daha iyi.
    if total_words <= target_words * 1.15:
        return [text]

    paragraphs = [p for p in text.split("\n\n") if p.strip()]
    num_parts = max(2, round(total_words / target_words))
    target_words_per_part = total_words / num_parts

    chunks, current, current_words = [], "", 0
    for para in paragraphs:
        para_words = len(para.split())
        if (current and len(chunks) < num_parts - 1
                and current_words + para_words > target_words_per_part):
            chunks.append(current.strip())
            current, current_words = para, para_words
        else:
            current = f"{current}\n\n{para}" if current else para
            current_words += para_words
    if current.strip():
        chunks.append(current.strip())
    return chunks


def _expected_output_tokens(source_text: str) -> int:
    """Çevirinin yanıt payı: İngilizce kaynağın ~2 katı token (Türkçe karşılığı ~1,45 katı; knh-3'te
    1.122 → 1.601). Model takılıp boşa token ürettiğinde (Aralık'ta parçalar 3.500 token görünmez
    akıl yürütmeyle boş döndü) kayıp sabit 3.500 yerine bu kadar olur; tahmin tutmazsa gc.call tam
    payla bir kez daha dener."""
    approx_source_tokens = len(source_text or "") / 4.2
    return int(min(3500, approx_source_tokens * 2.0 + 300))


def translate_chapter(chapter: dict, clients: list, key_index: list,
                       memory_ctx: str, protected_str: str,
                       chunk_idx: int, total_chunks: int,
                       prev_tail: str = "") -> str:
    """
    prev_tail: bu bölümün BİR ÖNCEKİ parçasının çevrilmiş (Türkçe) son
    birkaç cümlesi. Chunk'lar birbirinden bağımsız çevrildiği için
    (her API çağrısı sadece kendi chunk'ını görür), parça sınırlarında
    üslup/terim dikişi atlayabiliyordu — review'daki sliding_window
    "köprü" adımı bunu SONRADAN yamıyordu. Bunun yerine artık dikişi
    KAYNAĞINDA önlüyoruz: modele "buradan devam et" diye önceki parçanın
    nasıl bittiğini gösteriyoruz. Bu, review'ı hafifletmeyi güvenli hale
    getiren asıl değişiklik.
    """
    part_info = f", Parça {chunk_idx + 1}/{total_chunks}" if total_chunks > 1 else ""
    system_msg = (
        f"Sen profesyonel bir çevirmensin. "
        f"Şu an \"{chapter['title']}\"{part_info} başlıklı bölümü çeviriyorsun.\n"
        f"Görevin yalnızca verilen İngilizce metni Türkçeye çevirmek. "
        f"Çeviriyi doğal, akıcı ve edebi tut; karakterlerin sesini ve tonunu koru. "
        f"Çıktının TAMAMI sadece Türkçe olmalı — başka hiçbir dilden "
        f"(Arapça, Fransızca, İngilizce vb.) tek bir kelime bile karışmamalı. "
        f"'[EPUB_IMAGE:...]' etiketlerini olduğu gibi bırak.\n"
        f"\n"
        # NOT (Ağustos 2026, gerçek üretim geri bildirimi — knh-11, iki
        # ayrı bulgu turu): Model dilbilgisi olarak doğru ama üslup
        # olarak "İngilizce'yi birebir Türkçe kelimelerle yazmış" gibi
        # duran çeviriler üretiyordu (1. tur — kullanıcının elle bulduğu
        # örnekler: "var" tekrarı, "kıyafet"/"kostüm" tutarsızlığı, "bu
        # tarla yasak" gibi eksiltili çeviri). Gemini'nin bağımsız
        # denetimi (2. tur — bkz. qa_audit.py) AYNI kök sorunun çok daha
        # geniş ve TEHLİKELİ bir versiyonunu ortaya çıkardı: 84 anlam
        # kayması arasında EN ciddi alt küme, İngilizce'deki OLUMSUZLAMA
        # kalıplarının (çift olumsuzlama, "never averse to" gibi zıt-
        # anlamlı ifadeler) çeviride YANLIŞLIKLA TERS ANLAMA dönüşmesiydi
        # — örn. "willing" (istekli) → "istemeden de olsa"; "a young man"
        # → "yaşlı bir adam"; "no one would have dared" → olumsuzlama
        # düşürülüp "kimse ... ederdi". Bunlar YÜZEYDE gayet akıcı/doğru
        # görünen Türkçe cümleler — review.py'nin İngilizce-kalıntı
        # denetimi bunları HİÇ YAKALAYAMAZ. Aşağıdaki kurallar hem 1.
        # hem 2. tur bulgularını kapsayacak şekilde genişletildi.
        f"ÇEVİRİ TARZI — aşağıdakilere özellikle dikkat et:\n"
        f"1. Kelime kelime çevirme; ANLAMI al, Türkçenin kendi doğal cümle "
        f"kalıbıyla yeniden kur. İngilizce cümle yapısını (kelime sırasını, "
        f"kısalığını/eksiltili yapısını) birebir taşımaya çalışma. Örnek: "
        f"\"this field is forbidden\" → kelime kelime \"bu tarla yasak\" DEĞİL, "
        f"\"bu tarlaya ekim yapmak yasak\" gibi anlamı tamamlayan doğal bir "
        f"Türkçe ifade kullan.\n"
        f"2. Yan yana ya da yakın cümlelerde AYNI kelimeyi (özellikle \"var\", "
        f"\"oldu\", \"gibi\" gibi sık kullanılan kelimeleri) tekrar etmekten "
        f"kaçın — cümle yapısını çeşitlendirerek aynı anlamı ver, okurken "
        f"tekrar yüzünden anlam bulanıklaşmasın.\n"
        f"3. Aynı bölüm/sahne içinde aynı nesne/kavramı HER ZAMAN aynı "
        f"kelimeyle adlandır. Örnek: bir karakterin üzerindeki aynı giysiyi "
        f"bir cümlede \"kıyafet\" diğerinde \"kostüm\" diye farklı "
        f"kelimelerle çevirme — hangisini seçersen o bölüm boyunca ona sadık "
        f"kal.\n"
        f"4. OLUMSUZLAMA/ZIT-ANLAM ÇOK TEHLİKELİ: İngilizce'de çift "
        f"olumsuzlama ya da \"never averse to\", \"willing\", \"no one would "
        f"have dared\" gibi olumsuzlama/zıt-anlam içeren kalıpları çevirirken, "
        f"ANLAMIN YANLIŞLIKLA TERSİNE dönmesi çok kolay ve fark edilmesi çok "
        f"zor bir hata (çünkü ortaya çıkan Türkçe cümle gayet akıcı görünür). "
        f"Her böyle bir cümlede, çevirmeden ÖNCE kaynağın GERÇEKTE olumlu mu "
        f"olumsuz mu dediğini kendine sor, sonra o anlamı Türkçeye AÇIK ve "
        f"NET şekilde aktar.\n"
        f"5. Kaynakta bir karakterin adı AÇIKÇA belirtilmişse, bu adı "
        f"çeviride düşürüp belirsiz bir zamire (\"o\", \"onu\") çevirme — "
        f"hangi karaktere atıf yapıldığı belirsizleşebilir ya da yanlış "
        f"karaktere atfedilebilir.\n"
        f"6. Bir İngilizce kelime, Türkçede FARKLI bir anlama gelen "
        f"benzer-görünümlü bir kelimeye (\"yanlış dost\") benziyorsa, bu "
        f"benzerliğe kanıp yanlış çevirme — emin olmadığın bir kelimenin "
        f"GERÇEK anlamını düşün.\n"
        f"7. Diyalog sırasını ve içeriğini kaynağa sadık tut — kaynakta "
        f"olmayan hiçbir cümle/diyalog ekleme, kaynaktaki sırayı değiştirme.\n"
        f"8. Dilbilgisi doğru olması yetmez: bir cümle \"çevrilmiş gibi\" "
        f"okunuyorsa, onu bir Türk yazarın nasıl kuracağını düşünüp yeniden yaz.\n"
    )
    pitfalls_ctx = pitfalls.build_context(source_text=chapter["text"], examples=True)
    if pitfalls_ctx:
        system_msg += f"\n{pitfalls_ctx}\n"
    if protected_str:
        system_msg += f"{protected_str}\n"
    if prev_tail:
        system_msg += (
            f"\nBu bölümün bir önceki parçası şöyle bitmişti (SADECE bağlam "
            f"için veriliyor — bunu TEKRAR ÇEVİRME, üslup ve terimleri "
            f"koruyarak doğal bir şekilde devam et):\n"
            f"\"...{prev_tail}\"\n"
        )
    system_msg += "Yanıt olarak SADECE çeviriyi yaz, hiçbir açıklama ekleme."
    if memory_ctx:
        system_msg += f"\n\n{memory_ctx}"

    result = gc.call(clients, key_index, system_msg, chapter["text"], temperature=0.3,
                     max_out=_expected_output_tokens(chapter["text"]))
    if result is None:
        # gc.call zaten MAX_EMPTY_RETRIES kez denedi, hâlâ boş — burada
        # zorlamıyoruz, çağıran (main) bu bölümü bu çalıştırmada
        # tamamlanmış saymayıp bir sonraki run'da yeniden deneyecek.
        return None

    # Çıktıda Arapça/Kiril/Yunan gibi beklenmeyen script varsa bir kez retry et. Kaynakta zaten geçen
    # karakterler (kitap kodu, isim) yabancı sayılmaz: knh-9'da "一-2" yüzünden retry'a girilmiş ve model
    # kaynaktaki kodları da Türkçe sözcüklere çevirmişti.
    source_letters = unicode_cleaner.non_latin_letters(chapter["text"])
    foreign = unicode_cleaner.find_foreign_words(result, allowed=source_letters)
    if foreign:
        print(f"  Uyarı: çıktıda yabancı script tespit edildi {foreign[:5]} — yeniden deneniyor.")
        retry_msg = system_msg + (
            "\n\nÖNEMLİ: Önceki yanıtında Türkçe olmayan kelimeler vardı. "
            "Bu sefer çıktının HER kelimesi Türkçe olmalı."
        )
        retry_result = gc.call(clients, key_index, retry_msg, chapter["text"], temperature=0.2)
        if retry_result is None:
            # Retry boş döndüyse ilk (yabancı kelimeli) sonucu koru — en
            # azından içerik var, hiç içerik olmamasından daha iyidir.
            print("  Uyarı: yabancı-kelime retry'ı boş yanıt döndürdü, ilk sonuç korunuyor.")
        else:
            result = retry_result
            still_foreign = unicode_cleaner.find_foreign_words(result, allowed=source_letters)
            if still_foreign:
                print(f"  Uyarı: retry sonrası hâlâ yabancı kelime var {still_foreign[:5]} — "
                      f"elle kontrol gerekebilir.")

    result, fixed = auto_fixes.apply(chapter["text"], result)
    if fixed:
        print(f"  Kodla düzeltildi: {auto_fixes.describe(fixed)}.")
    return result


def review_messages(source_text: str, translation: str, chapter_title: str,
                    memory_ctx: str = "", protected_str: str = "") -> tuple:
    """Gözden geçirme isteminin (system, user) mesajları. refine_translation ve ölçüm aracı
    (eval/review_bench.py) aynı istemi kullansın diye ayrı."""
    system_msg = (
        f"Sen titiz bir çeviri editörüsün. \"{chapter_title}\" bölümünün "
        f"İngilizce kaynağı ile ilk Türkçe çevirisi verilecek. Görevin "
        f"ÜRETMEK değil, KARŞILAŞTIRIP yalnızca SOMUT hataları bildirmek.\n\n"
        f"Özellikle şunları dikkatlice kontrol et:\n"
        f"1. OLUMSUZLAMA/TERS ANLAM: İngilizce'de çift olumsuzlama ya da "
        f"\"never averse to\", \"willing\", \"no one would have dared\" gibi "
        f"olumsuzlama/zıt-anlam içeren kalıplar, çeviride YANLIŞLIKLA "
        f"TERSİNE dönmüş olabilir (örn. \"istekli\" iken \"istemeden\" "
        f"çıkmış olabilir) — bu tip bir ters anlam var mı dikkatlice "
        f"karşılaştır.\n"
        f"2. ATLANMIŞ/DEĞİŞTİRİLMİŞ İÇERİK: kaynaktaki bir cümle "
        f"çeviride hiç yok mu, ya da anlamı tamamen değişmiş mi?\n"
        f"3. KARAKTER/ZAMİR KARIŞIKLIĞI: kaynakta açıkça adı geçen bir "
        f"karakter, çeviride belirsiz bir zamire dönüşüp yanlış kişiye "
        f"atıf yapar hale gelmiş mi?\n"
        f"4. UYDURMA/SIRASI KARIŞMIŞ DİYALOG: çeviride kaynakta olmayan "
        f"bir cümle eklenmiş mi, diyalog sırası kaynakla uyuşmuyor mu?\n\n"
        f"Küçük üslup tercihlerine DOKUNMA; yalnızca yukarıdaki türden somut hataları düzelt. "
        f"Düzelttiğin cümlede adları ve terimleri sözlüğe ve ilk çevirideki kullanıma göre yaz.\n\n"
        f"YANIT BİÇİMİ (başka hiçbir şey yazma, açıklama ekleme):\n"
        f"- Gerçek bir sorun yoksa yalnızca: TAMAM\n"
        f"- Her düzeltme için iki satır:\n"
        f"ESKİ: <ilk çeviriden BİREBİR kopyalanmış, düzeltilecek tam cümle>\n"
        f"YENİ: <o cümlenin düzeltilmiş hali>\n"
        f"- Atlanmış bir kaynak cümlesini eklemek için ESKİ'ye atlanan yerden hemen önceki cümleyi, "
        f"YENİ'ye o cümleyle birlikte eklenen cümleyi yaz.\n"
        f"- Kaynakta olmayan uydurma bir cümleyi silmek için YENİ'yi boş bırak."
    )
    pitfalls_ctx = pitfalls.build_context(source_text=source_text)
    if pitfalls_ctx:
        system_msg += f"\n\n{pitfalls_ctx}"
    if protected_str:
        system_msg += f"\n{protected_str}"
    if memory_ctx:
        system_msg += f"\n\n{memory_ctx}"

    user_msg = f"KAYNAK:\n{source_text}\n\nİLK ÇEVİRİ:\n{translation}"
    return system_msg, user_msg


def refine_translation(source_text: str, translation: str, clients: list,
                       key_index: list, chapter_title: str,
                       memory_ctx: str = "", protected_str: str = "",
                       model: str | None = None, dry_run: bool = False,
                       reasoning_effort: str | None = None, defer_on_lock: bool = False) -> str:
    """
    İlk çeviriyi kaynakla KARŞILAŞTIRIP gözden geçiren, AYRI ve ODAKLI
    bir ikinci geçiş. translate_chapter()'ın hemen ardından çağrılır.

    NEDEN AYRI BİR GEÇİŞ (tek seferde değil): Bir model aynı anda hem
    akıcı/yaratıcı metin ÜRETMEK hem de o metni SIKI şekilde DENETLEMEK
    arasında geçiş yapmakta zorlanır — bunlar farklı bilişsel modlar.
    Gerçek üretim kanıtı (knh-11'in Gemini denetimi, bkz. qa_audit.py)
    bunu doğruluyor: review.py'nin İngilizce-kalıntı denetimi hiçbirini
    YAKALAYAMADIĞI 84 anlam kayması bulundu — çünkü hepsi YÜZEYDE akıcı,
    "doğru görünen" Türkçe cümlelerdi (olumsuzlamanın tersine dönmesi,
    atlanmış cümleler, karakter adının belirsiz zamire dönüşmesi, hatta
    bazı yerlerde kaynakta OLMAYAN uydurma diyalog satırları). Bunların
    HİÇBİRİ kelime bazlı bir kontrolle yakalanamaz — sadece kaynakla
    KARŞILAŞTIRMALI bir okuma yakalayabilir. Bu fonksiyon tam olarak
    bunu yapıyor: modele üretmek değil, SADECE karşılaştırıp gerekirse
    düzeltmek görevi veriyor.

    AKIL YÜRÜTME: repo değişkeni REVIEW_REASONING (none/low/medium/high; bkz. review_reasoning).
    Varsayılan Qwen'de "none": 24 Aralık 2026'da (knh-3) "low" 2048 ve 3500 token'lık payı görünmez
    düşünmeye harcayıp yanıt yazamamıştı. Düşünme açıkken pay düşünme + yanıt kadar olmalı
    (review_max_out); ölçüm aracı eval/review_bench.py. reasoning_effort verilirse değişkeni ezer.

    GÜVENLİK (bu geçiş ASLA çeviriyi kötüleştirmemeli):
    - API başarısız olursa (None, ya da tüm key'ler kilitliyse) ORİJİNAL
      çeviri hiç dokunulmadan döner — bu adım tamamen OPSİYONEL bir
      iyileştirme, ana çeviriyi ASLA riske atmaz.
    - Model metni yeniden yazmaz, yalnızca düzeltme çiftleri (ESKİ/YENİ) bildirir; kod her birini
      çeviride TEK bir yerde bulursa uygular, bulamazsa atlar (bkz. apply_review). Yanıt biçim
      dışıysa, çok fazla düzeltme varsa ya da metnin çoğu silinecekse ORİJİNAL çeviri korunur.
    """
    system_msg, user_msg = review_messages(source_text, translation, chapter_title,
                                           memory_ctx=memory_ctx, protected_str=protected_str)

    model = model or gc.MODEL
    # Qwen'de varsayılan reasoning_effort="none": "low" ile model ilk canlı denemede (knh-3, 24 Aralık 10:17)
    # 2048 ve 3500 token'ı görünmez akıl yürütmeye harcayıp tek satır yanıt yazamadı (~14 bin token boşa).
    # gpt-oss ailesi akıl yürütmeyi kapatamıyor: en düşük ayar ve ona yer bırakan pay.
    # Verilen düzey de aynı denetimden geçer (gpt-oss'ta "none" yok, tanınmayan değer "none" olur).
    effort = review_reasoning(model, {"REVIEW_REASONING": reasoning_effort} if reasoning_effort else None)
    try:
        # retries=0: opsiyonel adım; bir kez daha da olmazsa vazgeçilir, çeviri zaten hazır.
        reply = gc.call(clients, key_index, system_msg, user_msg, temperature=0.1,
                        reasoning_effort=effort, max_out=review_max_out(effort, model),
                        retries=0, model=model)
    except gc.AllKeysLockedError:
        # defer_on_lock: çağıran (queue_worker) çeviriyi taslak olarak saklayıp gözden geçirmeyi kilit
        # açılınca yapar; düşünme açık gözden geçirme OTPM'e sık çarptığı için atlamak kaliteyi
        # sessizce düşürüyordu (eval/README.md, Ocak 2027).
        if defer_on_lock:
            raise
        # Bu adım opsiyonel bir İYİLEŞTİRME — ana çeviri zaten başarıyla
        # tamamlanmıştı, keyler kilitliyse burada run'ı durdurmuyoruz,
        # sadece gözden geçirmeden vazgeçip orijinali koruyoruz.
        print("    Gözden geçirme atlandı (tüm keyler kilitli), orijinal çeviri korunuyor.")
        return translation

    if not reply:
        print("    Gözden geçirmeden yanıt alınamadı, orijinal çeviri korunuyor.")
        return translation

    refined, applied, missed, problem = apply_review(translation, reply)
    if problem:
        print(f"    Uyarı: gözden geçirme yanıtı kullanılamadı ({problem}), orijinal çeviri korunuyor.")
        return translation
    if dry_run:
        _log_dry_run(translation, reply, applied, missed, model)
        return translation
    if applied or missed:
        print(f"    Gözden geçirme {applied} düzeltme uyguladı"
              + (f", {missed} düzeltme çeviride bulunamadı (atlandı)." if missed else "."))
    return refined


def _log_dry_run(translation: str, reply: str, applied: int, missed: int, model: str) -> None:
    """Kuru mod (REFINE=dry): önerilen düzeltmeler uygulanmaz, değerlendirilebilsin diye loga yazılır.
    Loga yalnızca Türkçe çeviri cümleleri girer (İngilizce kaynak değil)."""
    print(f"    [kuru] {model}: {applied} düzeltme önerdi"
          + (f", {missed} tanesi çeviride bulunamadı" if missed else "") + " — UYGULANMADI.")
    for old, new in _FIX_RE.findall((reply or "").strip())[:MAX_DRY_RUN_LOG]:
        print(f"      ESKİ: {old.strip()[:160]}")
        print(f"      YENİ: {new.strip()[:160]}")


def refine_mode(env=None) -> str:
    """Parça başına gözden geçirme: "apply" (varsayılan), "off" (REFINE=0) ya da "dry" (REFINE=dry:
    önerileri yalnızca loga yazar, uygulamaz; başka bir gözden geçirme modelini denemek için).
    Gözden geçirme kaynağı ve çeviriyi yeniden okuduğu için kelime başına ~5 token ekler (knh-3
    ölçümü: çeviri ~6,7, gözden geçirme ~4,9); çeviriyle aynı modeldeyse aynı günlük paydan yer."""
    env = os.environ if env is None else env
    value = str(env.get("REFINE", "")).strip().lower()
    if value in ("0", "false", "no", "off", "kapali", "kapalı"):
        return "off"
    if value in ("dry", "kuru", "log"):
        return "dry"
    return "apply"


def refine_enabled(env=None) -> bool:
    return refine_mode(env) != "off"


def review_reasoning(model: str | None = None, env=None) -> str:
    """Gözden geçirmenin akıl yürütme düzeyi: repo değişkeni REVIEW_REASONING (none/low/medium/high).
    Boş ya da tanınmayan değerde Qwen'de "none"; akıl yürütmeyi kapatamayan modellerde (gpt-oss) "low"
    (onlarda "none" yok)."""
    env = os.environ if env is None else env
    qwen = (model or gc.MODEL).startswith("qwen/")
    value = str(env.get("REVIEW_REASONING", "")).strip().lower()
    if value not in REVIEW_EFFORTS:
        value = "none"
    if value == "none" and not qwen:
        value = "low"
    return value


def review_max_out(effort: str, model: str | None = None, env=None) -> int:
    """Gözden geçirme çağrısının yanıt payı. Düşünme açıkken düşünme de bu paydan yer. Repo değişkeni
    REVIEW_MAX_OUT (en az 256) düşünme açık çağrılarda ezer; "none"da pay hep REVIEW_MAX_OUT sabitidir."""
    env = os.environ if env is None else env
    if effort == "none":
        return REVIEW_MAX_OUT
    raw = str(env.get("REVIEW_MAX_OUT", "")).strip()
    if raw.isdigit() and int(raw) >= 256:
        return min(int(raw), gc.REASONING_MAX_COMPLETION_TOKENS)
    if not (model or gc.MODEL).startswith("qwen/") and effort == "low":
        return REVIEW_MAX_OUT_REASONING
    return REVIEW_MAX_OUT_BY_EFFORT.get(effort, REVIEW_MAX_OUT_REASONING)


def review_model(env=None) -> str:
    """Gözden geçirme modeli: repo değişkeni REVIEW_MODEL (örn. openai/gpt-oss-120b), yoksa çeviri
    modeli. Groq'ta paylar model başına olduğu için başka bir model çevirinin günlük payından yemez;
    o zaman çağıran ayrı bir istemci listesi kullanmalı (gc.get_clients, kilitler listeye bağlı)."""
    env = os.environ if env is None else env
    return str(env.get("REVIEW_MODEL", "")).strip() or gc.MODEL


# Gözden geçirme yanıtı (Aralık 2026). Eskiden model çevirinin TAMAMINI yeniden yazıyordu: sorun
# olmasa bile ~1,6 bin token yanıt, istek de bağlam + kaynak + çeviri ile girdi sınırını (ITPM 7.000)
# aşıp adım çoğu parçada sessizce atlanıyordu. Artık yalnızca düzeltmeler gelir ve kodla uygulanır:
# hiçbir cümle kazara değişmez, bulunamayan düzeltme atlanır, çeviri hiçbir koşulda kaybolmaz.
REVIEW_MAX_OUT = 2048  # "TAMAM" ya da birkaç düzeltme çifti; model takılırsa kayıp bununla sınırlı
REVIEW_MAX_OUT_REASONING = 3072  # akıl yürütmesi kapatılamayan modeller (gpt-oss) için
# Qwen'de düşünme açıkken pay = düşünme + yanıt. Ölçüm (eval/review/fenerci, Ocak 2027; 730-850 kelimelik
# bölümler): "low" 6144'lük payı 8 çağrının 2'sinde tamamen düşünmeye harcadı, "medium" 8192'nin en çok
# 7127'sini kullandı. Hattın parçaları 1000 kelimeye kadar çıktığı için pay ona göre; REVIEW_MAX_OUT ezer.
REVIEW_MAX_OUT_BY_EFFORT = {"low": 8192, "medium": 10240, "high": 10240}
REVIEW_EFFORTS = ("none", "low", "medium", "high")
MAX_DRY_RUN_LOG = 5
MAX_REVIEW_FIXES = 25
# Satır başında "1." / "-" ya da **kalın** yazılmış etiketler de kabul edilir (model bazen öyle yazıyor).
_LABEL = r"[ \t]*(?:[-*>]+|\d+[.)])?[ \t]*[*_]*(?:{})[*_]*[ \t]*:[*_]*[ \t]*"
_FIX_RE = re.compile("^" + _LABEL.format("ESK[İI]|Eski") + r"(.*?)[ \t]*\n\s*"
                     + _LABEL.format("YEN[İI]|Yeni") + r"(.*?)[ \t]*$", re.MULTILINE)
_WRAP_QUOTES = {'"': '"', "“": "”", "«": "»", "'": "'"}


def _unquote(sentence: str) -> str:
    """Model cümleyi tırnağa alıp kopyaladıysa ("…") tırnakları atar; değilse olduğu gibi döner."""
    if len(sentence) > 2 and _WRAP_QUOTES.get(sentence[0]) == sentence[-1]:
        return sentence[1:-1].strip()
    return sentence


def _locate_once(text: str, needle: str):
    """needle metinde TEK bir yerde geçiyorsa (başlangıç, bitiş); önce birebir, olmazsa tipografi ve
    boşluk toleranslı (düz/kıvrık tırnak, ... / …). Yoksa ya da birden fazlaysa None."""
    occ = [(m.start(), m.end()) for m in re.finditer(re.escape(needle), text)]
    if not occ:
        occ = [(m.start(), m.end()) for m in re.finditer(typography.tolerant_pattern(needle), text)]
    return occ[0] if len(occ) == 1 else None


def apply_review(translation: str, reply: str):
    """Gözden geçirme yanıtını çeviriye uygular. Döner: (metin, uygulanan, bulunamayan, sorun).
    sorun doluysa yanıt kullanılmamalı (metin = orijinal)."""
    reply = (reply or "").strip()
    pairs = _FIX_RE.findall(reply)
    if not pairs:
        if re.match(r"^\W*TAMAM\b", reply, re.IGNORECASE):
            return translation, 0, 0, None
        return translation, 0, 0, "beklenen biçimde değil"
    if len(pairs) > MAX_REVIEW_FIXES:
        return translation, 0, 0, f"{len(pairs)} düzeltme (en fazla {MAX_REVIEW_FIXES})"
    text, applied, missed = translation, 0, 0
    for old, new in pairs:
        old, new = old.strip(), new.strip()
        if not old or old == new:
            continue
        if len(new) > 3 * len(old) + 300:  # düzeltme değil, yeniden yazım
            missed += 1
            continue
        loc = _locate_once(text, old)
        if not loc and _unquote(old) != old:
            old, new = _unquote(old), _unquote(new)
            loc = _locate_once(text, old)
        if not loc:
            missed += 1
            continue
        start, end = loc
        if not new:  # uydurma cümleyi sil, arkasındaki boşlukla birlikte
            if text[end:end + 1] == " ":
                end += 1
            elif start and text[start - 1:start] == " ":
                start -= 1
        text = text[:start] + new + text[end:]
        applied += 1
    if len(text) < 0.7 * len(translation):
        return translation, 0, 0, "metnin çoğu silinecekti"
    return text, applied, missed, None


# ── Ana akış ───────────────────────────────────────────────────────────────────
# NOT: Bu script artık ÇEVİRİ YAPMIYOR — sadece kitabı bölüp
# output/<slug>/.originals/ altına parça parça yazıyor ("ön-bölme"), sonra
# gerçek çeviriyi parça parça yapan queue_worker.py'yi tetikliyor. Bu,
# Hydra'daki build kuyruğuna benzer bir tasarım: her worker run'ı kısa
# ömürlü (tek parça), zincirleme kendini tetikliyor. Eskiden tek bir dev
# run 360 dakikaya kadar sürebiliyor, timeout'a uğradığında o ana kadarki
# ilerleme (chunk checkpoint'i olsa bile) riske giriyordu; artık her run
# birkaç dakika sürüyor, kaybedilecek en fazla şey TEK bir parça.

def _scan_and_nudge_active_books() -> None:
    """
    main'de dururken tüm 'book/*' dallarını (checkout ETMEDEN) tarar,
    her birinin status.json'una bakar ve hangi aşamada bekliyorsa o
    workflow'u ilgili dal adıyla tetikler. Kuyruk/review/convert
    zincirinin bir yerde kopması (rate limit, geçici hata) durumunda
    devreye giren TEK merkezi güvenlik ağı — translate.yml zaten
    periyodik (cron) çalıştığı için bu taramayı her tetiklenişinde yapar.
    """
    try:
        branches = list_active_book_branches()
    except subprocess.CalledProcessError:
        return

    for branch in branches:
        raw = peek_remote_file(branch, STATUS_FILE)
        if raw is None:
            continue
        try:
            status = json.loads(raw)
        except json.JSONDecodeError:
            continue

        if status.get("status") == "running" and status.get("queue_mode"):
            if queue_state.halted(status):
                # Aynı parça art arda düştü, işçi kuyruğu durdurup haber verdi (lib/queue_state.py).
                print(f"[{branch}] çeviri kuyruğu takılan parça yüzünden durduruldu — dürtülmüyor.")
                continue
            print(f"[{branch}] çeviri kuyruğu sürüyor — queue-worker dürtülüyor.")
            trigger_workflow("queue-worker.yml", branch=branch)
            continue

        review_status = status.get("review_status")
        if status.get("status") == "completed" and review_status != "completed":
            if review_status == "running" and not is_stale_running(status):
                continue  # aktif çalışıyor, dokunma
            print(f"[{branch}] review bekliyor/durmuş — review dürtülüyor.")
            trigger_workflow("review.yml", branch=branch)
            continue

        # NOT (Eylül 2026): qa.yml artık review bitince kendiliğinden
        # tetikleniyor (bkz. review.py) — ama Gemini'nin günlük kotası
        # dolarsa iş "partial" durumda kalıp burada takılabilir. Bu tarama
        # periyodik çalıştığı için (translate.yml'in cron'u), qa_status
        # "completed" olana kadar düzenli aralıklarla tekrar dürtüyor —
        # kota ertesi gün sıfırlanınca qa_audit.py checkpoint'ten
        # (.qa_progress.json) devam eder, elle müdahale gerekmez.
        qa_status = status.get("qa_status")
        qa_auto = qa_mode.qa_auto_enabled()
        if not qa_auto:
            # QA otomatik değil (QA_AUTO=1 değil): review bitince ciltleme doğrudan başlar.
            # Bu tarama, tetiklemenin kaçırıldığı durumlarda güvenlik ağıdır.
            if qa_mode.convert_due(status):
                print(f"[{branch}] ciltleme (epub) bekliyor (QA kapalı) — convert dürtülüyor.")
                trigger_workflow("convert.yml", branch=branch)
            continue
        if review_status == "completed" and qa_status != "completed":
            if qa_status == "running" and not is_stale_running(status):
                continue  # aktif çalışıyor, dokunma
            book_slug = status.get("book")
            if not book_slug:
                continue
            # NOT (Ekim 2026): QA "partial" kalınca eskiden HER taramada
            # Gemini denetimi BAŞTAN çalışıyordu (checkpoint denetim bitince
            # siliniyor) ve çözülemeyen bir bulgu varsa bu sonsuza dek sürüyordu.
            # Artık: (1) elle ciltlenmiş kitaba dokunulmaz, (2) denetim bitmiş ama
            # bulgu kalmışsa Gemini yeniden çalıştırılmaz, sadece düzeltmeler
            # tekrar denenir, (3) MAX_QA_ATTEMPTS denemeden sonra kitap
            # çözülmemiş bulgularla ciltlenir (PR kontrolü kırmızı gösterir).
            if status.get("convert_status") == "completed":
                continue
            attempts = int(status.get("qa_attempts") or 0)
            if qa_status == "partial" and attempts >= MAX_QA_ATTEMPTS:
                if not qa_mode.convert_active(status):
                    print(f"[{branch}] QA {attempts} denemede çözülemedi — "
                          "çözülmemiş bulgularla ciltleme başlatılıyor.")
                    trigger_workflow("convert.yml", branch=branch)
                continue
            # NOT: denetim YARIM kalinca da (kota vb.) kismi bir qa_report.md yazilir;
            # "rapor var" tek basina "denetim bitti" demek DEGIL. Bitmis denetimde
            # checkpoint (.qa_progress.json) silinir, yani bitti = rapor var VE
            # checkpoint yok. Aksi halde yarim denetim sonsuza dek atlanirdi (knh-1).
            audit_done = (
                qa_status == "partial"
                and peek_remote_file(branch, f"output/{book_slug}/qa_report.md") is not None
                and peek_remote_file(branch, f"output/{book_slug}/.qa_progress.json") is None)
            print(f"[{branch}] QA denetimi bekliyor/durmuş — qa.yml dürtülüyor"
                  + (" (sadece düzeltme denemesi)." if audit_done else "."))
            trigger_workflow(
                "qa.yml", branch=branch, slug=book_slug,
                apply_fixes="true",
                run_series_suggest="false" if audit_done else "true",
                skip_audit="true" if audit_done else "false",
            )
            continue

        if (qa_status == "completed" and status.get("convert_status") != "completed"
                and not qa_mode.convert_active(status)):
            print(f"[{branch}] ciltleme (epub) bekliyor — convert dürtülüyor.")
            trigger_workflow("convert.yml", branch=branch)


def _pick_input(input_dir: str = "input"):
    """Kuyruk dalındaki kitap. İki biçim:
      - gerçek dosya: input/<ad>.epub|.pdf (eski yükleme yolu, GitHub web'den elle bırakılan dosya);
      - işaret dosyası: input/<ad>.epub.kaynak.json (Ocak 2027'den beri, api/upload.js). Epub private
        eptran-source'ta durur, public repoya hiç girmez; işaret onun yolunu ve sha'sını taşır.
    Döner: {"name": yüklenen dosya adı, "path": okunacak yerel yol, "queue_path": kuyruk dalından silinecek
    dosya, "pointer": işaret içeriği ya da None, "sha": indirilen dosyanın blob sha'sı}; kitap yoksa None.
    İşaretin gösterdiği dosya indirilemezse SystemExit: dala dokunulmaz, sonraki deneme aynı yerden başlar."""
    names = sorted(os.listdir(input_dir))
    files = [f for f in names if f.endswith(".epub") or f.endswith(".pdf")]
    if files:
        path = f"{input_dir}/{files[0]}"
        return {"name": files[0], "path": path, "queue_path": path, "pointer": None, "sha": None}
    suffix = source_store.POINTER_SUFFIX
    pointers = [f for f in names if f.endswith(suffix) and f[:-len(suffix)].endswith((".epub", ".pdf"))]
    if not pointers:
        return None
    pointer_path = f"{input_dir}/{pointers[0]}"
    with open(pointer_path, encoding="utf-8") as f:
        pointer = json.load(f)
    src = str(pointer.get("path") or "")
    if (not src or src.startswith("/") or ".." in src.split("/")
            or (pointer.get("repo") and pointer["repo"] != source_store.repo())):
        raise SystemExit(f"HATA: {pointer_path} geçersiz (repo={pointer.get('repo')!r}, path={src!r}).")
    local = source_store.locate(src)
    if not local:
        raise SystemExit(f"HATA: {pointer_path} kaynağı {source_store.repo()}:{src} indirilemedi "
                         "(uygulamanın oraya erişimi var mı?). Kuyruk dalına dokunulmadı.")
    with open(local, "rb") as f:
        sha = source_store.blob_sha(f.read())
    if pointer.get("sha") and pointer["sha"] != sha:
        print(f"Uyarı: {src} işaret dosyasındaki sürüm değil (yükleme sonrası değişmiş); indirilen kullanılıyor.")
    return {"name": pointers[0][:-len(suffix)], "path": local, "queue_path": pointer_path,
            "pointer": pointer, "sha": sha}


def _store_original(book_slug: str, file_ext: str, data: bytes, required: bool) -> bool:
    """Orijinali private eptran-source'a input/.originals/<slug><uzantı> olarak yedekler. Kitap dalındaki ve
    sonraki her iş (ciltleme, PR kontrolü, review, yeniden çeviri...) onu oradan okur (lib/source_store.find).
    True: yazıldı. Yazılamazsa: required (işaretli yükleme, dosya hiç public olmadı) ise SystemExit, kuyruk
    dalına henüz dokunulmadığı için sonraki deneme aynı yerden başlar; değilse False ve eski yol: yedek kitap
    dalına yazılır (gerçek dosya zaten public repoya yüklenmişti)."""
    if not required and not source_store.available():
        return False
    path = f"{source_store.ORIGINALS_DIR}/{book_slug}{file_ext}"
    try:
        source_store.put(path, data, f"yedek: {book_slug}{file_ext}")
    except Exception as e:
        if required:
            raise SystemExit(f"HATA: orijinal eptran-source'a yedeklenemedi ({type(e).__name__}: {e}). "
                             "Kuyruk dalına dokunulmadı.")
        print(f"Uyarı: orijinal eptran-source'a yedeklenemedi ({type(e).__name__}: {e}); yedek kitap dalına yazılıyor.")
        return False
    print(f"Orijinal eptran-source'a yedeklendi: {path}")
    return True


def _drop_queue_source(picked: dict) -> None:
    """İşaretli yüklemede eptran-source'taki kuyruk dosyasını (queue/<ad>) siler; yedek artık
    input/.originals/ altında. Yalnızca işlenen sürüm silinir (sha): bu arada aynı adla yeniden yüklenen dosya
    kalır. Silinemezse yalnızca uyarı: aynı adla sonraki yükleme üstüne yazar (api/upload.js sha'sını verir)."""
    src = picked["pointer"]["path"]
    try:
        if source_store.delete(src, f"kuyruktan alındı: {picked['name']}", sha=picked["sha"]):
            print(f"Kuyruk dosyası eptran-source'tan silindi: {src}")
    except Exception as e:
        print(f"Uyarı: {src} eptran-source'tan silinemedi ({type(e).__name__}: {e}).")


def main():
    _scan_and_nudge_active_books()

    picked = _pick_input()
    if not picked:
        print("input/ klasöründe yeni epub/pdf yok.")
        return

    input_file = picked["name"]
    file_path = picked["path"]
    pointer = picked["pointer"]
    book_slug = re.sub(r"[^\w\-]", "_",
                       re.sub(r'\.(epub|pdf)$', '', input_file, flags=re.IGNORECASE))
    file_ext = os.path.splitext(input_file)[1].lower()
    branch = f"book/{book_slug}"

    # Seri geneli hafıza (bkz. lib/series.py): admin, epub ile AYNI
    # isimde bir .series dosyası bırakırsa (örn. input/knh-11.epub +
    # input/knh-11.series, içinde tek satır "kusuriya" yazan), bu kitap
    # o seriye bağlanır — queue_worker.py, çeviriye başlamadan önce
    # series/kusuriya.json'daki karakter/terim/notları hafızaya
    # otomatik işler. Dosya yoksa hiçbir şey değişmez (eski davranış).
    series_slug = None
    series_companion = f"input/{os.path.splitext(input_file)[0]}.series"
    if os.path.exists(series_companion):
        with open(series_companion, encoding="utf-8") as f:
            series_slug = f.read().strip()
        os.remove(series_companion)
        subprocess.run(["git", "rm", "-f", series_companion], check=False)
        print(f"Seri tespit edildi: {series_slug}")

    print(f"Dosya: {input_file}")
    if file_ext == ".epub":
        chapters, images, book_meta = extract_epub(file_path)
    else:
        chapters, images = extract_pdf(file_path, book_slug)
        book_meta = {}

    # Eşlik dosyası verilmediyse, epub'ın kendi başlık/yazar
    # metadata'sından (+ dosya adından) otomatik seri tanımayı dene.
    # Tek ve NET bir eşleşme yoksa dokunmuyoruz (bkz. detect_from_metadata
    # docstring'i) — knh-11'de series/kusuriya.json'ın hiç uygulanmamış
    # olması, admin'in .series eşlik dosyası oluşturmayı unutmasından
    # kaynaklanmıştı (GitHub web'den tek dosya sürüklerken bu pratik
    # değil); bu otomatik tanıma ile normal şartlarda hiç gerekmiyor.
    if not series_slug:
        guess = series_lib.detect_from_metadata(
            book_meta.get("title", ""), book_meta.get("author", ""), input_file
        )
        if guess:
            series_slug = guess
            print(f"Seri otomatik tespit edildi (epub metadata): {series_slug}")

    total = len(chapters)
    print(f"Toplam bölüm: {total}, {len(images)} görsel bulundu.")
    if total == 0:
        print("Hiç bölüm çıkarılamadı.")
        return

    # Gemini ön tanıma (lib/intake.py): seri + cilt + library uyumlu kısa ad + hafıza
    # tohumu. Tek istek; FAIL-SOFT — anahtar yok/kota bitti/güven düşükse None döner ve
    # her şey eskisi gibi (dosya adından türetilmiş slug, Groq ile hafıza) devam eder.
    # Dal açılmadan ÖNCE çalışmalı: kısa ad dal adını (book/<slug>) belirler.
    intake_info = None
    try:
        from lib import intake
        taken = [b.removeprefix("book/") for b in list_active_book_branches()]
        # Aynı cilt daha önce çevrilip yayımlanmışsa Gemini'nin seçtiği kısa ad onun üstüne
        # yazmasın (eptran main output/ ve library main).
        taken += sorted(existing_books.existing_slugs())
        intake_info = intake.run(chapters, book_meta, input_file, series_slug, taken)
    except Exception as e:  # ön tanıma asla çeviriyi başlatmayı engellememeli
        print(f"Uyarı: Gemini ön tanıma atlandı ({type(e).__name__}: {e}).")
    source_name = book_slug
    if intake_info:
        if intake_info.get("series") and not series_slug:
            series_slug = intake_info["series"]
        new_slug = intake_info.get("book_slug")
        if new_slug and new_slug != book_slug:
            print(f"Kitap kısa adı: {book_slug} -> {new_slug}")
            book_slug = new_slug
            branch = f"book/{book_slug}"

    # Orijinal dosyanın baytlarını sil MEDEN önce belleğe al — az sonra
    # yedeklenecek.
    with open(file_path, "rb") as f:
        original_bytes = f.read()

    # Yedek private eptran-source'a (kısa ad artık kesin). Kuyruk dalına dokunmadan ÖNCE: işaretli yüklemede
    # yazılamazsa burada durulur, dosya hiçbir yerde kaybolmaz.
    stored_remote = _store_original(book_slug, file_ext, original_bytes, required=pointer is not None)

    # input/, henüz işlenmemiş kitapların kuyruğu (queue/<slug> dalında).
    # Bir kitap işlenmeye alınır alınmaz kuyruktan hemen
    # ÇIKARILIP push'lanmalı; yoksa bir sonraki cron tetiklemesi aynı
    # dosyayı TEKRAR bulur ve book/<slug> dalı zaten var olduğu için
    # `git checkout -b` çakışmasına yol açar. İşaretli yüklemede silinen işaret dosyasıdır.
    queue_path = picked["queue_path"]
    os.remove(queue_path)
    subprocess.run(["git", "rm", queue_path], check=True)
    git_push(f"input'tan alındı: {input_file}")

    # Bu kitap için main'den ayrı, kendine ait bir dal oluştur. Tüm ara
    # ilerleme (çeviri, review, ciltleme) bundan sonra SADECE bu dala
    # yazılır — main hiç etkilenmez. Kitap tamamen bitince tek bir PR
    # açılır (bkz. convert.py), sen onaylayıp merge edene kadar main'e
    # hiçbir şey yansımaz.
    create_book_branch(branch)

    # Kısa ad değişmiş olabilir; translate.yml'deki "Remove spent queue branch" adımı
    # eski queue/<slug> dalını silebilmek için gerçek kitap slug'ına ihtiyaç duyar.
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"book_slug={book_slug}\n")

    output_dir = f"output/{book_slug}"
    originals_dir = f"{output_dir}/.originals"
    os.makedirs(originals_dir, exist_ok=True)

    # Gemini'nin çıkardığı hafıza tohumu: karakter/terim doluysa queue_worker.py Groq ile
    # yeniden çıkarmaz (hafıza zaten dolu sayılır). Seri glossary'si her çalıştırmada
    # üstüne bindirilir ve kazanır (bkz. lib/series.py). Boşsa eski yol (Groq) çalışır.
    if intake_info and intake_info.get("memory"):
        from lib import memory as mem
        mem.save(output_dir, intake_info["memory"])
        subprocess.run(["git", "add", os.path.join(output_dir, mem.MEMORY_FILE)])

    # Görselleri ANCAK ŞİMDİ (kitap dalındayken) diske yaz — extract_epub/
    # extract_pdf bunları bilerek diske yazmadı (bkz. o fonksiyonların
    # docstring'i): main dalındayken yazılsaydı, az önceki git_push()'un
    # 'git add -A'sı bunları main'e commit'leyebilirdi.
    # YALNIZCA PDF'te: epub kitaplarda ciltleme görselleri orijinal epub'tan alır (yer
    # tutucular dahil, bkz. convert._placeholder_images); images/'ı dala yazmak her merge'de
    # main'e onlarca MB taşıyordu ve hiçbir yerde okunmuyordu.
    if images and file_ext == ".pdf":
        images_dir = f"{output_dir}/images"
        os.makedirs(images_dir, exist_ok=True)
        for name, data in images.items():
            with open(os.path.join(images_dir, name), "wb") as f:
                f.write(data)

    # Yedek eptran-source'a yazılamadıysa (uygulama orada kurulu değil, eski yükleme yolu) eskisi gibi bu dala:
    # convert.py ve diğerleri find_original_epub() / source_store.find() ile önce burada arar.
    if not stored_remote:
        backup_dir = "input/.originals"
        os.makedirs(backup_dir, exist_ok=True)
        with open(f"{backup_dir}/{book_slug}{file_ext}", "wb") as f:
            f.write(original_bytes)

    # Ön-bölme: her bölümü kelime-hedefli parçalara ayır, .originals/'a yaz.
    # NER/hafıza context'i BURADA hesaplanmıyor — queue_worker.py, her
    # bölümün ilk parçasını işlerken (o anki güncel hafıza durumuyla)
    # hesaplayıp bölümün meta dosyasına önbelleğe alacak. Böylece hafıza,
    # önceki bölümler işlendikçe birikmeye devam ediyor (tek seferde tüm
    # kitabı önceden bölmek bunu bozmaz, çünkü context hesaplama işlemi
    # zaman içinde, sırayla, worker tarafından yapılıyor).
    total_parts_all = 0
    for i, chapter in enumerate(chapters):
        chunks = _chunk(chapter["text"])
        total_parts_all += len(chunks)
        for j, chunk_text in enumerate(chunks):
            part_path = f"{originals_dir}/{i:03d}_{j:02d}.txt"
            with open(part_path, "w", encoding="utf-8") as f:
                f.write(chunk_text)
        meta_path = f"{originals_dir}/{i:03d}_meta.json"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump({
                "title": chapter["title"],
                "total_parts": len(chunks),
                "protected_str": None,
                "memory_ctx": None,
            }, f, ensure_ascii=False)
    print(f"Ön-bölme tamamlandı: {total} bölüm, {total_parts_all} parça.")

    status = {
        "status": "running", "book": book_slug, "epub_file": input_file,
        "branch": branch, "source_type": file_ext.lstrip("."), "total": total,
        "completed": 0, "current_chapter": "",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "queue_mode": True,
    }
    if series_slug:
        status["series"] = series_slug
    if intake_info and intake_info.get("volume"):
        status["volume"] = intake_info["volume"]  # epub seri numarası, önceki cilt bağlamı
    # Ciltler arası bağlam (lib/previous_volume.py): aynı serinin yayımlı önceki cildinin özeti ve
    # çeviri hafızası. FAIL-SOFT; bulunamazsa çeviri eskisi gibi başlar.
    try:
        from lib import previous_volume
        from lib.library_publish import _slug as _lib_slug
        prev = previous_volume.load(_lib_slug(series_slug) if series_slug else None,
                                    book_slug, status.get("volume"))
        if prev:
            status["onceki_cilt"] = prev
            print(f"Önceki cilt bağlamı: {prev['slug']} ({len(prev['characters'])} karakter, "
                  f"{len(prev['terms'])} terim, özet {'var' if prev['ozet'] else 'yok'})")
    except Exception as e:
        print(f"Uyarı: önceki cilt bağlamı alınamadı ({e}).")
    if intake_info:
        # Yüklenen dosya adı ile kısa ad farklıysa izlenebilsin diye.
        status["source_name"] = source_name
        status["intake"] = "gemini"
    subprocess.run(["git", "add", originals_dir])

    # Bu dalın ilk push'u — git_utils.git_push() remote'ta bu dal henüz
    # yokken otomatik '-u origin <branch>' ile push eder.
    write_status(status, f"kuyruğa alındı: {total} bölüm, {total_parts_all} parça")
    # Kitap dalı push'landı, yedek input/.originals/ altında: eptran-source'taki kuyruk kopyası artık gereksiz.
    if pointer is not None:
        _drop_queue_source(picked)
    print(f"Queue-worker tetikleniyor (dal: {branch})...")
    trigger_workflow("queue-worker.yml", branch=branch)
    # Bekleyenler listesi (library `bekleyenler` dalı): kitap "sırada"dan "çevriliyor"a geçti, sıradakilerin
    # numarası kaydı. Kısa adı değiştiyse kapağı yeni adla da hazırlanır (bkz. scripts/pending_books.py).
    trigger_workflow("pending-books.yml")


if __name__ == "__main__":
    main()
