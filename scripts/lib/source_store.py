"""
eptran — lib/source_store.py

KAYNAK DOSYALAR (İngilizce epub/pdf) Ocak 2027'den beri private `eptran-source` reposunda durur; public
eptran'da kalmaz. Kaynağı okuyan her yer buradan geçer:

  find(slug)            -> "input/.originals/<slug>.epub|.pdf" için okunabilir yerel yol ya da None
  locate(path)          -> aynı şey, tek yol için
  exists(path)          -> yerelde ya da eptran-source'ta var mı
  put(path, data, msg)  -> eptran-source'a yaz (varsa üstüne)
  delete(path, msg)     -> eptran-source'tan sil (sha verilirse yalnızca o sürümü)
  available()           -> token var mı (yazma denenebilir mi)
  offload_local(slug)   -> kitap dalında kalmış yerel kopyayı eptran-source'a taşı (PR'dan önce, convert.py)
  blob_sha(data)        -> git blob sha'sı (GitHub'ın verdiği "sha" ile karşılaştırmak için)

Önce çalışma klasörüne bakılır: geçiş döneminde ve eski kitap dallarında dosya hâlâ orada olabilir.
Yoksa eptran-source'tan AYNI yol indirilir. İndirilen dosya repo klasörüne DEĞİL, RUNNER_TEMP altındaki
bir önbelleğe yazılır: oraya yazılsaydı işin sonundaki `git add -A` kaynağı yeniden public repoya
commit'lerdi.

FAIL-SOFT: token yoksa, dosya yoksa ya da ağ hatası olursa None/False döner. Kaynak zaten isteğe bağlıydı
(çoğu kullanıcı "kaynak yoksa atla" der); yazma (put) ve silme ise hata fırlatır, çağıran karar verir.

Token: EPTRAN_SOURCE_TOKEN (iş akışlarında uygulamanın yalnızca eptran-source için ürettiği token).
Repo: EPTRAN_SOURCE_REPO (varsayılan dpentx/eptran-source), dal: EPTRAN_SOURCE_BRANCH (varsayılan main).
"""
import base64
import hashlib
import json
import os
import tempfile
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

DEFAULT_REPO = "dpentx/eptran-source"
ORIGINALS_DIR = "input/.originals"
SOURCE_EXTS = (".epub", ".pdf")
# Kuyruk dalında epub'ın yerine duran işaret dosyası: input/<dosya adı>.kaynak.json
# {"repo": ..., "path": <eptran-source'taki yol>, "boyut": ..., "sha": ...}
POINTER_SUFFIX = ".kaynak.json"
TIMEOUT = 180


def repo() -> str:
    return os.environ.get("EPTRAN_SOURCE_REPO") or DEFAULT_REPO


def branch() -> str:
    return os.environ.get("EPTRAN_SOURCE_BRANCH") or "main"


def _token() -> str:
    return (os.environ.get("EPTRAN_SOURCE_TOKEN") or "").strip()


def available() -> bool:
    """Token var mı: yoksa hiçbir ağ isteği atılmaz (uygulama eptran-source'a kurulu değil ya da yerel çalışma)."""
    return bool(_token())


