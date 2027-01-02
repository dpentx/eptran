// api/status.js: yükleme sitesinin sıra kartı. Sahte GitHub ile (global fetch).
// Kuyruk dalının adı büyük harf içeriyorsa bekleyenler listesinde küçük harfli karşılığı durur, asıl adı
// "kuyruk" alanındadır (scripts/pending_books.py); kart başlığı ve kapağı yine bulmalı.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const src = fs.readFileSync(new URL("../../../api/status.js", import.meta.url));
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "eptran-status-"));
fs.writeFileSync(path.join(dir, "status.mjs"), src);
const { default: handler } = await import(pathToFileURL(path.join(dir, "status.mjs")).href);

const RAW = "Monogatari_Series_v08_-_NEKOMONOGATARI__WHITE___Vertical___LuCaZ_";
const KEY = RAW.toLowerCase();
const J = (s, b) => new Response(JSON.stringify(b), { status: s, headers: { "content-type": "application/json" } });

function fakeGitHub(pending) {
  return async (url) => {
    const u = new URL(url);
    const p = decodeURIComponent(u.pathname);
    if (u.hostname === "raw.githubusercontent.com") {
      return p.endsWith("/bekleyenler/bekleyenler.json") ? J(200, pending) : J(404, {});
    }
    if (p === "/repos/dpentx/eptran/branches") return J(200, ["main", "book/mono-7", `queue/${RAW}`].map((name) => ({ name })));
    if (p === "/repos/dpentx/eptran/contents/status.json") {
      const st = { status: "running", book: "mono-7", series: "monogatari", library_series: "monogatari" };
      return u.searchParams.get("ref") === "book/mono-7"
        ? J(200, { content: Buffer.from(JSON.stringify(st)).toString("base64") })
        : J(404, {});
    }
    if (p === `/repos/dpentx/eptran/compare/main...queue/${RAW}`)
      return J(200, { ahead_by: 1, commits: [{ commit: { committer: { date: "2027-01-02T10:23:00Z" } } }] });
    throw new Error(`beklenmeyen istek: ${url}`);
  };
}

async function call() {
  const res = { statusCode: 200, status(c) { this.statusCode = c; return this; }, json(b) { this.body = b; return this; } };
  await handler({ method: "GET" }, res);
  return res;
}

test("büyük harfli kuyruk adı bekleyenler listesindeki 'kuyruk' alanıyla eşlenir", async () => {
  Object.assign(process.env, { GH_REPO: "dpentx/eptran", GH_PAT: "pat" });
  globalThis.fetch = fakeGitHub({
    kitaplar: [{ slug: KEY, kuyruk: RAW, durum: "sirada", sira: 1, baslik: "NEKOMONOKATARI WHITE",
                 yazar: "Nisioisin", kapak: `${KEY}/kapak.jpg` }],
  });
  const r = await call();
  assert.equal(r.statusCode, 200, JSON.stringify(r.body));
  const [q] = r.body.queue;
  assert.equal(q.slug, RAW);
  assert.equal(q.title, "NEKOMONOKATARI WHITE");
  assert.equal(q.cover_url, `https://raw.githubusercontent.com/dpentx/eptran-library/bekleyenler/${KEY}/kapak.jpg`);
});

test("listede yoksa başlık boş kalır, büyük harfli ad kapak yolu olarak denenmez", async () => {
  globalThis.fetch = fakeGitHub({ kitaplar: [] });
  const r = await call();
  const [q] = r.body.queue;
  assert.equal(q.title, null);
  assert.equal(q.cover_url, null);
});
