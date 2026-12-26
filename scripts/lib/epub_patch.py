"""
eptran — lib/epub_patch.py

Yayımlanmış bir epub'ta SADECE değişen bölümleri yerinde değiştirir (canlı diskte parça
değiştirmek gibi): kapak, görseller, içindekiler, stil ve diğer bölümler aynen kalır.
Orijinal epub'a ihtiyaç yoktur.

Neden mümkün: convert.py her bölümü `Text/chapter_NNN.xhtml` adıyla ve her zaman
`text_to_xhtml(başlık, gövde)` ile üretir; NNN, library'deki NNN.txt ile aynı sıradır.
Burada o dosyanın <body> içeriği aynı kuralla yeniden üretilip yerine konur. <head>'ten
yalnızca <title> değişir (bkz. _HEAD_TITLE_RE); stil bağlantıları ve geri kalan her şey kalır.

Zip yeniden paketlenirken sıra ve sıkıştırma korunur (mimetype ilk dosya ve sıkıştırmasız
kalır; aksi halde bazı okuyucular epub'ı açmaz).

body_to_html gövde HTML'inin TEK kaynağıdır: convert.text_to_xhtml de onu kullanır (bu modül
yalnızca standart kütüphane ister, convert.py ebooklib/bs4 ister; yön bu yüzden convert ->
epub_patch). scripts/tests/test_epub_patch.py ikisinin aynı çıktıyı verdiğini korur.
"""
import re
import zipfile

_CHAPTER_RE = re.compile(r"(?:^|/)Text/chapter_(\d{3})\.xhtml$")
_BODY_RE = re.compile(r"(<body[^>]*>)(.*)(</body>)", re.DOTALL)
# Bölüm başlığı <head><title>'da da durur. Okuyucu önerileri başlığa dokunamaz, ama `yeniden/*`
# (elle düzeltme) PR'ları başlığı değiştirebilir. Gerçek üretim hatası: knh-12'de 13 bölümün
# <h1>'i ve içindekiler yenilendi, <title> eskide kaldı (ör. "Olaylar Nasıl Gelişti" /
# "Olup Bitenler"); <title>'ı gösteren okuyucularda bölüm iki farklı adla görünüyordu.
_HEAD_TITLE_RE = re.compile(r"(<head\b.*?<title>)(.*?)(</title>)", re.DOTALL)
# İçindekiler: bölüm başlığı değişince nav.xhtml ve toc.ncx'teki etiket de değişmeli (yoksa
# okuyucunun içindekiler listesinde eski başlık kalır).
_NAV_LINK_RE = re.compile(r'(<a\b[^>]*\bhref="[^"]*?Text/chapter_(\d{3})\.xhtml(?:#[^"]*)?"[^>]*>)(.*?)(</a>)',
                          re.DOTALL)
_NCX_POINT_RE = re.compile(r"(<navLabel>\s*<text>)(.*?)(</text>\s*</navLabel>\s*<content\s+src=\"[^\"]*?"
                           r"Text/chapter_(\d{3})\.xhtml(?:#[^\"]*)?\"\s*/>)", re.DOTALL)


def _patch_toc(text: str, titles: dict, ncx: bool) -> str:
    """titles: {bölüm_no: yeni başlık}. Yalnızca o bölümlerin etiketleri değişir."""
    if ncx:
        def sub(m):
            n = int(m.group(4))
            return m.group(1) + _esc(titles[n]) + m.group(3) if n in titles else m.group(0)
        return _NCX_POINT_RE.sub(sub, text)

    def sub(m):
        n = int(m.group(2))
        return m.group(1) + _esc(titles[n]) + m.group(4) if n in titles else m.group(0)
    return _NAV_LINK_RE.sub(sub, text)


# Yalnızca süs işaretlerinden oluşan kısa paragraf (ör. "⭘⬤⭘", "* * *") sahne geçişidir:
# ortalanır, girintisiz. Tırnak/nokta içeren kırık paragraflar ("“", "...”") sayılmaz.
_SCENE_BREAK_MAX = 12
_NOT_SCENE = set("“”\"'‘’.…,!?;:()[]")


def is_scene_break(para: str) -> bool:
    p = para.strip()
    return (0 < len(p) <= _SCENE_BREAK_MAX and not any(c.isalnum() for c in p)
            and not any(c in _NOT_SCENE for c in p))


