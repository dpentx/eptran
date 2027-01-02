// api/upload.js için uçtan uca testler: sahte GitHub (global fetch) ile start ve finalize.
// Çalıştırma: node --test scripts/tests/js/upload_api_test.mjs  (CI'da tests/test_upload_api.py çağırır).
// Kaynak dosyalar private repodayken (EPTRAN_SOURCE_REPO) epub public repoya hiç girmemeli: tarayıcının token'ı
// yalnızca kaynak reposuna yazabilir, kuyruk dalına yalnızca küçük bir işaret dosyası yazılır.
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

// upload.js ESM sözdizimli ama yanında "type": "module" yok; Node sürümünden bağımsız yüklensin diye .mjs kopyası.
const src = fs.readFileSync(new URL("../../../api/upload.js", import.meta.url));
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "eptran-upload-"));
fs.writeFileSync(path.join(dir, "upload.mjs"), src);
const mod = await import(pathToFileURL(path.join(dir, "upload.mjs")).href);
const handler = mod.default;

const { privateKey } = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
const PEM = privateKey.export({ type: "pkcs1", format: "pem" });

class FakeGitHub {
  constructor() {
    this.branches = { main: { ahead: 0 } };
    this.sourceFiles = {}; // eptran-source: yol -> {sha, size}
    this.eptranFiles = {}; // eptran: "dal:yol" -> içerik (yazılan işaretler)
    this.installed = new Set(["eptran", "eptran-library", "eptran-source"]);
    this.tokens = {}; // token -> {repos, permissions}
    this.log = [];
    this.n = 0;
  }

  json(status, body) {
    return new Response(body === undefined ? null : JSON.stringify(body), {
      status, headers: { "content-type": "application/json" },
    });
  }

  auth(init) {
    const h = (init && init.headers) || {};
    const v = h.Authorization || h.authorization || "";
    return v.replace(/^(token|Bearer) /, "");
  }

  // Kurulum token'ı bu repoya açık mı (GH_PAT her şeye açık sayılır).
  can(init, repo) {
    const t = this.auth(init);
    if (t === "pat") return repo !== "eptran-source";
    return !!(this.tokens[t] && this.tokens[t].repos.includes(repo));
  }

  async fetch(url, init = {}) {
    const method = (init.method || "GET").toUpperCase();
    const u = new URL(url);
    const p = decodeURIComponent(u.pathname);
    this.log.push(`${method} ${p}`);
    const body = init.body ? JSON.parse(init.body) : undefined;

    if (p === "/app/installations") return this.json(200, [{ id: 7 }]);
    if (p === "/app/installations/7/access_tokens" && method === "POST") {
      if (!body.repositories.every((r) => this.installed.has(r)))
        return this.json(422, { message: "There is at least one repository that does not exist or is not accessible to the parent installation." });
      const token = `ghs_${++this.n}`;
      this.tokens[token] = { repos: body.repositories, permissions: body.permissions };
      return this.json(201, { token });
    }

    let m;
    if ((m = p.match(/^\/repos\/dpentx\/([^/]+)(\/.*)?$/))) {
      const repo = m[1];
      const rest = m[2] || "";
      if (!this.can(init, repo)) return this.json(404, { message: "Not Found" });
      if (repo === "eptran-source") return this.source(method, rest, u, body);
      if (repo === "eptran-library") return this.json(200, { tree: [] });
      return this.eptran(method, rest, u, body);
    }
    throw new Error(`beklenmeyen istek: ${method} ${url}`);
  }

  source(method, rest, u, body) {
    if (rest === "") return this.json(200, { full_name: "dpentx/eptran-source", private: true });
    if (rest === "/contents/queue" && method === "GET") {
      const items = Object.entries(this.sourceFiles)
        .filter(([k]) => k.startsWith("queue/"))
        .map(([k, v]) => ({ type: "file", name: k.slice(6), path: k, sha: v.sha, size: v.size }));
      return items.length ? this.json(200, items) : this.json(404, { message: "Not Found" });
    }
    throw new Error(`beklenmeyen kaynak isteği: ${method} ${rest}`);
  }

