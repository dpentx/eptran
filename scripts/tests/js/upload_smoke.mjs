// api/upload.js'in start aşamasını GERÇEK GitHub ile dener (source-migrate.yml çalıştırır; birim testi değil).
// Kaynaklar private repodayken (EPTRAN_SOURCE_REPO) yüklemenin ilk yarısı:
//   1) start: kuyruk dalı eptran'da açılır, tarayıcıya yalnızca kaynak reposuna yazabilen token ve `put` döner,
//   2) tarayıcının yaptığı PUT aynı token'la kaynak reposuna yapılır,
//   3) aynı token'ın eptran'a YAZAMADIĞI doğrulanır (dosya public repoya gidemesin),
//   4) her şey geri alınır: deneme dosyası ve kuyruk dalı silinir.
// finalize'a gidilmez: işaret dosyası pending-books'u, boş sistemde translate.yml'i tetiklerdi.
// Ortam: GH_REPO, GH_PAT (eptran'a yazabilen token), APP_ID, APP_PRIVATE_KEY, EPTRAN_SOURCE_REPO, RUN_ID.
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const src = fs.readFileSync(new URL("../../../api/upload.js", import.meta.url));
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "eptran-upload-"));
fs.writeFileSync(path.join(dir, "upload.mjs"), src);
const { default: handler } = await import(pathToFileURL(path.join(dir, "upload.mjs")).href);

const repo = process.env.GH_REPO;
const sourceRepo = process.env.EPTRAN_SOURCE_REPO;
const pat = process.env.GH_PAT;
process.env.UPLOAD_SECRET = crypto.randomBytes(24).toString("hex");
const filename = `_erisim-denemesi-${process.env.RUN_ID || Date.now()}.epub`;
const branch = `queue/${filename.replace(/\.epub$/, "")}`;

const api = (url, token, opts = {}) =>
  fetch(`https://api.github.com${url}`, {
    ...opts,
    headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", ...(opts.headers || {}) },
  });

function fail(msg) {
  console.error(`HATA: ${msg}`);
  process.exitCode = 1;
}

let uploadToken;
let put;
try {
  const res = {
    statusCode: 200,
    status(c) { this.statusCode = c; return this; },
    json(b) { this.body = b; return this; },
  };
  await handler({ method: "POST", body: { secret: process.env.UPLOAD_SECRET, filename } }, res);
  if (res.statusCode !== 200) throw new Error(`start ${res.statusCode}: ${JSON.stringify(res.body)}`);
  ({ token: uploadToken, put } = res.body);
  if (res.body.branch !== branch) throw new Error(`beklenmeyen dal ${res.body.branch}`);
  if (!put || put.repo !== sourceRepo || put.path !== `queue/${filename}`)
    throw new Error(`put kaynak reposunu göstermiyor: ${JSON.stringify(put)}`);
  console.log(`start tamam: dal ${branch}, yükleme ${put.repo}:${put.path} (${put.branch})`);

  const body = JSON.stringify({
    message: `kontrol: ${filename}`,
    content: Buffer.from("eptran-source yukleme denemesi\n").toString("base64"),
    branch: put.branch,
  });
  const ok = await api(`/repos/${put.repo}/contents/${put.path}`, uploadToken, { method: "PUT", body });
  if (!ok.ok) throw new Error(`tarayıcının PUT'u reddedildi: HTTP ${ok.status}`);
  console.log("kaynak reposuna yükleme tamam");

  const leak = await api(`/repos/${repo}/contents/input/${filename}`, uploadToken, {
    method: "PUT",
    body: JSON.stringify({ message: "olmamalı", content: "eA==", branch }),
  });
  if (leak.ok) fail(`yükleme token'ı eptran'a yazabildi (HTTP ${leak.status})`);
  else console.log(`token eptran'a yazamıyor (HTTP ${leak.status}) — beklenen`);
} catch (e) {
  fail(e.message);
} finally {
  // Geri al: kaynak reposundaki deneme dosyası ve kuyruk dalı.
  if (uploadToken && put) {
    const meta = await api(`/repos/${put.repo}/contents/${put.path}?ref=${put.branch}`, uploadToken);
    if (meta.ok) {
      const { sha } = await meta.json();
      const del = await api(`/repos/${put.repo}/contents/${put.path}`, uploadToken, {
        method: "DELETE",
        body: JSON.stringify({ message: `kontrol: ${filename} silindi`, sha, branch: put.branch }),
      });
      if (!del.ok) fail(`deneme dosyası silinemedi: HTTP ${del.status}`);
    }
  }
  const delBranch = await api(`/repos/${repo}/git/refs/heads/${branch}`, pat, { method: "DELETE" });
  if (delBranch.ok || delBranch.status === 422 || delBranch.status === 404) console.log("geri alındı");
  else fail(`kuyruk dalı silinemedi: HTTP ${delBranch.status}`);
}
