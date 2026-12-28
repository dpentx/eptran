"""
Sağlayıcı, telif ve lisans metinlerini tespit edip temizler.
translate.py ve review.py tarafından ortak kullanılır.
"""
import re

_PATTERNS = [
    re.compile(r'©|copyright|\ball rights reserved\b|isbn[\s:]\d', re.IGNORECASE),
    # "Project Gutenberg" tek başına bir paragrafta veya URL olarak
    re.compile(r'^\s*project gutenberg\b|gutenberg\.org|www\.gutenberg', re.IGNORECASE),
    re.compile(r'epubbooks?\.com|www\.[a-z0-9\-]+\.[a-z]{2,}', re.IGNORECASE),
    re.compile(r'\bebook\s*#?\d+\b', re.IGNORECASE),
    # "Bonus Translator’s Notes" / "Ek Çevirmen Notları" da (knh-02): önek yüzünden eşleşmiyordu;
    # knh-1'deki "Bonus: Translator’s Notes" gibi iki noktalı önek de sayılır.
    re.compile(r"^((?:bonus[\s:–—-]+)?translator['’]?s?\s*notes?|note from the translator|(?:bonus[\s:]+|ek\s+)?çevirmen\s*not(u|lar[ıi]?))\b", re.IGNORECASE),
    re.compile(r'bu (yayın|e[\-\s]?kitap).{0,60}(telif|lisans|hak)', re.IGNORECASE),
    # "This eBook is for the use of" — sadece paragrafın başında
    re.compile(r'^this e[\-\s]?book is for the use of', re.IGNORECASE),
    re.compile(r'(ilk olarak|first published|originally published).{0,60}\d{4}', re.IGNORECASE),
    re.compile(r'^\s*(the\s+)?full\s+project\s+gutenberg', re.IGNORECASE),
    re.compile(r'(limited warranty|indemnity|disclaimer of damages|distribution of this e[\-\s]?book)', re.IGNORECASE),
    re.compile(r'\b1\.e\.\d\b|\b1\.f\.\d\b|^\s*section \d+\. general', re.IGNORECASE),
    re.compile(r'(tam lisans|lisans koşulları|garanti reddi|sorumluluk reddi)', re.IGNORECASE),
    re.compile(r'(bağış|vakf[ıa]|elektronik çalışma).{0,60}(hak|lisans|koşul)', re.IGNORECASE),
]

# Sadece başlık (title) alanları için ek pattern'ler.
# Gövde için anlamlı olabilecek ama başlık olarak göründüğünde
# kesinlikle boilerplate olan ifadeler buraya eklenir.
_TITLE_PATTERNS = [
    re.compile(r'^\s*(the\s+)?full\s+project\s+gutenberg', re.IGNORECASE),
    re.compile(r'project\s+gutenberg.{0,30}licen[sc]e', re.IGNORECASE),
    re.compile(r'^\s*start:?\s+full\s+licen[sc]e', re.IGNORECASE),
    re.compile(r'^\s*section\s+\d+\.\s+general', re.IGNORECASE),
    re.compile(r'^\s*(license|licence|lisans)\s*$', re.IGNORECASE),
]

# Lisans bloğu başlangıcını kesen regex.
# Sadece gerçek lisans bölümlerini keser — "1.E.1", "START: FULL LICENSE" gibi.
# "This eBook is for the use of" tek başına yeterli değil çünkü hikaye
# metninden önce de gelebilir; bunu _PATTERNS'deki paragraph kontrolüne bırakıyoruz.
_LICENSE_BLOCK_RE = re.compile(
    r'\n\n[^\n]*?(tam lisans|full project gutenberg™? licen|start:? full licen|'
    r'please read this before you distribute|'
    r'1\.e\.1[^0-9]|section 1\. general terms|'
    r'\*{3}\s*end of the project gutenberg|'
    r'\*{3}\s*end of this project gutenberg|'
    r'updated editions will replace the previous|'
    r'section \d+\.\s+general information about project)[^\n]*',
    re.IGNORECASE | re.DOTALL
)


def is_boilerplate(text: str) -> bool:
    """Metin tamamen boilerplate/lisans içeriği mi?"""
    t = text.strip()
    if not t:
        return True
    for pat in _PATTERNS:
        if pat.search(t):
            return True
    return False


def is_boilerplate_title(title: str) -> bool:
    """
    Başlık (chapter title / heading) boilerplate mi?
    Örn: "THE FULL PROJECT GUTENBERG™ LICENSE", "Section 1. General Terms" vb.
    Gövde içeriği anlamlı görünse bile başlık bu tür ifadeler taşıyorsa
    o bölüm tamamen atlanmalıdır — çünkü gerçek hikaye bölümü değildir,
    lisans/metadata bloğudur.
    """
    t = title.strip()
    if not t:
        return False
    for pat in _TITLE_PATTERNS:
        if pat.search(t):
            return True
    # Genel boilerplate pattern'leri de başlık için geçerli
    return is_boilerplate(t)


def clean(text: str) -> str:
    """
    Metinden boilerplate paragraflarını ve lisans bloklarını kaldır.
    Gutenberg lisansları genellikle metnin sonunda blok halinde gelir,
    başlangıç noktasından itibaren tamamı kesilir.
    """
    # Lisans bloğunun başlangıç noktasını bul ve oradan kes
    m = _LICENSE_BLOCK_RE.search(text)
    if m:
        text = text[:m.start()]

    paragraphs = text.split("\n\n")
    cleaned = [p for p in paragraphs if not is_boilerplate(p)]
    return "\n\n".join(cleaned).strip()