  eptran(method, rest, u, body) {
    if (rest === "/branches") return this.json(200, Object.keys(this.branches).map((name) => ({ name })));
    let m;
    if ((m = rest.match(/^\/compare\/main\.\.\.(.+)$/))) {
      const b = this.branches[m[1]];
      if (!b) return this.json(404, {});
      return this.json(200, { ahead_by: b.ahead, commits: b.ahead ? [{ commit: { committer: { date: b.date } } }] : [] });
    }
    if (rest.startsWith("/contents/output/")) return this.json(404, {});
    if (rest === "/git/ref/heads/main") return this.json(200, { object: { sha: "mainsha" } });
    if (rest === "/git/refs" && method === "POST") {
      this.branches[body.ref.replace("refs/heads/", "")] = { ahead: 0 };
      return this.json(201, {});
    }
    if ((m = rest.match(/^\/git\/refs\/heads\/(.+)$/)) && method === "DELETE") {
      delete this.branches[m[1]];
      return this.json(204);
    }
    if (rest === "/contents/input" && method === "GET") return this.json(200, []);
    if ((m = rest.match(/^\/contents\/(input\/.+)$/)) && method === "PUT") {
      const key = `${body.branch}:${m[1]}`;
      if (this.eptranFiles[key] && !body.sha) return this.json(422, { message: "sha wasn't supplied" });
      this.eptranFiles[key] = Buffer.from(body.content, "base64").toString();
      this.branches[body.branch].ahead += 1;
      this.branches[body.branch].date = "2027-01-02T10:00:00Z";
      return this.json(201, {});
    }
    if (rest === "/actions/workflows/translate.yml/dispatches" && method === "POST") {
      this.dispatched = body.ref;
      return this.json(204);
    }
    throw new Error(`beklenmeyen eptran isteği: ${method} ${rest}`);
  }
}

let gh;
beforeEach(() => {
  gh = new FakeGitHub();
  globalThis.fetch = (url, init) => gh.fetch(url, init);
  Object.assign(process.env, {
    GH_REPO: "dpentx/eptran", GH_PAT: "pat", UPLOAD_SECRET: "s3cret",
    APP_ID: "123", APP_PRIVATE_KEY: PEM, UPLOAD_FINALIZE_DELAY_MS: "0",
  });
  delete process.env.EPTRAN_SOURCE_REPO;
});

async function call(body) {
  const res = {
    statusCode: 200,
    status(c) { this.statusCode = c; return this; },
    json(b) { this.body = b; return this; },
  };
  await handler({ method: "POST", body: { secret: "s3cret", ...body } }, res);
  return res;
}

test("eski yol: dosya eptran'ın kuyruk dalına, token eptran'a", async () => {
  const r = await call({ filename: "knh-17.epub" });
  assert.equal(r.statusCode, 200, JSON.stringify(r.body));
  assert.deepEqual(r.body.put, { repo: "dpentx/eptran", path: "input/knh-17.epub", branch: "queue/knh-17" });
  assert.deepEqual(gh.tokens[r.body.token].repos, ["eptran"]);
});

test("kaynak private repoda: token yalnızca oraya, dosya queue/<ad>", async () => {
  process.env.EPTRAN_SOURCE_REPO = "dpentx/eptran-source";
  const r = await call({ filename: "knh-17.epub" });
  assert.equal(r.statusCode, 200, JSON.stringify(r.body));
  assert.deepEqual(r.body.put, { repo: "dpentx/eptran-source", path: "queue/knh-17.epub", branch: "main" });
  assert.deepEqual(gh.tokens[r.body.token], { repos: ["eptran-source"], permissions: { contents: "write" } });
  assert.ok(gh.branches["queue/knh-17"], "kuyruk dalı yine eptran'da açılır");
});

test("yarım kalmış yüklemenin dosyası varsa sha'sı döner (üstüne yazılabilsin)", async () => {
  process.env.EPTRAN_SOURCE_REPO = "dpentx/eptran-source";
  gh.sourceFiles["queue/knh-17.epub"] = { sha: "eski", size: 5 };
  const r = await call({ filename: "knh-17.epub" });
  assert.equal(r.body.put.sha, "eski");
});

test("uygulamanın kaynak reposuna erişimi yoksa açık hata, dal geri silinir", async () => {
  process.env.EPTRAN_SOURCE_REPO = "dpentx/eptran-source";
  gh.installed.delete("eptran-source");
  const r = await call({ filename: "knh-17.epub" });
  assert.equal(r.statusCode, 500);
  assert.match(r.body.error, /Repository access/);
  assert.match(r.body.error, /not accessible/);
  assert.equal(gh.branches["queue/knh-17"], undefined);
});

