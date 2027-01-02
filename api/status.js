export const config = { maxDuration: 10 };

// Site durumu:
//  - Aktif kitap: HÂLÂ ÇEVRİLEN book/<slug> dalındaki status.json (çeviri
//    veya review bitmemiş). Ara ilerleme main'e hiç yazılmıyor, main'deki
//    status.json sadece EN SON MERGE EDİLEN kitabın durumu — eskiden burada
//    yalnızca o okunduğu için site çeviri sırasında hep eski kitabı
//    gösteriyordu.
//  - Çevirisi+review'u bitmiş kitaplar "aktif" SAYILMAZ; kuyruk onları
//    beklemez. İki aşama: `finishing` (QA/düzeltme/ciltleme sürüyor) ve
//    `awaiting_merge` (PR açık, inceleme bekliyor). Çevrilen kitap ve sıra
//    yoksa bunlardan biri (indirme bağlantılarıyla) gösterilir.
//  - Hiçbiri yoksa: main'deki status.json (son merge edilen kitap).
//  - Sıra: yükleme sırasına göre bekleyen queue/<slug> dalları (dosyası
//    gerçekten yüklenmiş olanlar — yarım kalmış yüklemelerin yetim dalları
//    sayılmaz).
export default async function handler(req, res) {
  if (req.method !== "GET")
    return res.status(405).json({ error: "Method not allowed" });

  const REPO = process.env.GH_REPO;
  const TOKEN = process.env.GH_PAT;
  const MAIN_BRANCH = process.env.GH_BRANCH || "main";

  if (!REPO || !TOKEN)
    return res.status(500).json({ error: "Sunucu yapılandırması eksik" });

  const gh = (path) =>
    fetch(`https://api.github.com/repos/${REPO}${path}`, {
      headers: { Authorization: `token ${TOKEN}` },
    });

  // eptran-library: kapak ve Release bilgisi buradan gelir. Slug kuralı
  // scripts/lib/library_publish.py'deki _slug() ile birebir aynı olmalı.
  const LIB_REPO = process.env.LIBRARY_REPO || "dpentx/eptran-library";
  const libSlug = (v) =>
    String(v || "").trim().toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[-.]+|[-.]+$/g, "") || "kitap";

  // Kapak: çeviri sürerken staging/<slug>, merge sonrası library main'inde
  // <seri>/<cilt>/cover.jpg (bkz. lib/cover.py save_cover). Yoksa arayüz
  // yer tutucu gösterir; burada varlık denetimi yapmıyoruz.
  function coverUrl(st, onBranch) {
    if (!st || !st.book) return null;
    const slug = libSlug(st.book);
    const series = st.library_series || libSlug(st.series || st.book);
    const ref = onBranch ? `staging/${slug}` : "main";
    return `https://raw.githubusercontent.com/${LIB_REPO}/${ref}/${series}/${slug}/cover.jpg`;
  }

  // Sıradaki kitapların kapağı ve başlığı: library'nin `bekleyenler` dalı (scripts/pending_books.py,
  // yüklemeden hemen sonra yazılır). Eskiden kapak ancak çeviri başlayınca çıkıyordu, sırada
  // bekleyenler renkli bir yer tutucuyla görünüyordu. Liste yoksa ya da kitap henüz listede değilse
  // aynı yoldaki kapak denenir; o da yoksa arayüz yer tutucuyu bırakır.
  const PENDING_BASE = `https://raw.githubusercontent.com/${LIB_REPO}/bekleyenler/`;
  async function pendingInfo() {
    try {
      const r = await fetch(PENDING_BASE + "bekleyenler.json");
      if (!r.ok) return {};
      const d = await r.json();
      const out = {};
      for (const k of Array.isArray(d.kitaplar) ? d.kitaplar : []) {
        if (k && typeof k.slug === "string") out[k.slug] = k;
        // Kuyruk dalının adı büyük harf içeriyorsa listede küçük harfli karşılığı durur, asıl adı "kuyruk"ta
        // (scripts/pending_books.py). Sıradaki kitaplar aşağıda dal adıyla aranıyor.
        if (k && typeof k.kuyruk === "string") out[k.kuyruk] = k;
      }
      return out;
    } catch {
      return {};
    }
  }
  const safePath = (p) =>
    typeof p === "string" && /^[a-z0-9][a-z0-9._-]*\/[a-z0-9][a-z0-9._-]*\.jpe?g$/.test(p) ? p : null;

  // Ciltlenmiş epub artık eptran'a değil library Release'ine gidiyor
  // (LIBRARY_SYNC=1). Yayımlanmışsa doğrudan indirme, taslaksa Release sayfası.
  async function libraryRelease(st) {
    if (!st || !st.book) return null;
    try {
      const tag = libSlug(st.book);
      const r = await fetch(`https://api.github.com/repos/${LIB_REPO}/releases?per_page=30`, {
        headers: { Authorization: `token ${TOKEN}` },
      });
      if (!r.ok) return null;
      const rel = (await r.json()).find((x) => x.tag_name === tag);
      if (!rel) return null;
      const asset = (rel.assets || []).find((a) => a.name.endsWith(".epub"));
      return {
        url: rel.html_url,
        draft: !!rel.draft,
        name: asset ? asset.name : null,
        download_url: !rel.draft && asset ? asset.browser_download_url : null,
      };
    } catch {
      return null;
    }
  }

  async function readStatus(ref) {
    const r = await gh(`/contents/status.json?ref=${encodeURIComponent(ref)}`);
    if (!r.ok) return null;
    const data = await r.json();
    try {
      return JSON.parse(Buffer.from(data.content, "base64").toString());
    } catch {
      return null;
    }
  }

  try {
    const branchesRes = await gh("/branches?per_page=100");
    const names = branchesRes.ok ? (await branchesRes.json()).map((b) => b.name) : [];

    const bookInfos = await Promise.all(
      names
        .filter((n) => n.startsWith("book/"))
        .map(async (name) => ({ name, st: await readStatus(name) }))
    );
    // Groq fazı (çeviri + review) bitti mi?
    const groqDone = (b) => b.st && b.st.status === "completed" && b.st.review_status === "completed";
    const inProgress = bookInfos.find((b) => !groqDone(b)) || null;
    const finishing = bookInfos.filter((b) => groqDone(b) && b.st.convert_status !== "completed");
    const awaiting = bookInfos.filter((b) => groqDone(b) && b.st.convert_status === "completed");
    const activeBranch = inProgress ? inProgress.name : null;

    const pendingPromise = names.some((n) => n.startsWith("queue/")) ? pendingInfo() : Promise.resolve({});
    const queueInfos = await Promise.all(
      names
        .filter((n) => n.startsWith("queue/"))
        .map(async (name) => {
          const r = await gh(`/compare/${MAIN_BRANCH}...${name}`);
          if (!r.ok) return null;
          const d = await r.json();
          if (!(d.ahead_by > 0)) return null;
          return {
            branch: name,
            slug: name.slice("queue/".length),
            queued_at: d.commits?.[0]?.commit?.committer?.date || "",
          };
        })
    );
    const queue = queueInfos
      .filter(Boolean)
      .sort((a, b) =>
        a.queued_at === b.queued_at
          ? a.slug.localeCompare(b.slug)
          : a.queued_at < b.queued_at
          ? -1
          : 1
      )
      .map((q, i) => ({ ...q, position: i + 1 }));
    if (queue.length > 0) {
      const pending = await pendingPromise;
      for (const q of queue) {
        const info = pending[q.slug] || {};
        const kapak = safePath(info.kapak) || (/^[a-z0-9][a-z0-9._-]*$/.test(q.slug) ? `${q.slug}/kapak.jpg` : null);
        q.title = typeof info.baslik === "string" && info.baslik !== q.slug ? info.baslik : null;
        q.author = typeof info.yazar === "string" ? info.yazar : null;
        q.cover_url = kapak ? PENDING_BASE + kapak : null;
      }
    }

    let status;
    let displayBranch = null;
    if (inProgress) {
      // Dal yeni açıldıysa status.json henüz olmayabilir.
      status =
        inProgress.st ||
        { status: "running", book: inProgress.name.slice("book/".length) };
      displayBranch = inProgress.name;
    } else if (queue.length > 0) {
      // Aktif kitap yok ama sırada bekleyen var: biri anında başlayacak,
      // main'deki eski (tamamlanmış) kitabı göstermek karışıklık yaratır.
      status = { status: "idle" };
    } else if (finishing.length > 0) {
      status = finishing[0].st;
      displayBranch = finishing[0].name;
    } else if (awaiting.length > 0) {
      status = awaiting[0].st;
      displayBranch = awaiting[0].name;
    } else {
      status = (await readStatus(MAIN_BRANCH)) || { status: "idle" };
    }

    let outputFiles = [];
    let epubFile = null;

    if (status.status === "completed" && status.book) {
      const ref = displayBranch || MAIN_BRANCH;
      const outputRes = await gh(
        `/contents/output/${status.book}?ref=${encodeURIComponent(ref)}`
      );
      if (outputRes.ok) {
        const files = await outputRes.json();

        // txt files
        outputFiles = files
          .filter((f) => f.name.endsWith(".txt"))
          .map((f) => ({ name: f.name, download_url: f.download_url }));

        // epub output (built by convert.py)
        const epubEntry = files.find((f) => f.name.endsWith("_tr.epub"));
        if (epubEntry) {
          epubFile = { name: epubEntry.name, download_url: epubEntry.download_url };
        }
      }
    }

    const shown = status.book && status.status !== "idle";
    const cover_url = shown ? coverUrl(status, !!displayBranch) : null;
    // Release yalnızca ciltleme bitince gösterilir; yoksa aynı slug'lı eski bir
    // (taslak) Release yeni çevirinin epub'ıymış gibi görünür.
    const library_release =
      shown && status.status === "completed" && status.convert_status === "completed" && !epubFile
        ? await libraryRelease(status)
        : null;

    return res.json({
      ...status,
      outputFiles,
      epubFile,
      cover_url,
      library_release,
      queue,
      active_branch: activeBranch,
      finishing: finishing.map((b) => b.name.slice("book/".length)),
      awaiting_merge: awaiting.map((b) => b.name.slice("book/".length)),
    });
  } catch (err) {
    console.error(err);
    return res.status(500).json({ error: "Sunucu hatası" });
  }
}
