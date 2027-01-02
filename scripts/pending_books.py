"""
eptran — scripts/pending_books.py

Çevirisi bekleyen kitapların listesini ve kapaklarını eptran-library'nin `bekleyenler` dalına yazar:

    bekleyenler.json        liste: sıra, durum, başlık, yazar, kapak yolları
    <slug>/kapak.jpg        kapak (yükleme sitesinin "sıra" kartı gösterir)
    <slug>/kapak-saat.jpg   üstünde saat simgesi olan kapak (KOReader eklentisi gösterir)
    <slug>/bilgi.json       epub'dan okunan başlık ve yazar (epub her çalıştırmada inmesin diye)

"Bekleyen" = yüklenmiş ve sırada duran queue/<slug> dalları ile süren book/<slug> dalları (çeviri,
inceleme, ciltleme ya da PR onayı). Kitap yayımlanıp dalı silinince listeden ve daldan düşer.

NEDEN: Sıradaki kitabın kapağı, çevirisi başlayana kadar hiçbir yerde yoktu (kapak, çeviri başlarken
library'nin staging/<slug> dalına çıkarılıyor); yükleme sitesi renkli bir yer tutucu gösteriyordu,
KOReader eklentisi de bekleyen kitapları hiç bilmiyordu. Ayrı dal: library main'i onaylı ciltler
içindir, staging/<slug> ise ancak çeviri başlayınca açılır.

Tetikleyiciler (.github/workflows/pending-books.yml): yükleme (queue/** dalına epub/pdf push),
çevirinin başlaması (translate.py), PR kapanınca (delete-merged-book-branch.yml), birkaç saatte bir
güvenlik ağı ve elle. Her çalıştırma listeyi dalların o anki hâlinden baştan kurar; tekrar
çalıştırmak zararsız. Kapak her kitap için bir kez çıkarılır. Yalnızca epub'dan kapak çıkar (PDF'te
kapak yok, liste girdisi yine yazılır).

Fail-soft: bir kitabın kapağı çıkmazsa o kitap kapaksız listelenir; hiçbir şey çeviri hattını
etkilemez (bu iş akışı başka hiçbir şeyin ön koşulu değil).

Ortam: GH_TOKEN (eptran'ı okur, eptran-library'ye yazar), GITHUB_REPOSITORY, LIBRARY_REPO
(varsayılan dpentx/eptran-library), MAIN_BRANCH. Testler için LIBRARY_CLONE_URL.
"""
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BRANCH = "bekleyenler"
MANIFEST = "bekleyenler.json"
COVER = "kapak.jpg"
COVER_CLOCK = "kapak-saat.jpg"
INFO = "bilgi.json"
SOURCE_EXTS = (".epub", ".pdf")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
# Kuyruk dalının adı yüklenen dosyanın adından gelir (api/upload.js'in slugify'ı [^\w-] karakterlerini "_" yapar):
# büyük harf ve baştaki "_" olabilir ("Monogatari_Series_v08_-_NEKOMONOGATARI__WHITE___Vertical___LuCaZ_"). KOReader
# eklentisi ve yükleme sitesi listede yalnızca küçük harfli adları kabul ediyor; böyle bir kitap eskiden listeye
# hiç girmiyordu (Ocak 2027, Nekomonogatari Beyaz). Listeye küçük harfli karşılığı girer, dalın asıl adı "kuyruk"ta.
QUEUE_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# Durumlar (eklenti ve site bunları gösterir)
SIRADA = "sirada"              # queue/<slug>: yüklendi, sırasını bekliyor
CEVRILIYOR = "cevriliyor"      # book/<slug>: çeviri ya da inceleme sürüyor (Groq fazı)
HAZIRLANIYOR = "hazirlaniyor"  # çeviri bitti; QA / ciltleme sürüyor
ONAY = "onay-bekliyor"         # epub hazır, PR repo sahibinin onayını bekliyor
_BOOK_ORDER = {CEVRILIYOR: 0, HAZIRLANIYOR: 1, ONAY: 2}


# ---------------------------------------------------------------- GitHub (gh CLI)

