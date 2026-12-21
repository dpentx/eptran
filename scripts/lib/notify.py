"""
eptran — scripts/lib/notify.py

Telefon/masaüstü bildirimleri (ntfy). Yalnızca önemli olaylar için kullanılır: kitap bitti
(tamamlanma PR'ı açıldı), bir iş akışı hata verdi, okuyucu önerileri ya da yeniden çeviri PR'ı
incelemeyi bekliyor, haftalık sağlık raporunda sorun var.

HER ZAMAN fail-soft: bildirim gönderilemezse (konu tanımlı değil, ağ hatası, sunucu kapalı)
yalnızca loga bir satır yazılır; hiçbir iş bildirim yüzünden başarısız olmaz.

Ortam:
  NTFY_TOPIC  abone olunan konu adı (repo secret'ı). Konu adını bilen herkes bildirimleri
              okuyabildiği için tahmin edilemez, uzun bir ad olmalı.
  NTFY_URL    sunucu (isteğe bağlı; varsayılan https://ntfy.sh). Kendi sunucun varsa onun adresi.

Telefonda: ntfy uygulamasını kur (Android: F-Droid/Play, iOS: App Store) → "Subscribe to topic"
→ konu adını yaz. Gönderim JSON ile yapılır; Türkçe karakterler sorunsuz gider.
"""
import json
import os
import urllib.request

DEFAULT_URL = "https://ntfy.sh"
MAX_MESSAGE = 3500  # ntfy tek mesajı 4096 bayttan büyükse eke çevirir; kısa tutuyoruz


def enabled() -> bool:
    return bool(os.environ.get("NTFY_TOPIC", "").strip())


def payload(title: str, message: str, url: str = None, tags=None, priority: int = None) -> dict:
    """ntfy JSON gövdesi (konu dahil). Test edilebilsin diye ayrı."""
    body = {
        "topic": os.environ.get("NTFY_TOPIC", "").strip(),
        "title": (title or "eptran")[:200],
        "message": (message or "")[:MAX_MESSAGE] or "-",
    }
    if url:
        body["click"] = url
        body["actions"] = [{"action": "view", "label": "Aç", "url": url}]
    if tags:
        body["tags"] = [tags] if isinstance(tags, str) else list(tags)
    if priority:
        body["priority"] = int(priority)
    return body


def send(title: str, message: str, url: str = None, tags=None, priority: int = None,
         timeout: int = 10) -> bool:
    """Bildirim gönderir. Döner: gönderildi mi. Asla istisna fırlatmaz."""
    if not enabled():
        return False
    base = (os.environ.get("NTFY_URL") or DEFAULT_URL).strip().rstrip("/")
    try:
        data = json.dumps(payload(title, message, url, tags, priority)).encode("utf-8")
        req = urllib.request.Request(base, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ok = 200 <= resp.status < 300
        print(f"  Bildirim {'gönderildi' if ok else 'gönderilemedi'}: {title}")
        return ok
    except Exception as e:  # ağ/sunucu hatası işi bozmasın
        print(f"  Uyarı: bildirim gönderilemedi ({type(e).__name__}).")
        return False