test("finalize: dosya kaynak reposundaysa işaret yazılır ve çeviri başlar", async () => {
  process.env.EPTRAN_SOURCE_REPO = "dpentx/eptran-source";
  gh.branches["queue/knh-17"] = { ahead: 0 };
  gh.sourceFiles["queue/knh-17.epub"] = { sha: "abc123", size: 25000000 };
  const r = await call({ action: "finalize", branch: "queue/knh-17", filename: "knh-17.epub" });
  assert.equal(r.statusCode, 200, JSON.stringify(r.body));
  assert.deepEqual(r.body, { success: true, queued: false });
  const pointer = JSON.parse(gh.eptranFiles["queue/knh-17:input/knh-17.epub.kaynak.json"]);
  assert.deepEqual(pointer, { repo: "dpentx/eptran-source", path: "queue/knh-17.epub", boyut: 25000000, sha: "abc123" });
  assert.equal(gh.dispatched, "queue/knh-17");
  assert.deepEqual(Object.keys(gh.eptranFiles), ["queue/knh-17:input/knh-17.epub.kaynak.json"], "eptran'a epub yazılmaz");
});

test("finalize: dosya kaynak reposunda yoksa işaret yok, çeviri başlamaz", async () => {
  process.env.EPTRAN_SOURCE_REPO = "dpentx/eptran-source";
  gh.branches["queue/knh-17"] = { ahead: 0 };
  const r = await call({ action: "finalize", branch: "queue/knh-17", filename: "knh-17.epub" });
  assert.equal(r.statusCode, 409);
  assert.deepEqual(gh.eptranFiles, {});
  assert.equal(gh.dispatched, undefined);
});

test("finalize: ad dala ait değilse ya da yol içeriyorsa reddedilir", async () => {
  process.env.EPTRAN_SOURCE_REPO = "dpentx/eptran-source";
  gh.branches["queue/knh-17"] = { ahead: 0 };
  for (const filename of ["knh-18.epub", "../knh-17.epub", undefined, ".knh-17.epub"]) {
    const r = await call({ action: "finalize", branch: "queue/knh-17", filename });
    assert.equal(r.statusCode, 400, String(filename));
  }
  assert.deepEqual(gh.eptranFiles, {});
});

test("finalize: işaret zaten yazılmışsa yeniden bağlanmaz, sıraya girer", async () => {
  process.env.EPTRAN_SOURCE_REPO = "dpentx/eptran-source";
  gh.branches["queue/knh-17"] = { ahead: 1, date: "2027-01-02T10:00:00Z" };
  gh.branches["queue/knh-16"] = { ahead: 1, date: "2027-01-02T09:00:00Z" };
  const r = await call({ action: "finalize", branch: "queue/knh-17", filename: "knh-17.epub" });
  assert.deepEqual(r.body, { success: true, queued: true, ahead: 1 });
  assert.ok(!gh.log.some((l) => l.includes("access_tokens")), "token üretilmez");
});

test("eski yolda finalize dosya adı olmadan da çalışır", async () => {
  gh.branches["queue/knh-17"] = { ahead: 1, date: "2027-01-02T10:00:00Z" };
  const r = await call({ action: "finalize", branch: "queue/knh-17" });
  assert.deepEqual(r.body, { success: true, queued: false });
});

test("güvensiz dosya adı start'ta reddedilir", async () => {
  for (const filename of ["a/b.epub", "a\\b.epub", ".gizli.epub", "x".repeat(200) + ".epub"]) {
    const r = await call({ filename });
    assert.equal(r.statusCode, 400, filename);
  }
  assert.deepEqual(Object.keys(gh.branches), ["main"]);
  assert.equal(mod.safeFilename("Kusuriya no Hitorigoto 17.epub"), true);
});

test("şifre yanlışsa hiçbir şey yapılmaz", async () => {
  const res = { status(c) { this.statusCode = c; return this; }, json(b) { this.body = b; return this; } };
  await handler({ method: "POST", body: { secret: "yanlis", filename: "knh-17.epub" } }, res);
  assert.equal(res.statusCode, 401);
  assert.deepEqual(gh.log, []);
});
