"""
eptran — queue_nudge.py
Saatlik hafif güvenlik ağı (queue-nudge.yml): çevirisi süren ama queue-worker zinciri kopmuş
kitapları bulup zinciri yeniden başlatır.

Ne zaman tetikler: book/<slug> dalının status.json'unda status "running" ve queue_mode açıksa VE
o dal için şu an kuyrukta ya da çalışmakta olan bir queue-worker veya kilidin açılmasını bekleyen
bir queue-retry YOKSA. İki iş akışı da run-name'inde dal adını taşır ("queue-worker book/knh-3",
"queue-retry book/knh-3 (240 sn)"); eşleşme tam dal adıyla yapılır (book/knh-1, book/knh-12'yi
"canlı" saymaz).

Neden ayrı: translate.yml'in 6 saatlik taraması review, QA ve ciltlemeyi de dürtüyor. QA'nın deneme
sayacı Gemini'nin günlük kotasına göre ayarlı; o taramayı sıklaştırmak kitapları kota sıfırlanmadan
çözülmemiş bulgularla ciltletirdi. Bu betik yalnızca çeviri kuyruğuna bakar ve süren bir zinciri
ikilemez. Rate limit'te zincirin kopması ayrıca queue-retry.yml ile ele alınır (queue_worker.py);
burası zaman aşımı, tetikleme hatası gibi öngörülmemiş kopmalar içindir.

--after-run (notify-failures.yml → restart): az önce hata ya da zaman aşımıyla biten işçi koşusunun
zincirini hemen onarır. GitHub'ın cron'u "saatlik" taramayı günde yalnızca birkaç kez çalıştırdığı için
kopan zincir saatlerce bekliyordu.

Fail-soft: hata olursa uyarı basar, 0 ile çıkar.
Ortam: GH_TOKEN (contents: read, actions: write), GITHUB_REPOSITORY; --after-run için ayrıca RUN_TITLE,
RUN_CONCLUSION, RUN_STARTED, RUN_UPDATED (workflow_run olayından).
"""
import json
import os
import subprocess
import sys
from datetime import datetime

from lib import queue_state

ACTIVE_STATES = {"queued", "in_progress", "waiting", "pending", "requested"}
WATCHED_WORKFLOWS = ("queue-worker.yml", "queue-retry.yml")
# İşçinin süresi 20 dk. Bundan çok önce iptal edilen koşuyu insan durdurmuştur: hemen yeniden başlatılmaz.
MANUAL_CANCEL_MINUTES = 15
# Art arda bu kadar koşu düştüyse sorun anlık değildir; sıkı döngüye girmemek için saatlik taramaya bırakılır.
MAX_STREAK = 3


def _gh(*args: str) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"gh {' '.join(args[:2])} başarısız")
    return result.stdout


def book_branches(repo: str, gh=_gh) -> list:
    out = gh("api", f"repos/{repo}/branches", "--paginate", "--jq", ".[].name")
    return [line.strip() for line in out.splitlines() if line.strip().startswith("book/")]


def read_status(repo: str, branch: str, gh=_gh):
    """Dalın status.json'u (dict) ya da okunamıyorsa None."""
    try:
        raw = gh("api", "-H", "Accept: application/vnd.github.raw+json",
                 f"repos/{repo}/contents/status.json?ref={branch}")
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def active_run_titles(repo: str, gh=_gh) -> list:
    titles = []
    for workflow in WATCHED_WORKFLOWS:
        out = gh("run", "list", "-R", repo, "--workflow", workflow,
                 "--json", "status,displayTitle", "--limit", "40")
        for run in json.loads(out or "[]"):
            if run.get("status") in ACTIVE_STATES:
                titles.append(str(run.get("displayTitle") or ""))
    return titles


def translation_running(status) -> bool:
    """Çevirisi süren ve bilerek durdurulmamış kitap (aynı parça art arda düşünce işçi kuyruğu
    durdurur; dürtmek aynı hatayı tekrarlatırdı, bkz. lib/queue_state.py)."""
    return (bool(status) and status.get("status") == "running" and bool(status.get("queue_mode"))
            and not queue_state.halted(status))


def chain_alive(branch: str, titles: list) -> bool:
    """run-name'in ikinci sözcüğü tam olarak dal adıysa o dal için iş var demektir."""
    return any(title.split()[1:2] == [branch] for title in titles)


def failure_streak(repo: str, branch: str, gh=_gh) -> int:
    """Dalın en son kaç işçi koşusu üst üste başarısız bitti."""
    out = gh("run", "list", "-R", repo, "--workflow", "queue-worker.yml",
             "--json", "status,conclusion,displayTitle", "--limit", "40")
    streak = 0
    for run in json.loads(out or "[]"):           # en yeniden eskiye
        if run.get("status") != "completed" or not chain_alive(branch, [str(run.get("displayTitle") or "")]):
            continue
        if run.get("conclusion") == "success":
            break
        streak += 1
    return streak


def _minutes(started: str, ended: str) -> float:
    a, b = (datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (started, ended))
    return (b - a).total_seconds() / 60


def after_run(gh=_gh, env=os.environ) -> int:
    """Az önce başarısız biten işçi koşusunun zincirini, gerekiyorsa, hemen yeniden başlatır."""
    repo, conclusion = env.get("GITHUB_REPOSITORY", ""), env.get("RUN_CONCLUSION", "")
    branch = (env.get("RUN_TITLE", "").split() + ["", ""])[1]
    if not repo or not branch.startswith("book/"):
        print("Kitap dalı değil — dokunulmuyor.")
        return 0
    if conclusion == "cancelled" and _minutes(env["RUN_STARTED"], env["RUN_UPDATED"]) < MANUAL_CANCEL_MINUTES:
        print(f"[{branch}] koşu elle iptal edilmiş — hemen yeniden başlatılmıyor.")
        return 0
    if not translation_running(read_status(repo, branch, gh)):
        print(f"[{branch}] çevirisi sürmüyor — dokunulmuyor.")
        return 0
    streak = failure_streak(repo, branch, gh)
    if streak >= MAX_STREAK:
        print(f"[{branch}] son {streak} koşu üst üste düştü — saatlik tarama deneyecek.")
        return 0
    if chain_alive(branch, active_run_titles(repo, gh)):
        print(f"[{branch}] zincir canlı — dokunulmuyor.")
        return 0
    gh("workflow", "run", "queue-worker.yml", "-R", repo, "-f", f"branch={branch}")
    print(f"[{branch}] koşu yarıda kaldı ({conclusion}) — queue-worker yeniden tetiklendi.")
    return 0


def main(gh=_gh) -> int:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo:
        print("GITHUB_REPOSITORY tanımlı değil — çıkılıyor.")
        return 0
    targets = [b for b in book_branches(repo, gh) if translation_running(read_status(repo, b, gh))]
    if not targets:
        print("Çevirisi süren kitap yok.")
        return 0
    titles = active_run_titles(repo, gh)
    for branch in targets:
        if chain_alive(branch, titles):
            print(f"[{branch}] zincir canlı (çalışan ya da bekleyen iş var) — dokunulmuyor.")
            continue
        gh("workflow", "run", "queue-worker.yml", "-R", repo, "-f", f"branch={branch}")
        print(f"[{branch}] zincir kopmuş — queue-worker tetiklendi.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(after_run() if "--after-run" in sys.argv[1:] else main())
    except Exception as e:  # fail-soft: yardımcı bir güvenlik ağı, asıl işleri bozmamalı
        print(f"Uyarı: queue_nudge başarısız: {e}", file=sys.stderr)
        sys.exit(0)