def blob_sha(data: bytes) -> str:
    """git'in blob sha'sı; GitHub içerik API'sinin her dosya için verdiği "sha" bu. İndirilen dosyanın işaret
    dosyasındakiyle aynı sürüm olduğunu doğrulamak ve yalnızca o sürümü silmek için."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def cache_dir() -> str:
    return os.path.join(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir(), "eptran-source")


def _url(path: str) -> str:
    return f"https://api.github.com/repos/{repo()}/contents/{quote(path.lstrip('/'), safe='/')}"


def _request(method: str, path: str, accept: str, body: dict | None = None, query: str = ""):
    headers = {"Accept": accept, "User-Agent": "eptran-source-store",
               "Authorization": f"Bearer {_token()}", "X-GitHub-Api-Version": "2022-11-28"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    return urlopen(Request(_url(path) + query, data=data, headers=headers, method=method), timeout=TIMEOUT)


def _meta(path: str):
    """Dosyanın eptran-source'taki sha'sı (yoksa None). Token yoksa None."""
    if not _token():
        return None
    try:
        with _request("GET", path, "application/vnd.github.object+json",
                      query=f"?ref={quote(branch(), safe='')}") as resp:
            info = json.load(resp)
    except HTTPError as e:
        if e.code == 404:
            return None
        raise
    return info.get("sha") if isinstance(info, dict) and info.get("type") == "file" else None


def _normalize(path: str) -> str:
    """Repo köküne göre yol ("./input/x" -> "input/x"); mutlak yol olduğu gibi kalır."""
    return os.path.normpath(path).replace(os.sep, "/")


def locate(path: str):
    """Okunabilir yerel yol: çalışma klasöründeki dosya, önbellekteki kopya ya da az önce indirilen."""
    if os.path.isfile(path):
        return path
    rel = _normalize(path)
    cached = os.path.join(cache_dir(), rel)
    if os.path.isfile(cached):
        return cached
    if not _token() or rel.startswith("/"):
        return None
    try:
        with _request("GET", rel, "application/vnd.github.raw",
                      query=f"?ref={quote(branch(), safe='')}") as resp:
            os.makedirs(os.path.dirname(cached), exist_ok=True)
            tmp = cached + ".part"
            with open(tmp, "wb") as f:
                while True:
                    block = resp.read(1 << 20)
                    if not block:
                        break
                    f.write(block)
        os.replace(tmp, cached)
        print(f"  Kaynak eptran-source'tan indirildi: {rel} ({os.path.getsize(cached)} bayt)")
        return cached
    except HTTPError as e:
        if e.code != 404:
            print(f"  Uyarı: kaynak indirilemedi ({rel}: HTTP {e.code}).")
    except Exception as e:   # ağ, zaman aşımı, disk
        print(f"  Uyarı: kaynak indirilemedi ({rel}: {type(e).__name__}: {e}).")
    return None


def find(slug: str, originals_dir: str = ORIGINALS_DIR, exts=SOURCE_EXTS):
    """Kitabın kaynak dosyası (ilk bulunan uzantı), okunabilir yerel yol ya da None.
    originals_dir yalnızca YEREL arama içindir (mutlak yol ya da geçici klasör olabilir); eptran-source'ta
    dosya her zaman input/.originals/<slug><uzantı> yolundadır."""
    for ext in exts:
        local = os.path.join(originals_dir, f"{slug}{ext}")
        if os.path.isfile(local):
            return local
    for ext in exts:
        found = locate(f"{ORIGINALS_DIR}/{slug}{ext}")
        if found:
            return found
    return None


def exists(path: str) -> bool:
    if os.path.isfile(path) or os.path.isfile(os.path.join(cache_dir(), _normalize(path))):
        return True
    try:
        return _meta(_normalize(path)) is not None
    except Exception as e:
        print(f"  Uyarı: eptran-source'a bakılamadı ({path}: {type(e).__name__}).")
        return False


def put(path: str, data: bytes, message: str) -> None:
    """eptran-source'a yazar; dosya varsa üstüne. Token yoksa ya da GitHub reddederse hata fırlatır."""
    if not _token():
        raise RuntimeError("EPTRAN_SOURCE_TOKEN yok: kaynak eptran-source'a yazılamaz")
    rel = _normalize(path)
    body = {"message": message, "content": base64.b64encode(data).decode("ascii"), "branch": branch()}
    sha = _meta(rel)
    if sha:
        body["sha"] = sha
    with _request("PUT", rel, "application/vnd.github+json", body=body) as resp:
        resp.read()
    cached = os.path.join(cache_dir(), rel)
    os.makedirs(os.path.dirname(cached), exist_ok=True)
    with open(cached, "wb") as f:
        f.write(data)


def delete(path: str, message: str, sha: str | None = None) -> bool:
    """eptran-source'tan siler. Dosya yoksa False. sha verilirse yalnızca o sürüm silinir: dosya bu arada
    değiştiyse (aynı adla yeniden yüklendiyse) dokunulmaz, False. Token yoksa ya da GitHub başka bir sebeple
    reddederse hata fırlatır."""
    if not _token():
        raise RuntimeError("EPTRAN_SOURCE_TOKEN yok: eptran-source'tan silinemez")
    rel = _normalize(path)
    current = _meta(rel)
    if not current:
        return False
    if sha and current != sha:
        print(f"  {rel} bu arada değişmiş (yeniden yüklenmiş olabilir), silinmiyor.")
        return False
    try:
        with _request("DELETE", rel, "application/vnd.github+json",
                      body={"message": message, "sha": current, "branch": branch()}) as resp:
            resp.read()
    except HTTPError as e:
        # 409: sha ile silme arasında dosya değişti (yarış). Yeni sürüm kalır.
        if e.code == 409:
            print(f"  {rel} silinirken değişti, silinmedi.")
            return False
        raise
    cached = os.path.join(cache_dir(), rel)
    if os.path.isfile(cached):
        os.remove(cached)
    return True


def offload_local(slug: str, originals_dir: str = ORIGINALS_DIR) -> list:
    """Kitap dalında duran yerel kaynak kopyasını eptran-source'a taşır ve yerelden siler: kitap PR'ıyla public
    main'e girmesin. Böyle bir kopya iki durumda kalır: eski yükleme yolu (dosya kuyruk dalına elle bırakıldı) ve
    translate.py'nin yedeği eptran-source'a yazamadığı an. Orada zaten aynı içerik varsa yeniden yüklenmez;
    sonraki okumalar önbellekten. Taşınan yerel yolları döner. Token yoksa ya da yazılamazsa dosyaya dokunulmaz
    (pr_check "kaynak dosya kitap dalında" der)."""
    moved = []
    if not available():
        return moved
    for ext in SOURCE_EXTS:
        local = os.path.join(originals_dir, f"{slug}{ext}")
        if not os.path.isfile(local):
            continue
        rel = f"{ORIGINALS_DIR}/{slug}{ext}"
        with open(local, "rb") as f:
            data = f.read()
        try:
            if _meta(rel) != blob_sha(data):
                put(rel, data, f"yedek: {slug}{ext} (kitap dalından taşındı)")
            else:
                cached = os.path.join(cache_dir(), rel)
                os.makedirs(os.path.dirname(cached), exist_ok=True)
                with open(cached, "wb") as f:
                    f.write(data)
        except Exception as e:
            print(f"  Uyarı: {rel} eptran-source'a taşınamadı ({type(e).__name__}: {e}); kitap dalında kalıyor.")
            continue
        os.remove(local)
        moved.append(local)
        print(f"  Kaynak eptran-source'a taşındı, kitap dalından silindi: {rel}")
    return moved