def _esc(s: str) -> str:
    # XHTML: & ve < metinde bulunursa epub geçersiz olur (bazı okuyucular bölümü açmaz).
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def body_to_html(body: str) -> str:
    """Bölüm gövdesini XHTML paragraflarına çevirir. convert.text_to_xhtml de bunu kullanır
    (tek kural: yeniden üretilen epub ile yerinde yamalanan epub aynı HTML'i taşır)."""
    paragraphs = []
    for para in body.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        if para.startswith("## "):
            paragraphs.append(f"<h2>{_esc(para[3:].strip())}</h2>")
        elif para.startswith("# "):
            paragraphs.append(f"<h2>{_esc(para[2:].strip())}</h2>")
        elif is_scene_break(para):
            paragraphs.append(f'<p class="sahne">{_esc(para)}</p>')
        else:
            para = _esc(para)
            if "[EPUB_IMAGE:" in para:
                para = re.sub(r"\[EPUB_IMAGE:(.*?)\]", r'<img src="../Images/\1" alt="" />', para)
            lines = para.split("\n")
            joined = "<br/>".join(line.strip() for line in lines if line.strip())
            paragraphs.append(f"<p>{joined}</p>")
    return "\n".join(paragraphs)


def image_names(body: str) -> list:
    """Gövdedeki [EPUB_IMAGE:ad] yer tutucularının adları (sırayla, tekil)."""
    return list(dict.fromkeys(re.findall(r"\[EPUB_IMAGE:(.*?)\]", body)))


INFO_FILE = "Text/bilgi.xhtml"
SITE_URL = "eptran-web-virid.vercel.app"
_AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül",
          "Ekim", "Kasım", "Aralık"]
_VERSION_RE = re.compile(r'(<p class="surum">)(.*?)(</p>)', re.DOTALL)


def tr_date(d=None) -> str:
    from datetime import date
    d = d or date.today()
    return f"{d.day} {_AYLAR[d.month - 1]} {d.year}"


def info_page_html(version_date: str) -> str:
    """Kitabın başındaki bilgilendirme sayfası. İçindekiler listesine GİRMEZ: KOReader eklentisi
    öneriyi bölüme içindekilerdeki sıradan eşler (1. giriş = 001.txt); liste kaymamalı."""
    return (
        "<h1>Bilgilendirme</h1>\n"
        "<p>eptran açık kaynaklı bir çeviri akışıdır. Çevirisi olmayan kitapları hızlıca "
        "çevirebilmek için AI kullanılsa da, çeviriyi AI görünümünden kurtarmak için okuyucuların "
        "desteğine ihtiyacımız var. Okurken bir hata ya da garip bir cümle görürseniz düzeltme "
        "önerebilirsiniz.</p>\n"
        f"<p>Lütfen bu kitapları sitemizden ({SITE_URL}) ve KOReader eklentimizden edindiğinizden "
        "emin olun. Kitapların ve çevirinin kalitesinin artması için buna ihtiyacımız var.</p>\n"
        f'<p class="surum">Bu sürüm: {_esc(version_date)}</p>\n'
    )


def _new_body_inner(title: str, body: str) -> str:
    # Gerçek epub'larda ebooklib çıktısı: <body><h1>Başlık</h1>\n  <p>..</p>\n<p>..</p>\n</body>
    return f"<h1>{_esc(title)}</h1>\n  {body_to_html(body)}\n"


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
                    if title:
                        html = _HEAD_TITLE_RE.sub(
                            lambda mm: mm.group(1) + _esc(title) + mm.group(3), html, count=1)
                    data = html.encode("utf-8")
                    patched.append(n)
                elif info.filename.endswith(("nav.xhtml", ".ncx")) and chapters:
                    titles = {n: t for n, (t, _) in chapters.items() if t}
                    data = _patch_toc(data.decode("utf-8"), titles,
                                      ncx=info.filename.endswith(".ncx")).encode("utf-8")
                elif info.filename.endswith(INFO_FILE) and chapters:
                    # Bölümler değişti: bilgilendirme sayfasındaki sürüm tarihi de güncellensin.
                    html = _VERSION_RE.sub(lambda mm: mm.group(1) + _esc(tr_date()) + mm.group(3),
                                           data.decode("utf-8"), count=1)
                    data = html.encode("utf-8")
                # ZipInfo'yu aynen taşı: ad, tarih, sıkıştırma (mimetype = STORED) korunur.
                zout.writestr(info, data, compress_type=info.compress_type)
    return sorted(patched)
