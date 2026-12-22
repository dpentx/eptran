"""
Görsel model (Gemini) ile sayfadaki yazıları bulma ve okuma: tek istekte kutu + tür + metin.

Ücretsiz Gemini kotası anahtar başına günde ~20 istek: bir cilt (150-200 sayfa) birkaç güne
yayılır. Bu yüzden hat sayfa sayfa kayıt tutar ve kaldığı yerden devam eder (pipeline.py);
burada kota biterse AllKeysExhausted fırlatılır ki çalıştırma temiz biçimde dursun.
Anahtarlar ve model eptran'daki gibi: GEMINI_API_KEY(_2, _3...), GEMINI_MODEL.
"""
import json
import time

from lib import gemini_client as gem  # eptran/scripts/lib (pipeline.py yolu ekler)

from .blocks import from_model

SYSTEM = """Bir manga sayfasının görselini alacaksın. Sayfadaki BÜTÜN yazıları bul: konuşma
balonları, anlatım kutuları, ses efektleri (SFX), tabelalar, el yazısı notlar, ekran yazıları.
Her yazı için bir öğe döndür:
- "box_2d": [ymin, xmin, ymax, xmax], 0-1000 aralığında normalize, yazının (balonun değil)
  çevresini sıkıca saran kutu
- "kind": "balloon" | "narration" | "sfx" | "sign" | "other"
- "text": yazının kendisi, özgün dilinde; satır sonlarını boşlukla birleştir
Öğeleri okuma sırasıyla ver (manga: sağdan sola, yukarıdan aşağı). Yazı yoksa boş dizi.
SADECE JSON dizi döndür, başka hiçbir şey yazma."""

USER = "Bu sayfadaki yazıları çıkar."


def _call_image(client_info, image_bytes: bytes, mime: str) -> str | None:
    from google.genai import types
    client, model = client_info
    config = types.GenerateContentConfig(temperature=0.1, system_instruction=SYSTEM,
                                         response_mime_type="application/json")
    for attempt in range(1, 4):
        try:
            resp = client.models.generate_content(
                model=model,
                contents=[types.Part.from_bytes(data=image_bytes, mime_type=mime), USER],
                config=config)
            text = (resp.text or "").strip()
            if text:
                return text
            raise ValueError("boş yanıt")
        except Exception as e:  # kota ayrımı gemini_client ile aynı
            msg = str(e)
            if "PerDay" in msg or "RequestsPerDay" in msg:
                raise gem.DailyQuotaExceeded(msg) from e
            wait = (20 if ("429" in msg or "quota" in msg.lower()) else 5) * attempt
            print(f"  Gemini görsel hatası: {e} — {wait}s sonra tekrar ({attempt}/3)")
            time.sleep(wait)
    return None


def detect_blocks(image_bytes: bytes, mime: str, size: tuple, clients: list, key_index: list):
    """[TextBlock] (okuma sırasıyla) ya da yanıt alınamadıysa None. Kota bittiyse
    gem.AllKeysExhausted."""
    exhausted = set()
    while len(exhausted) < len(clients):
        idx = key_index[0] % len(clients)
        if idx in exhausted:
            key_index[0] += 1
            continue
        try:
            raw = _call_image(clients[idx], image_bytes, mime)
            break
        except gem.DailyQuotaExceeded:
            exhausted.add(idx)
            key_index[0] += 1
    else:
        raise gem.AllKeysExhausted("Gemini anahtarlarının günlük kotası bitti.")
    if raw is None:
        return None
    return parse_blocks(raw, size)


def parse_blocks(raw: str, size: tuple) -> list:
    try:
        data = gem.extract_json(raw)
    except (json.JSONDecodeError, IndexError):
        return []
    if isinstance(data, dict):  # {"items": [...]} gibi sarılmış yanıt
        data = next((v for v in data.values() if isinstance(v, list)), [])
    if not isinstance(data, list):
        return []
    blocks = [from_model(o, size[0], size[1]) for o in data]
    return [b for b in blocks if b]
