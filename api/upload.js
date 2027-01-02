import crypto from "node:crypto";

export const config = { maxDuration: 30 };

// Aynı anda sırada bekleyebilecek en fazla kitap sayısı (çevrilmekte olan hariç).
const MAX_QUEUE = 10;

// Paylaşılan bir yükleme şifresiyle basit ama etkili bir erişim kontrolü.
// Bu olmadan /api/upload'ı bilen HERKES (tarayıcı bile açmadan) bir
// queue/<slug> dalı açtırıp repo-geneli contents+actions yazma izinli
// gerçek bir GitHub token'ı alabiliyordu — bkz. güvenlik incelemesi
// notları. timingSafeEqual, şifre karşılaştırmasının süresinden şifrenin
// doğru kısmının tahmin edilebilmesini (timing attack) önlüyor.
function checkSecret(provided) {
  const expected = process.env.UPLOAD_SECRET;
  if (!expected) return false; // secret tanımlı değilse KİMSEYİ içeri alma
  const a = Buffer.from(String(provided || ""));
  const b = Buffer.from(expected);
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

// Kitap slug'ı — translate.py'deki book_slug hesabıyla BİREBİR aynı mantık.
export function slugify(filename) {
  const noExt = filename.replace(/\.(epub|pdf)$/i, "");
  return noExt.replace(/[^\w-]/g, "_");
}

// Kaynak dosyalar (İngilizce epub/pdf) Ocak 2027'den beri private bir repoda durabilir: Vercel ortam
// değişkeni EPTRAN_SOURCE_REPO (ör. dpentx/eptran-source; bkz. scripts/lib/source_store.py). Tanımlıysa:
//  - start, tarayıcıya YALNIZCA o repoya yazabilen token verir; dosya oraya `queue/<dosya adı>` olarak gider,
//  - finalize dosyanın orada durduğunu doğrular ve eptran'ın queue/<slug> dalına küçük bir işaret dosyası
//    (input/<dosya adı>.kaynak.json: repo, yol, boyut, sha) yazar. Kuyruğun "hazır" mantığı (dal main'in
//    önünde mi) değişmez, epub public repoya hiç girmez; translate.py işareti görünce dosyayı oradan indirir.
// Tanımsızsa eski yol: dosya doğrudan eptran'ın kuyruk dalına (input/<dosya adı>).
export const POINTER_SUFFIX = ".kaynak.json";

// Dosya adı iki repoda da yol parçası olarak kullanılıyor: alt klasör ya da gizli dosya açamasın.
export function safeFilename(name) {
  return (
    typeof name === "string" &&
    name.length > 0 &&
    name.length <= 200 &&
    !/[\/\\\u0000-\u001f]/.test(name) &&
    !name.startsWith(".") &&
    (name.endsWith(".epub") || name.endsWith(".pdf"))
  );
}

// Contents API yolu: her parça ayrı kodlanır, "/" ayraç olarak kalır.
function encodePath(path) {
  return path.split("/").map(encodeURIComponent).join("/");
}

// Library ağacında '<seri>/<slug>/NNN.txt' yollarını eşleyen regex (nokta öneklileri, ör.
// .golden/, seri sayılmaz). slug içindeki özel karakterler kaçırılır.
export function bookChapterRegex(slug) {
  const esc = slug.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp("^[^/.][^/]*/" + esc + "/\\d{3}\\.txt$");
}

// Aynı cilt daha önce çevrilip yayımlanmış mı? (eptran main output/<slug>/ ya da library main
// <seri>/<slug>/NNN.txt.) Tekrar yükleme eski çeviriyi sessizce ezmesin diye start aşamasında
// onay istenir. Kontrol yapılamazsa (ağ/izin) boş döner: yükleme kilitlenmesin.
async function existingBookLocations(gh, token, slug) {
  const found = [];
  try {
    const r = await gh(`/contents/output/${encodeURIComponent(slug)}?ref=${process.env.GH_BRANCH || "main"}`);
    if (r.ok) found.push("eptran (output/)");
  } catch {}
  try {
    const lib = process.env.LIBRARY_REPO || "dpentx/eptran-library";
    const r = await fetch(`https://api.github.com/repos/${lib}/git/trees/main?recursive=1`, {
      headers: { Authorization: `token ${token}` },
    });
    if (r.ok) {
      const data = await r.json();
      const re = bookChapterRegex(slug);
      if ((data.tree || []).some((t) => re.test(t.path || ""))) found.push("eptran-library");
    }
  } catch {}
  return found;
}

function base64url(buf) {
  return Buffer.from(buf)
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

// GitHub App için kısa ömürlü bir JWT imzalar (RS256). Ek npm paketi
// gerektirmesin diye Node'un yerleşik crypto modülüyle elle yapılıyor.
function buildAppJwt(appId, privateKey) {
  const now = Math.floor(Date.now() / 1000);
  const header = { alg: "RS256", typ: "JWT" };
  // iat'ı 30sn geriden başlatmak saat senkron sapmalarına karşı GitHub'ın
  // önerdiği bir pratik; exp en fazla 10dk olabiliyor, 9dk kullanıyoruz.
  const payload = { iat: now - 30, exp: now + 540, iss: appId };
  const unsigned = `${base64url(JSON.stringify(header))}.${base64url(JSON.stringify(payload))}`;
  const signature = crypto.createSign("RSA-SHA256").update(unsigned).sign(privateKey);
  return `${unsigned}.${base64url(signature)}`;
}

// Sadece verilen repo(lar)a, sadece istenen izinlere sahip, ~1 saat sonra
// kendiliğinden ölen bir kurulum token'ı üretir. APP_ID/APP_PRIVATE_KEY
// tanımlı değilse null döner (çağıran taraf ele alır).
async function getScopedToken(repos, permissions) {
  const appId = process.env.APP_ID;
  const privateKey = (process.env.APP_PRIVATE_KEY || "").replace(/\\n/g, "\n");
  if (!appId || !privateKey) return null;

  const jwt = buildAppJwt(appId, privateKey);
  const ghApp = (path, opts = {}) =>
    fetch(`https://api.github.com${path}`, {
      ...opts,
      headers: {
        Authorization: `Bearer ${jwt}`,
        Accept: "application/vnd.github+json",
        ...(opts.headers || {}),
      },
    });

  const instRes = await ghApp("/app/installations");
  if (!instRes.ok) throw new Error("App installations alınamadı");
  const installations = await instRes.json();
  if (!installations.length) throw new Error("App hiçbir hesaba kurulu değil");
  const installationId = installations[0].id;

  const tokenRes = await ghApp(`/app/installations/${installationId}/access_tokens`, {
    method: "POST",
    body: JSON.stringify({
      repositories: repos.map((r) => r.split("/")[1]),
      permissions,
    }),
  });
  if (!tokenRes.ok) {
    // Uygulama repoya kurulu değilse GitHub 422 ve "not accessible to the parent installation" der.
    const detail = await tokenRes.json().catch(() => ({}));
    throw new Error(`Kurulum token'ı alınamadı (HTTP ${tokenRes.status}${detail.message ? ": " + detail.message : ""})`);
  }
  const tokenData = await tokenRes.json();
  return tokenData.token;
}

// Kaynak reposunda queue/<dosya adı> var mı: {sha, size} ya da null. Klasör listesi kullanılıyor, çünkü
// 1 MB'tan büyük dosyanın kendisini içerik API'si varsayılan biçimde vermiyor; liste her boyutta sha ve boyut
// taşır. Repo boşsa ya da klasör yoksa 404 → null.
async function findQueuedSource(token, sourceRepo, sourceBranch, filename) {
  const r = await fetch(
    `https://api.github.com/repos/${sourceRepo}/contents/queue?ref=${encodeURIComponent(sourceBranch)}`,
    { headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" } }
  );
  if (!r.ok) return null;
  const items = await r.json().catch(() => []);
  const hit = Array.isArray(items) && items.find((i) => i && i.type === "file" && i.name === filename);
  return hit ? { sha: hit.sha, size: hit.size } : null;
}

// finalize (kaynaklar private repodayken): dosyanın orada GERÇEKTEN durduğunu doğrular ve kuyruk dalına işaret
// dosyasını yazar. Token iki repoya açık (doğrulama + commit) ve tarayıcıya hiç çıkmaz. Commit'i uygulama
// atar (eski yolda epub'ı tarayıcı aynı uygulamanın token'ıyla commit'liyordu): queue/** push'u
// pending-books.yml'i yine tetikler; GH_PAT sahibinin adı da commit'e girmez.
async function linkQueuedSource({ repo, sourceRepo, sourceBranch, branch, filename }) {
  let token;
  try {
    token = await getScopedToken([repo, sourceRepo], { contents: "write" });
  } catch (e) {
    return { status: 500, error: `Kaynak reposuna bakılamadı (${e.message})` };
  }
  if (!token) return { status: 500, error: "APP_ID / APP_PRIVATE_KEY Vercel'de tanımlı değil" };

  const src = await findQueuedSource(token, sourceRepo, sourceBranch, filename);
  if (!src) return { status: 409, error: "Dosya kaynak reposunda bulunamadı — yükleme tamamlanmamış" };

  const pointer = { repo: sourceRepo, path: `queue/${filename}`, boyut: src.size, sha: src.sha };
  const put = await fetch(
    `https://api.github.com/repos/${repo}/contents/${encodePath(`input/${filename}${POINTER_SUFFIX}`)}`,
    {
      method: "PUT",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        message: `upload: ${filename}`,
        content: Buffer.from(JSON.stringify(pointer, null, 2) + "\n").toString("base64"),
        branch,
      }),
    }
  );
  // 422: işaret zaten var (aynı finalize iki kez geldi); karar çağıranın uploadInfo'sunda.
  if (!put.ok && put.status !== 422) {
    const detail = await put.json().catch(() => ({}));
    return { status: 502, error: `İşaret dosyası yazılamadı (HTTP ${put.status}: ${detail.message || "?"})` };
  }
  return {};
}

async function listBranchNames(gh) {
  const res = await gh("/branches?per_page=100");
  if (!res.ok) throw new Error("Dal listesi alınamadı");
  return (await res.json()).map((b) => b.name);
}

// Hâlâ ÇEVRİLEN bir kitap var mı? Sıra yalnızca Groq fazını (çeviri + review)
// bekler; QA (Gemini kotasına bağlı, saatler/günler sürebilir), ciltleme ve
// PR merge'ü sırayı TUTMAZ. status.json okunamazsa (dal yeni açıldı)
// temkinli davranıp çevriliyor sayarız.
async function hasBookInProgress(gh, names) {
  const books = names.filter((n) => n.startsWith("book/"));
  const flags = await Promise.all(
    books.map(async (name) => {
      try {
        const r = await gh(`/contents/status.json?ref=${encodeURIComponent(name)}`);
        if (!r.ok) return true;
        const data = await r.json();
        const status = JSON.parse(Buffer.from(data.content, "base64").toString());
        return !(status.status === "completed" && status.review_status === "completed");
      } catch {
        return true;
      }
    })
  );
  return flags.some(Boolean);
}

// Bir queue/<slug> dalında dosya GERÇEKTEN yüklenmiş mi? (main'e göre en az
// 1 commit ilerde mi). Yükleme yarıda kalmış yetim dallar "hazır" sayılmaz.
// Hazırsa yüklemenin tarihi de döner (sıralama için).
async function uploadInfo(gh, mainBranch, name) {
  const res = await gh(`/compare/${mainBranch}...${name}`);
  if (!res.ok) return { name, ready: false, date: "" };
  const data = await res.json();
  const ready = (data.ahead_by || 0) > 0;
  const date = ready ? data.commits?.[0]?.commit?.committer?.date || "" : "";
  return { name, ready, date };
}

// finalize, tarayıcının az önceki commit'i GitHub'ın dal/karşılaştırma yanıtlarına yansısın diye kısa bir
// süre bekler. Testler UPLOAD_FINALIZE_DELAY_MS=0 ile beklemez.
function finalizeDelayMs() {
  const v = Number(process.env.UPLOAD_FINALIZE_DELAY_MS);
  return Number.isFinite(v) && v >= 0 ? v : 1500;
}

export default async function handler(req, res) {
  if (req.method !== "POST")
    return res.status(405).json({ error: "Method not allowed" });

  const REPO = process.env.GH_REPO;
  const TOKEN = process.env.GH_PAT;
  const MAIN_BRANCH = process.env.GH_BRANCH || "main";
  // Boşsa eski yol (dosya eptran'ın kuyruk dalına). Bkz. POINTER_SUFFIX üstündeki not.
  const SOURCE_REPO = (process.env.EPTRAN_SOURCE_REPO || "").trim();
  const SOURCE_BRANCH = process.env.EPTRAN_SOURCE_BRANCH || "main";

  if (!REPO || !TOKEN)
    return res.status(500).json({ error: "Sunucu yapılandırması eksik" });

  const gh = (path, opts = {}) =>
    fetch(`https://api.github.com/repos/${REPO}${path}`, {
      ...opts,
      headers: {
        Authorization: `token ${TOKEN}`,
        "Content-Type": "application/json",
        ...(opts.headers || {}),
      },
    });

  const body = req.body || {};

  // Her iki aşama için de (start ve finalize) şifre zorunlu — yalnızca
  // start'ı korumak yetmez, çünkü finalize tek başına bilinen bir dalda
  // workflow tetiklemeye izin veriyor.
  if (!checkSecret(body.secret)) {
    return res.status(401).json({ error: "Yetkisiz" });
  }

  try {
    // İKİNCİ AŞAMA: dosya GitHub'a doğrudan (tarayıcıdan) yüklendikten
    // SONRA çağrılır — bu istek küçük (sadece dal adı), Vercel'in
    // boyut sınırına takılmaz.
    //
    // Sıraya ekleme: HÂLÂ ÇEVRİLEN bir kitap (book/*, çeviri veya review
    // bitmemiş) ya da aynı anda daha önce yüklenmiş başka bir bekleyen kitap
    // varsa workflow BURADA tetiklenmez; kitap queue/<slug> dalında bekler ve
    // öndeki kitabın review'u bitince (QA/ciltleme/merge'ü beklemeden)
    // kendiliğinden başlatılır (bkz. scripts/start_next_queue.py). Sadece
    // sistem boşsa workflow'u burada, uzun ömürlü sunucu token'ıyla
    // (GH_PAT) tetikliyoruz.
    if (body.action === "finalize") {
      const { branch, filename } = body;
      if (!branch || !branch.startsWith("queue/"))
        return res.status(400).json({ error: "Geçerli bir queue dalı gerekli" });
      // Kaynak private repodayken işaret dosyası bu addan yazılır: ad dala ait olmalı (başka bir kitabın
      // dalına işaret yazılamasın).
      if (SOURCE_REPO && !(safeFilename(filename) && `queue/${slugify(filename)}` === branch))
        return res.status(400).json({ error: "Geçerli bir dosya adı gerekli" });

      await new Promise((r) => setTimeout(r, finalizeDelayMs()));

      const names = await listBranchNames(gh);
      if (!names.includes(branch))
        return res.status(404).json({ error: "Kuyruk dalı bulunamadı" });

      let mine = await uploadInfo(gh, MAIN_BRANCH, branch);
      if (!mine.ready && SOURCE_REPO) {
        const linked = await linkQueuedSource({
          repo: REPO, sourceRepo: SOURCE_REPO, sourceBranch: SOURCE_BRANCH, branch, filename,
        });
        if (linked.error) return res.status(linked.status).json({ error: linked.error });
        mine = await uploadInfo(gh, MAIN_BRANCH, branch);
      }
      if (!mine.ready)
        return res.status(409).json({ error: "Dosya dalda bulunamadı — yükleme tamamlanmamış" });

      // Önde kimler var: çevrilmekte olan kitap + benden ÖNCE yüklenmiş
      // bekleyenler (eşit tarihte ad sırası belirler — iki yükleme aynı
      // anda biterse ikisi de beklemeye düşmesin).
      const hasActiveBook = await hasBookInProgress(gh, names);
      const others = names.filter((n) => n.startsWith("queue/") && n !== branch);
      const infos = await Promise.all(others.map((n) => uploadInfo(gh, MAIN_BRANCH, n)));
      const olderWaiting = infos.filter(
        (i) =>
          i.ready &&
          (i.date < mine.date || (i.date === mine.date && i.name < branch))
      ).length;
      const ahead = (hasActiveBook ? 1 : 0) + olderWaiting;

      if (ahead > 0) {
        return res.json({ success: true, queued: true, ahead });
      }

      const dispatchRes = await gh("/actions/workflows/translate.yml/dispatches", {
        method: "POST",
        body: JSON.stringify({ ref: branch }),
      });
      if (!dispatchRes.ok) {
        return res.status(500).json({ error: "Workflow tetiklenemedi" });
      }
      return res.json({ success: true, queued: false });
    }

    // BİRİNCİ AŞAMA (varsayılan): sadece dosya adı gönderilir, dosya
    // İÇERİĞİ YOK — Vercel'in 4.5MB istek sınırına buradan takılma
    // ihtimali yok. Burada:
    //  1) aynı kitap zaten çevriliyor/sırada mı bakılır; kuyruk doluysa reddedilir
    //  2) main'in ucundan queue/<slug> dalı açılır (main'e HİÇ yazılmaz)
    //  3) SADECE bu repoya, SADECE Contents+Actions iznine sahip, ~1 saat
    //     sonra kendiliğinden ölen bir token üretilip tarayıcıya verilir
    //
    // Tarayıcı bu token'la dosyayı GitHub'a DOĞRUDAN yükler (GitHub'ın
    // Contents API sınırı ~50-100MB — Vercel'in 4.5MB'lık sınırına
    // buradan takılmadan). Kalıcı GH_PAT hiçbir zaman tarayıcıya çıkmıyor;
    // çıkan token otomatik kendi kendine geçersizleşiyor ve tek bir
    // repo'yla sınırlı.
    const { filename } = body;
    if (!filename)
      return res.status(400).json({ error: "filename gerekli" });

    const isEpub = filename.endsWith(".epub");
    const isPdf = filename.endsWith(".pdf");
    if (!isEpub && !isPdf)
      return res.status(400).json({ error: "Sadece .epub ve .pdf dosyaları kabul edilir" });
    if (!safeFilename(filename))
      return res.status(400).json({ error: "Dosya adında / \\ olamaz, nokta ile başlayamaz (en çok 200 karakter)" });

    const slug = slugify(filename);
    const queueBranch = `queue/${slug}`;

    const names = await listBranchNames(gh);

    if (names.includes(`book/${slug}`))
      return res.status(409).json({ error: "Bu kitap zaten çevriliyor" });

    // Daha önce çevrilip yayımlanmış bir cilt mi? Onay (overwrite: true) olmadan üstüne yazma.
    if (!body.overwrite) {
      const existing = await existingBookLocations(gh, TOKEN, slug);
      if (existing.length)
        return res.status(409).json({
          code: "exists",
          slug,
          locations: existing,
          error: `"${slug}" zaten çevrilmiş (${existing.join(", ")}). Üzerine yazılsın mı?`,
        });
    }

    const hasActiveBook = await hasBookInProgress(gh, names);
    const otherQueue = names.filter((n) => n.startsWith("queue/") && n !== queueBranch);
    const otherInfos = await Promise.all(otherQueue.map((n) => uploadInfo(gh, MAIN_BRANCH, n)));
    const waitingCount = otherInfos.filter((i) => i.ready).length;

    if (waitingCount >= MAX_QUEUE)
      return res.status(409).json({
        error: `Sıra dolu (en fazla ${MAX_QUEUE} kitap bekleyebilir)`,
      });

    const branchExists = names.includes(queueBranch);
    if (branchExists) {
      const mine = await uploadInfo(gh, MAIN_BRANCH, queueBranch);
      if (mine.ready)
        return res.status(409).json({ error: "Bu kitap zaten sırada" });
      // Dosya yok: daha önceki yarım kalmış bir yüklemenin yetim dalı —
      // yeniden kullanıyoruz, böylece aynı dosyayı tekrar denemek mümkün.
    } else {
      const refRes = await gh(`/git/ref/heads/${MAIN_BRANCH}`);
      if (!refRes.ok) {
        return res.status(500).json({ error: "main dalının referansı alınamadı" });
      }
      const refData = await refRes.json();
      const mainSha = refData.object.sha;

      const createRefRes = await gh("/git/refs", {
        method: "POST",
        body: JSON.stringify({ ref: `refs/heads/${queueBranch}`, sha: mainSha }),
      });
      if (!createRefRes.ok) {
        const err = await createRefRes.json();
        return res.status(500).json({ error: "Kuyruk dalı oluşturulamadı", detail: err.message });
      }
    }

    // Dalı biz açtıysak token üretilemezse geri sileriz; yeniden kullandığımız
    // yetim dala dokunmayız.
    const cleanupBranch = async () => {
      if (!branchExists) {
        await gh(`/git/refs/heads/${queueBranch}`, { method: "DELETE" }).catch(() => {});
      }
    };

    // Kaynak private repodaysa token YALNIZCA oraya ve yalnızca içerik yazma izniyle (eptran'a hiç
    // yazamaz); eski yolda eptran'a, eskisi gibi.
    const uploadRepo = SOURCE_REPO || REPO;
    let uploadToken;
    try {
      uploadToken = await getScopedToken(
        [uploadRepo],
        SOURCE_REPO ? { contents: "write" } : { contents: "write", actions: "write" }
      );
    } catch (e) {
      await cleanupBranch();
      const hint = SOURCE_REPO
        ? ` — uygulamanın ${SOURCE_REPO} reposuna erişimi var mı? (GitHub → Settings → Applications → uygulama → Configure → Repository access)`
        : "";
      return res.status(500).json({ error: `Geçici yükleme token'ı üretilemedi (${e.message})${hint}`, detail: e.message });
    }
    if (!uploadToken) {
      await cleanupBranch();
      return res.status(500).json({
        error: "APP_ID / APP_PRIVATE_KEY Vercel'de tanımlı değil (bkz. .github/workflows/translate.yml'deki aynı secret'lar — aynı değerleri Vercel proje ayarlarına da eklemen gerekiyor)",
      });
    }

    // Token'ı tarayıcıya vermeden önce GitHub'ın GERÇEKTEN kabul ettiğini
    // doğrula: aksi halde sorun (örn. "Bad credentials") ancak tarayıcıdan
    // 33MB'lık dosya yüklenirken, anlaşılması zor bir hata olarak ortaya
    // çıkıyordu. Yetim bir dal yeniden kullanıldıysa da, yeni açıldıysa da
    // `input/` klasörü o dalda vardır (main'den açılıyor).
    // Kaynak reposunda ise reponun kendisine bakılır (boş olabilir, klasör henüz olmayabilir).
    const probe = await fetch(
      SOURCE_REPO
        ? `https://api.github.com/repos/${SOURCE_REPO}`
        : `https://api.github.com/repos/${REPO}/contents/input?ref=${encodeURIComponent(queueBranch)}`,
      { headers: { Authorization: `Bearer ${uploadToken}`, Accept: "application/vnd.github+json" } }
    );
    if (!probe.ok) {
      const detail = await probe.json().catch(() => ({}));
      await cleanupBranch();
      // index.html yalnızca `error` alanını gösterdiği için ayrıntı mesajın içinde.
      const why = `HTTP ${probe.status}: ${detail.message || "?"}, token türü: ${String(uploadToken).slice(0, 4)}…`;
      return res.status(502).json({
        error: `GitHub, üretilen yükleme token'ını reddetti (${why}) — yükleme başlatılmadı`,
        detail: why,
      });
    }

    // Tarayıcı dosyayı `put`'un gösterdiği yere yükler. Kaynak reposunda aynı adla yarım kalmış bir
    // yüklemenin dosyası varsa sha'sı da gider: içerik API'si üstüne yazmak için onu ister.
    let put = { repo: REPO, path: `input/${filename}`, branch: queueBranch };
    if (SOURCE_REPO) {
      put = { repo: SOURCE_REPO, path: `queue/${filename}`, branch: SOURCE_BRANCH };
      const orphan = await findQueuedSource(uploadToken, SOURCE_REPO, SOURCE_BRANCH, filename);
      if (orphan) put.sha = orphan.sha;
    }

    return res.json({
      // repo/branch: kuyruk (eptran queue/<slug>). Eski sayfa `repo`'ya yüklüyordu; kaynak private repodayken
      // token eptran'a yazamadığı için eski sayfa hata verir, dosya public repoya gitmez.
      repo: REPO,
      branch: queueBranch,
      token: uploadToken,
      put,
      queued: hasActiveBook || waitingCount > 0,
      position: waitingCount + 1,
    });
  } catch (err) {
    console.error(err);
    return res.status(500).json({ error: "Sunucu hatası" });
  }
}
