"""
eptran — lib/qa_mode.py

QA (Gemini denetimi) OTOMATİK zincirde mi? Repo değişkeni QA_AUTO=1 ise review bitince qa.yml
tetiklenir ve ciltleme QA'dan sonra yapılır; DEĞİLSE (varsayılan) review bitince doğrudan
ciltleme (convert.yml) tetiklenir ve QA yalnızca elle (qa.yml workflow_dispatch) çalışır.

Neden varsayılan kapalı: QA bir kitapta bölüm başına bir Gemini isteği harcar (35 bölüm = 35
istek) ve ücretsiz kota günde ~20 istek/proje. Otomatik açıkken knh-12'de kota tükendi, kitap
QA'da takılı kaldı, ön tanıma ve tutarlılık raporuna kota kalmadı.
"""
import os


def qa_auto_enabled(env=None) -> bool:
    env = os.environ if env is None else env
    return str(env.get("QA_AUTO", "")).strip().lower() in ("1", "true", "yes")


# convert.yml'in zaman aşımı 30 dk; bundan uzun süredir "running" ise iş çökmüştür.
CONVERT_STALE_MINUTES = 45


def convert_active(status: dict) -> bool:
    """Ciltleme şu an gerçekten sürüyor mu? "running" ama güncellenmeyeli çok olduysa iş çökmüş
    (zaman aşımı, runner kaybı) sayılır. Eskiden "running" kalıcıydı: çöken bir ciltleme kitabı
    sonsuza dek takılı bırakıyordu, ne convert.yml ne güvenlik ağı bir daha başlatıyordu."""
    if status.get("convert_status") != "running":
        return False
    from lib.git_utils import is_stale_running
    return not is_stale_running(status, CONVERT_STALE_MINUTES)


def convert_due(status: dict) -> bool:
    """QA kapalıyken: review bitti ama ciltleme henüz başlamadı/bitmedi (ya da çöktü) mi?"""
    return (status.get("review_status") == "completed"
            and status.get("convert_status") != "completed"
            and not convert_active(status))
