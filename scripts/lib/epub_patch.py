"""
eptran — lib/epub_patch.py

Yayımlanmış bir epub'ta SADECE değişen bölümleri yerinde değiştirir (canlı diskte parça
değiştirmek gibi): kapak, görseller, içindekiler, stil ve diğer bölümler aynen kalır.
Orijinal epub'a ihtiyaç yoktur.

Neden mümkün: convert.py her bölümü `Text/chapter_NNN.xhtml` adıyla ve her zaman
`text_to_xhtml(başlık, gövde)` ile üretir; NNN, library'deki NNN.txt ile aynı sıradadır.
Burada o dosyanın <body> içeriği aynı kuralla yeniden üretilip yerine konur. <head> (başlık
dahil) dokunulmaz; öneriler başlık satırını zaten değiştiremez.

Zip yeniden paketlenirken sıra ve sıkıştırma korunur (mimetype ilk dosya ve sıkıştırmasız
kalır; aksi halde bazı okuyucular epub'ı açmaz).

body_to_html, scripts/convert.py'deki text_to_xhtml'in gövde mantığının AYNEN kopyasıdır
(convert.py ebooklib/bs4 ister, bu modül sadece standart kütüphane). İkisi ayrışmasın diye
scripts/tests/test_epub_patch.py ikisini karşılaştırır.
"""
import re
import zipfile

_CHAPTER_RE = re.compile(r"(?:^|/)Text/chapter_(\d{3})\.xhtml$")
_BODY_RE = re.compile(r"(<body[^>]*>)(.*)(</body>)", re.DOTALL)


def body_to_html(body: str) -> str:
    """convert.text_to_xhtml'in paragraf mantığı (aynen)."""
    paragraphs = []
    for para in body.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        if para.startswith("## "):
            paragraphs.append(f"<h2>{para[3:].strip()}</h2>")
        elif para.startswith("# "):
            paragraphs.append(f"<h2>{para[2:].strip()}</h2>")
        else:
            if "[EPUB_IMAGE:" in para:
                para = re.sub(r"\[EPUB_IMAGE:(.*?)\]", r'<img src="../Images/\1" alt="image" />', para)
            lines = para.split("\n")
            joined = "<br/>".join(line.strip() for line in lines if line.strip())
            paragraphs.append(f"<p>{joined}</p>")
    return "\n".join(paragraphs)


def _new_body_inner(title: str, body: str) -> str:
    # Gerçek epub'larda ebooklib çıktısı: <body><h1>Başlık</h1>\n  <p>..</p>\n<p>..</p>\n</body>
    return f"<h1>{title}</h1>\n  {body_to_html(body)}\n"


def patch_epub(src_path: str, dst_path: str, chapters: dict) -> list:
    """chapters: {bölüm_no (1'den): (başlık, gövde)}. Değiştirilen bölüm numaralarını döner.

    Epub'ta olmayan bir bölüm numarası istenirse ValueError (sessizce atlanmaz: yanlış
    kitaba/bölüme yazılmış bir düzeltmeyi fark etmek isteriz). Değişiklik yoksa dst yine de
    yazılır; çağıran karşılaştırıp yüklemeyebilir.
    """
    patched = []
    with zipfile.ZipFile(src_path) as zin:
        present = {}
        for info in zin.infolist():
            m = _CHAPTER_RE.search(info.filename)
            if m:
                present[int(m.group(1))] = info.filename
        missing = sorted(set(chapters) - set(present))
        if missing:
            raise ValueError(f"epub'ta bölüm dosyası yok: {missing}")
        with zipfile.ZipFile(dst_path, "w") as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                m = _CHAPTER_RE.search(info.filename)
                if m and int(m.group(1)) in chapters:
                    n = int(m.group(1))
                    title, body = chapters[n]
                    html = data.decode("utf-8")
                    if not _BODY_RE.search(html):
                        raise ValueError(f"{info.filename}: <body> bulunamadı")
                    html = _BODY_RE.sub(
                        lambda mm: mm.group(1) + _new_body_inner(title, body) + mm.group(3),
                        html, count=1)
                    data = html.encode("utf-8")
                    patched.append(n)
                # ZipInfo'yu aynen taşı: ad, tarih, sıkıştırma (mimetype = STORED) korunur.
                zout.writestr(info, data, compress_type=info.compress_type)
    return sorted(patched)
