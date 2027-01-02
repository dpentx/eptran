"""
eptran — lib/epub_read.py

Kaynak epub'ları okumanın tek yolu: translate.extract_epub (ve onu kullanan kaynak karşılaştırma, sağlık
denetimi, QA, yeniden çeviri), convert, kapak ve bekleyenler listesi.

ebooklib, içindekiler dosyasının (OPF) manifest'inde adı geçen ama arşivde olmayan TEK bir dosya yüzünden
bütün kitabı okumayı bırakıyor (KeyError: "There is no item named ... in the archive"). Kobo'dan geçmiş
epub'larda sık: manifest `../js/kobo.js` betiğini gösteriyor, dosya yok (Ocak 2027, Nekomonogatari Kara ve
Beyaz; çeviri başlarken düştü). Okuma böyle düşerse eksik girdiler manifest'ten (spine'dan ve toc'tan da)
çıkarılmış geçici bir kopya okunur. Asıl dosyaya dokunulmaz; sağlam epub'da hiçbir şey değişmez (ilk deneme
doğrudan ebooklib).
"""
import os
import posixpath
import tempfile
import zipfile
from urllib.parse import unquote

from ebooklib import epub
from lxml import etree

_MISSING = "There is no item named"


def read_epub(path, options=None):
    """ebooklib.epub.read_epub gibi; manifest'te olup arşivde olmayan dosyalar okumayı durdurmaz."""
    try:
        return epub.read_epub(path, options)
    except KeyError as e:
        if _MISSING not in str(e):
            raise
        first = e
    repaired, dropped = _without_missing_items(path)
    if not repaired:
        raise first
    print(f"  Uyarı: epub'da olmayan {len(dropped)} dosya içindekilerden çıkarılarak okundu: "
          f"{', '.join(dropped[:5])}")
    try:
        return epub.read_epub(repaired, options)
    finally:
        os.remove(repaired)


def _zip_name(opf_dir: str, href: str) -> str:
    # ebooklib'in okuduğu yolla aynı: OPF'nin klasörüne göre, URL kodu çözülmüş, normpath'li.
    return posixpath.normpath(posixpath.join(opf_dir, unquote(href)))


def _without_missing_items(path):
    """Manifest'teki eksik girdileri çıkarılmış geçici kopya: (geçici yol, çıkarılan href'ler).
    Onarılacak bir şey yoksa ya da OPF bulunamazsa (None, [])."""
    with zipfile.ZipFile(path) as zin:
        names = set(zin.namelist())
        try:
            container = etree.fromstring(zin.read("META-INF/container.xml"))
        except (KeyError, etree.XMLSyntaxError):
            return None, []
        rootfile = container.find(".//{*}rootfile")
        opf_name = rootfile.get("full-path") if rootfile is not None else None
        if not opf_name or opf_name not in names:
            return None, []
        opf = etree.fromstring(zin.read(opf_name))
        opf_dir = posixpath.dirname(opf_name)
        manifest = opf.find("{*}manifest")
        dropped_ids, dropped = set(), []
        for item in list(manifest if manifest is not None else []):
            href = item.get("href")
            if href is not None and _zip_name(opf_dir, href) not in names:
                manifest.remove(item)
                dropped_ids.add(item.get("id"))
                dropped.append(href)
        if not dropped:
            return None, []
        spine = opf.find("{*}spine")
        if spine is not None:
            for ref in list(spine):
                if ref.get("idref") in dropped_ids:
                    spine.remove(ref)
            if spine.get("toc") in dropped_ids:
                del spine.attrib["toc"]
        fd, tmp = tempfile.mkstemp(suffix=".epub", prefix="eptran-onarilan-")
        os.close(fd)
        new_opf = etree.tostring(opf, xml_declaration=True, encoding="utf-8")
        # Girdiler aynı sırayla ve aynı sıkıştırmayla yazılır (mimetype başta ve sıkıştırmasız kalır).
        with zipfile.ZipFile(tmp, "w") as zout:
            for info in zin.infolist():
                zout.writestr(info, new_opf if info.filename == opf_name else zin.read(info))
    return tmp, dropped
