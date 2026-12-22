"""
Bir sayfanın yazılarını Türkçeye çevirme (Groq; eptran'ın istemcisi ve seri sözlüğüyle).

Sayfanın bütün blokları tek istekte, numaralı ve okuma sırasıyla gider: balonlar birbirinin
devamı olabilir, tek tek çevrilirse bağlam kopar. Önceki sayfanın son satırları da bağlam olarak
verilir. Sözlük, eptran romanlarındakiyle aynı seri dosyasından gelir (aynı seri manga ve roman
olarak çevrilirse adlar ve unvanlar tutarlı kalsın) ve yalnızca bu sayfada geçenler gönderilir.
"""
import json

from lib import groq_client as gc
from lib import memory as mem
from lib.gemini_client import extract_json
from lib.typography import turkish

SYSTEM = """Sen deneyimli bir manga çevirmenisin. Sana bir manga sayfasındaki yazılar okuma
sırasıyla, numaralı olarak verilecek; her birinin türü köşeli parantez içinde yazıyor.
Hepsini Türkçeye çevir:
- balloon (konuşma): doğal, akıcı konuşma dili; karakterin sesini koru; kısa tut, balona sığsın.
- narration (anlatım kutusu): yazı dili, kısa.
- sfx (ses efekti): Türkçe bir ses yansıması ya da kısa bir karşılık (ör. "BAM", "TIK", "ŞAK");
  anlamsız bir ses ise olduğu gibi bırak.
- sign (tabela, yazı): kısa, tabelada yazar gibi.
Özel adları sözlükteki gibi yaz. Hiçbir öğeyi atlama, birleştirme ya da açıklama ekleme.
SADECE şu biçimde JSON döndür: {"1": "çeviri", "2": "çeviri", ...}"""


def build_user(blocks: list, prev_lines: list | None = None) -> str:
    parts = []
    if prev_lines:
        parts.append("Önceki sayfanın son satırları (yalnızca bağlam, çevirme):")
        parts += [f"  {line}" for line in prev_lines[-4:]]
        parts.append("")
    parts.append("Bu sayfa:")
    parts += [f"{i}. [{b.kind}] {b.source}" for i, b in enumerate(blocks, 1)]
    return "\n".join(parts)


def parse_translations(raw: str | None, count: int) -> list:
    """{"1": "...", ...} -> [str] (eksikler boş)."""
    try:
        data = extract_json(raw or "")
    except (json.JSONDecodeError, IndexError):
        return [""] * count
    if isinstance(data, list):
        data = {str(i): v for i, v in enumerate(data, 1)}
    if not isinstance(data, dict):
        return [""] * count
    out = []
    for i in range(1, count + 1):
        v = data.get(str(i))
        out.append(turkish(" ".join(v.split())) if isinstance(v, str) else "")
    return out


def translate_page(blocks: list, clients: list, key_index: list, memory: dict | None = None,
                   prev_lines: list | None = None) -> list:
    if not blocks:
        return []
    source = "\n".join(b.source for b in blocks)
    ctx = mem.build_context(memory or {}, source_text=source)
    system = SYSTEM + (f"\n\n{ctx}" if ctx else "")
    raw = gc.call(clients, key_index, system, build_user(blocks, prev_lines), temperature=0.3)
    return parse_translations(raw, len(blocks))