class GitHub:
    """gh CLI üzerinden okuma. Testler sahtesini verir (aynı yöntemler)."""

    def __init__(self, repo: str, main_branch: str = "main"):
        self.repo, self.main = repo, main_branch

    def _gh(self, *args: str) -> str:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or "").strip()[:300] or f"gh {args[:2]} başarısız")
        return proc.stdout

    def branches(self) -> list:
        out = self._gh("api", f"repos/{self.repo}/branches", "--paginate", "--jq", ".[].name")
        return [n.strip() for n in out.splitlines() if n.strip()]

    def upload_info(self, branch: str) -> tuple:
        """(dosya yüklenmiş mi, ilk commit tarihi) — start_next_queue.py ile aynı kural."""
        out = self._gh("api", f"repos/{self.repo}/compare/{self.main}...{branch}",
                       "--jq", '[.ahead_by, (.commits[0].commit.committer.date // "")] | @tsv').strip()
        ahead, _, date = out.partition("\t")
        return int(ahead or 0) > 0, date

    def list_dir(self, path: str, ref: str) -> list:
        out = self._gh("api", f"repos/{self.repo}/contents/{path}?ref={ref}",
                       "--jq", '.[] | select(.type == "file") | .name')
        return [n.strip() for n in out.splitlines() if n.strip()]

    def read_json(self, path: str, ref: str):
        try:
            return json.loads(self._gh("api", "-H", "Accept: application/vnd.github.raw+json",
                                       f"repos/{self.repo}/contents/{path}?ref={ref}"))
        except Exception:
            return None

    def download(self, path: str, ref: str, dest: str, urlopen=None) -> None:
        """Dosyayı ham haliyle indirir (100 MB'a kadar). gh api burada kullanılamıyor: ikili yanıtı
        metin sanıp çeviriyor ve "transform: short source buffer" ile düşüyor (ilk canlı çalıştırma)."""
        from urllib.parse import quote
        from urllib.request import Request
        if urlopen is None:
            from urllib.request import urlopen
        url = (f"https://api.github.com/repos/{self.repo}/contents/{quote(path, safe='/')}"
               f"?ref={quote(ref, safe='')}")
        headers = {"Accept": "application/vnd.github.raw", "User-Agent": "eptran-pending-books"}
        token = os.environ.get("GH_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        with urlopen(Request(url, headers=headers), timeout=120) as resp, open(dest, "wb") as f:
            shutil.copyfileobj(resp, f)


# ---------------------------------------------------------------- liste

def _volume_of(slug: str, status: dict | None = None):
    vol = (status or {}).get("volume")
    if isinstance(vol, int) and vol > 0:
        return vol
    m = re.search(r"(\d+)$", slug or "")
    if m:
        return int(m.group(1))
    # Dosya adından gelen kuyruk adları: "..._v08_-_...", "Vol_12_...", "Volume-3".
    m = re.search(r"(?:^|[_\W])(?:v|vol|volume|cilt)[_ .-]*(\d{1,3})(?=$|[_\W])", slug or "", re.IGNORECASE)
    return int(m.group(1)) if m else None


def _queue_key(raw: str):
    """Kuyruk dalı adının listede kullanılan küçük harfli karşılığı (klasör adı da bu); uymuyorsa None."""
    key = re.sub(r"^[^a-z0-9]+", "", (raw or "").lower())
    return key if SLUG_RE.match(key) else None


def _book_state(status: dict | None) -> str:
    if not status:
        return CEVRILIYOR   # dal yeni açıldı, status.json henüz yok
    if status.get("status") != "completed" or status.get("review_status") != "completed":
        return CEVRILIYOR
    if status.get("convert_status") != "completed":
        return HAZIRLANIYOR
    return ONAY


def collect(api) -> list:
    """Bekleyen kitaplar, gösterim sırasıyla: önce süren kitaplar (sıra 0), sonra kuyruk (1, 2, ...)."""
    names = api.branches()
    books, started_from = [], set()
    for name in names:
        if not name.startswith("book/"):
            continue
        slug = name[len("book/"):]
        if not SLUG_RE.match(slug):
            continue
        st = api.read_json("status.json", name)
        if st and st.get("source_name"):
            started_from.add(st["source_name"])
        books.append({
            "slug": slug, "dal": name, "durum": _book_state(st), "sira": 0,
            "seri": (st or {}).get("library_series") or (st or {}).get("series") or None,
            "cilt": _volume_of(slug, st),
            "eklendi": (st or {}).get("started_at") or "",
            "_source": [f"input/.originals/{slug}{ext}" for ext in SOURCE_EXTS],
        })
    books.sort(key=lambda b: (_BOOK_ORDER[b["durum"]], b["eklendi"], b["slug"]))

    queue = []
    taken = {b["slug"] for b in books}
    for name in names:
        if not name.startswith("queue/"):
            continue
        raw = name[len("queue/"):]
        # Çevirisi yeni başlayan kitabın eski queue/ dalı translate.yml silene kadar birkaç saniye
        # durur; aynı kitap iki kez görünmesin (kısa adı değişmiş olabilir: knh-04 -> knh-4).
        if not QUEUE_SLUG_RE.match(raw) or raw in started_from or f"book/{raw}" in names:
            continue
        slug = _queue_key(raw)
        if not slug or slug in taken:
            continue
        taken.add(slug)
        try:
            ready, date = api.upload_info(name)
        except Exception as e:
            print(f"  Uyarı: {name} incelenemedi, atlanıyor: {e}")
            continue
        if not ready:
            continue   # yarım kalmış yükleme (yetim dal)
        entry = {"slug": slug, "dal": name, "durum": SIRADA, "seri": None,
                 "cilt": _volume_of(raw), "eklendi": date, "_source": None}
        if slug != raw:
            entry["kuyruk"] = raw   # api/status.js sıradaki kitabı dal adıyla eşler
        queue.append(entry)
    queue.sort(key=lambda q: (q["eklendi"], q["slug"]))
    for i, q in enumerate(queue, 1):
        q["sira"] = i
    return books + queue


def _private_source(api, entry: dict):
    """Kaynak private eptran-source'taysa (lib/source_store) okunabilir yerel kopyası: süren kitapta
    input/.originals/<slug>, sıradakinde kuyruk dalındaki işaret dosyasının gösterdiği yol."""
    from lib import source_store
    if entry["_source"]:
        return source_store.find(entry["slug"])
    try:
        names = sorted(n for n in api.list_dir("input", entry["dal"]) if n.endswith(source_store.POINTER_SUFFIX))
    except Exception:
        return None
    for name in names:
        path = (api.read_json(f"input/{name}", entry["dal"]) or {}).get("path")
        if path:
            return source_store.locate(path)
    return None


def _source_path(api, entry: dict):
    if entry["_source"]:
        names = set()
        try:
            names = set(api.list_dir("input/.originals", entry["dal"]))
        except Exception:
            pass
        for path in entry["_source"]:
            if os.path.basename(path) in names:
                return path
        return None
    try:
        files = [n for n in api.list_dir("input", entry["dal"]) if n.lower().endswith(SOURCE_EXTS)]
    except Exception:
        return None
    files.sort(key=lambda n: (os.path.splitext(n)[0] != entry["slug"], n))
    return f"input/{files[0]}" if files else None


# ---------------------------------------------------------------- kapak ve bilgi

def _epub_info(path: str) -> dict:
    from lib import epub_read

    book = epub_read.read_epub(path)

    def first(name):
        vals = book.get_metadata("DC", name) or []
        for v in vals:
            text = (v[0] if isinstance(v, tuple) else v) or ""
            text = re.sub(r"\s+", " ", str(text)).strip()
            if text:
                return text[:200]
        return None
    return {"baslik": first("title"), "yazar": first("creator")}


def clock_badge(img):
    """Kapağın ortasına "çevirisi bekliyor" saati çizer (beyaz daire, siyah halka ve akrep-yelkovan).
    Siyah-beyaz olduğu için e-mürekkep ekranda da okunur. Kapak hafifçe açılır ki saat öne çıksın."""
    from PIL import Image, ImageDraw

    img = img.convert("RGB")
    w, h = img.size
    img = Image.blend(img, Image.new("RGB", img.size, (255, 255, 255)), 0.25)
    d = max(24, round(min(w, h) * 0.40))
    s = 4                                   # yumuşak kenar için 4 kat büyük çizip küçült
    D = d * s
    badge = Image.new("RGBA", (D, D), (0, 0, 0, 0))
    g = ImageDraw.Draw(badge)
    ring = round(D * 0.075)
    g.ellipse((0, 0, D - 1, D - 1), fill=(20, 20, 20, 255))
    g.ellipse((ring, ring, D - 1 - ring, D - 1 - ring), fill=(255, 255, 255, 255))
    c = D / 2
    tick = round(D * 0.045)
    for k in range(12):                     # saat çizgileri (12, 3, 6, 9 kalın)
        a = math.radians(k * 30)
        r1, r2 = D * 0.40, D * (0.30 if k % 3 == 0 else 0.34)
        width = tick if k % 3 == 0 else max(2, tick // 2)
        g.line((c + r1 * math.sin(a), c - r1 * math.cos(a), c + r2 * math.sin(a), c - r2 * math.cos(a)),
               fill=(20, 20, 20, 255), width=width)

    def hand(angle_deg, length, width):
        a = math.radians(angle_deg)
        x, y = c + length * math.sin(a), c - length * math.cos(a)
        g.line((c, c, x, y), fill=(20, 20, 20, 255), width=width)
        g.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=(20, 20, 20, 255))

    hand(0, D * 0.30, round(D * 0.07))      # yelkovan 12'de
    hand(120, D * 0.20, round(D * 0.085))   # akrep 4'te
    dot = D * 0.07
    g.ellipse((c - dot, c - dot, c + dot, c + dot), fill=(20, 20, 20, 255))
    badge = badge.resize((d, d), Image.LANCZOS)
    img.paste(badge, ((w - d) // 2, (h - d) // 2), badge)
    return img


def _detect_series(info: dict, entry: dict):
    """Sıradaki kitabın serisi (library klasörü): epub başlığı/yazarı ve dosya adından, seri dosyalarının takma
    adlarıyla (lib/series.detect_from_metadata; tek ve net eşleşme yoksa None). Süren kitabın serisi status.json'da
    duruyor; sıradakininki yoktu, KOReader eklentisi onu serisinin klasörüne koyamıyordu (Nekomonogatari Beyaz)."""
    from lib import series as series_lib
    from lib.library_publish import _slug
    name = " ".join(x for x in (info.get("kaynak"), entry.get("kuyruk") or entry["slug"]) if x)
    try:
        slug = series_lib.detect_from_metadata(info.get("baslik") or "", info.get("yazar") or "", name)
    except Exception as e:
        print(f"  Uyarı: {entry['slug']} serisi bulunamadı: {e}")
        return None
    return _slug(slug) if slug else None


def series_names(entries: list) -> dict:
    """Listede geçen serilerin adı: {library klasörü: {"ad", "kisa_ad"}}, seri dosyasından (series/<seri>.json).
    KOReader eklentisi katalogda henüz olmayan (ilk cildi yayımlanmamış) bir seriyi bu adla kendi klasöründe
    toplar; katalogda olan serinin adını katalogdan alır. Seri dosyası olmayan klasör listeye girmez."""
    from lib import series as series_lib
    from lib.epub_meta import _series_file
    from lib.library_publish import _slug
    wanted = {e["seri"] for e in entries if e.get("seri")}
    out = {}
    for slug in sorted(series_lib._list_slugs()):
        key = _slug(slug)
        if key not in wanted or key in out:
            continue
        data = _series_file(slug)
        ad, kisa = data.get("series"), data.get("kisa_ad")
        row = {k: v.strip() for k, v in (("ad", ad), ("kisa_ad", kisa)) if isinstance(v, str) and v.strip()}
        if row:
            out[key] = row
    return out


def make_assets(api, entry: dict, folder: str) -> dict:
    """<folder>/kapak.jpg, kapak-saat.jpg ve bilgi.json'ı yazar (yoksa). Döner: bilgi (başlık/yazar)."""
    info_path = os.path.join(folder, INFO)
    cover_path = os.path.join(folder, COVER)
    if os.path.exists(info_path):
        try:
            with open(info_path, encoding="utf-8") as f:
                info = json.load(f)
            if os.path.exists(cover_path) or info.get("kapak_yok"):
                return info
        except (OSError, ValueError):
            pass
    src = _source_path(api, entry)
    private = None if src else _private_source(api, entry)
    if not src and not private:
        print(f"  {entry['slug']}: kaynak dosya bulunamadı, kapaksız listeleniyor.")
        return {}
    os.makedirs(folder, exist_ok=True)
    info = {"kaynak": os.path.basename(src or private)}
    with tempfile.TemporaryDirectory() as tmp:
        local = os.path.join(tmp, entry["slug"] + os.path.splitext(src or private)[1].lower())
        try:
            if private:
                shutil.copyfile(private, local)
            else:
                api.download(src, entry["dal"], local)
        except Exception as e:
            print(f"  Uyarı: {entry['dal']}:{src or private} indirilemedi: {e}")
            return {}
        if local.endswith(".epub"):
            try:
                info.update({k: v for k, v in _epub_info(local).items() if v})
            except Exception as e:
                print(f"  Uyarı: {entry['slug']} bilgisi okunamadı: {e}")
            from lib import cover
            found = cover.load_cover(entry["slug"], originals_dir=tmp)
            if found:
                from PIL import Image
                data, _mime = found
                img = Image.open(io.BytesIO(data)).convert("RGB")
                img.save(cover_path, format="JPEG", quality=85, optimize=True)
                clock_badge(img).save(os.path.join(folder, COVER_CLOCK), format="JPEG", quality=85,
                                      optimize=True)
            else:
                info["kapak_yok"] = True
        else:
            info["kapak_yok"] = True   # PDF: kapak çıkarılmıyor
    with open(info_path, "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return info


def manifest(entries: list, work: str, names: dict | None = None) -> dict:
    out = []
    for e in entries:
        folder = os.path.join(work, e["slug"])
        info = {}
        try:
            with open(os.path.join(folder, INFO), encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            pass

        def has(name, folder=folder):
            return os.path.exists(os.path.join(folder, name))
        row = {
            "slug": e["slug"], "durum": e["durum"], "sira": e["sira"],
            "baslik": info.get("baslik") or e["slug"], "yazar": info.get("yazar"),
            "seri": e["seri"], "cilt": e["cilt"], "eklendi": e["eklendi"] or None,
            "kapak": f"{e['slug']}/{COVER}" if has(COVER) else None,
            "kapak_saat": f"{e['slug']}/{COVER_CLOCK}" if has(COVER_CLOCK) else None,
        }
        if e.get("kuyruk"):
            row["kuyruk"] = e["kuyruk"]
        out.append(row)
    data = {"surum": 1, "kitaplar": out}
    if names:
        data["seriler"] = names
    return data


# ---------------------------------------------------------------- library dalı

README = """# bekleyenler

Bu dal otomatik yazılır (eptran: `scripts/pending_books.py`); elle değiştirme.

Çevirisi bekleyen kitaplar: sıradakiler ve çevirisi süren ya da onay bekleyenler. `bekleyenler.json`
listeyi, `<slug>/kapak.jpg` kapağı, `<slug>/kapak-saat.jpg` üstünde saat simgesi olan kapağı tutar
(KOReader eklentisi bunu gösterir). Kitap yayımlanınca buradan düşer ve `main`'e girer.
"""


def _run(cmd: list, cwd: str | None = None, check: bool = True) -> str:
    token = os.environ.get("GH_TOKEN", "")
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        if token:
            err = err.replace(token, "***")
        raise RuntimeError(f"{' '.join(cmd[:3])}... başarısız: {err[:400]}")
    return (proc.stdout or "").strip()


def _clone_url() -> str:
    override = os.environ.get("LIBRARY_CLONE_URL")
    if override:
        return override
    repo = os.environ.get("LIBRARY_REPO", "dpentx/eptran-library")
    return f"https://x-access-token:{os.environ['GH_TOKEN']}@github.com/{repo}.git"


def prepare(work: str) -> None:
    url = _clone_url()
    # Tam ref adı: "bekleyenler" deseni ls-remote'ta sondan eşleşir ve "koreader/bekleyenler" gibi
    # başka bir dalı da bulur (ilk canlı çalıştırmada böyle oldu, klon "dal yok" diye düştü).
    if _run(["git", "ls-remote", url, f"refs/heads/{BRANCH}"], check=False):
        _run(["git", "clone", "--quiet", "--depth", "1", "--branch", BRANCH, url, work])
    else:
        os.makedirs(work, exist_ok=True)
        _run(["git", "init", "--quiet", "-b", BRANCH], cwd=work)
        _run(["git", "remote", "add", "origin", url], cwd=work)
    name = _run(["git", "config", "user.name"], check=False) or "eptran-bot"
    mail = _run(["git", "config", "user.email"], check=False) or "eptran-bot@users.noreply.github.com"
    _run(["git", "config", "user.name", name], cwd=work)
    _run(["git", "config", "user.email", mail], cwd=work)


def write(work: str, data: dict) -> bool:
    """Liste değiştiyse yazar (tarih alanı tek başına değişiklik sayılmaz). Döner: değişti mi."""
    path = os.path.join(work, MANIFEST)
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = None
    if old and {k: v for k, v in old.items() if k != "guncellendi"} == data:
        return False
    out = dict(data, guncellendi=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return True


def prune(work: str, keep: set) -> list:
    removed = []
    for name in sorted(os.listdir(work)):
        full = os.path.join(work, name)
        if os.path.isdir(full) and not name.startswith(".") and name not in keep:
            shutil.rmtree(full)
            removed.append(name)
    return removed


def commit(work: str, message: str) -> bool:
    _run(["git", "add", "-A"], cwd=work)
    if not _run(["git", "status", "--porcelain"], cwd=work):
        return False
    _run(["git", "commit", "--quiet", "-m", message], cwd=work)
    return True


def push(work: str) -> bool:
    proc = subprocess.run(["git", "push", "--quiet", "origin", f"HEAD:{BRANCH}"], cwd=work,
                          capture_output=True, text=True)
    return proc.returncode == 0


def run(api, root: str, attempts: int = 2) -> bool:
    """Listeyi kurar, dala yazar. Döner: dal değişti mi. Push reddedilirse (aynı anda başka bir
    çalıştırma yazdı) dal yeniden klonlanıp her şey baştan kurulur: liste dalların o anki hâlinden
    hesaplandığı için birleştirmeye gerek yok, var olan kapaklar yeniden kullanılır."""
    entries = collect(api)
    summary = ", ".join(f"{e['slug']} ({e['durum']})" for e in entries) or "yok"
    print(f"Bekleyen kitaplar: {summary}")
    for attempt in range(attempts):
        work = os.path.join(root, f"bekleyenler-{attempt}")
        prepare(work)
        if not os.path.exists(os.path.join(work, "README.md")):
            with open(os.path.join(work, "README.md"), "w", encoding="utf-8") as f:
                f.write(README)
        for e in entries:
            info = {}
            try:
                info = make_assets(api, e, os.path.join(work, e["slug"])) or {}
            except Exception as ex:   # bir kitabın kapağı listeyi bozmasın
                print(f"  Uyarı: {e['slug']} kapağı hazırlanamadı: {ex}")
            if not e.get("seri"):
                e["seri"] = _detect_series(info, e)
        removed = prune(work, {e["slug"] for e in entries})
        if removed:
            print(f"  Listeden düşenler: {', '.join(removed)}")
        write(work, manifest(entries, work, series_names(entries)))
        if not commit(work, f"bekleyenler: {len(entries)} kitap"):
            return False
        if push(work):
            return True
        print("  Uyarı: bekleyenler dalı bu arada değişmiş; baştan kuruluyor.")
    raise RuntimeError("bekleyenler dalına yazılamadı")


def main() -> int:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo:
        print("GITHUB_REPOSITORY tanımlı değil — çıkılıyor.")
        return 0
    api = GitHub(repo, os.environ.get("MAIN_BRANCH", "main"))
    with tempfile.TemporaryDirectory() as tmp:
        changed = run(api, tmp)
    print("bekleyenler dalı güncellendi." if changed else "Değişiklik yok.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:   # fail-soft: bu iş başka hiçbir şeyin ön koşulu değil
        print(f"Uyarı: bekleyen kitap listesi yazılamadı: {e}", file=sys.stderr)
        sys.exit(0)
