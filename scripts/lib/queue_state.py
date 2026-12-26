"""
Çeviri kuyruğunda takılan parça (status.json → "takilan_parca").

Bir parça çevrilemez ve bölünemezse queue_worker zinciri koparmaz: FAILED_RETRY_SECONDS sonra
queue-retry.yml ile yeniden dener. Aynı parça üst üste MAX_FAILED_RETRIES kez düşerse durur ve haber
verir ("durdu": True); o zaman saatlik dürtme (queue_nudge.py) ile translate.yml'in taraması da o
kitabı dürtmez, yoksa aynı hatayı sonsuza dek tekrarlarlardı. Elle tetiklenen her run yine bir kez
dener; parça geçince kayıt silinir.

Neden (knh-3, Aralık 2026): parça çevrilemeyince işçi "bir sonraki tetiklemede denenecek" deyip
çıkıyordu; sonraki tetikleme GitHub'ın cron'una kalıyordu ve GitHub saatlik çalıştırmaların çoğunu hiç
başlatmadı, kitap saatlerce durdu.
"""

FAILED_RETRY_SECONDS = 15 * 60
MAX_FAILED_RETRIES = 4
KEY = "takilan_parca"


def halted(status) -> bool:
    """Kuyruk bilerek durduruldu mu (aynı parça MAX_FAILED_RETRIES kez düştü)."""
    return bool(isinstance(status, dict) and (status.get(KEY) or {}).get("durdu"))


def note_failure(status: dict, part_key: str) -> int:
    """Başarısız denemeyi kaydeder; bu parçanın kaçıncı üst üste başarısızlığı olduğunu döner.
    Sınır aşılınca kayda "durdu": True yazılır."""
    prev = status.get(KEY) or {}
    tries = int(prev.get("deneme") or 0) + 1 if prev.get("parca") == part_key else 1
    status[KEY] = {"parca": part_key, "deneme": tries}
    if tries > MAX_FAILED_RETRIES:
        status[KEY]["durdu"] = True
    return tries


def clear(status: dict) -> None:
    status.pop(KEY, None)
