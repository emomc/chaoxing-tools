import assert from "node:assert/strict";
import { X509Certificate, createHash } from "node:crypto";
import fs from "node:fs/promises";
import https from "node:https";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright-core");
const sharp = require(process.env.SHARP_MODULE || "sharp");
const state = path.resolve(process.argv[2] || "../.remote-deploy");
const output = path.join(state, "ai-windows-live-check");
await fs.mkdir(output, { recursive: true });
const metadata = JSON.parse(await fs.readFile(path.join(state, "public-gateway.json"), "utf8"));
const base = new URL(metadata.url);
const certificate = await fs.readFile(path.join(state, "server.crt"), "utf8");
const parsed = new X509Certificate(certificate);
assert.equal(parsed.fingerprint256.replaceAll(":", "").toLowerCase(), metadata.certificate_sha256);
const spki = createHash("sha256").update(parsed.publicKey.export({ type: "spki", format: "der" })).digest("base64");
const login = Object.fromEntries((await fs.readFile(path.join(state, "web-login.txt"), "utf8"))
  .trim().split(/\r?\n/).map((line) => {
    const index = line.indexOf(": ");
    assert.ok(index > 0);
    return [line.slice(0, index), line.slice(index + 2)];
  }));
const authorization = "Basic " + Buffer.from(`${login.Username}:${login.Password}`).toString("base64");
function get(endpoint, authenticated = true) {
  return new Promise((resolve, reject) => {
    const request = https.get(new URL(endpoint, base), {
      ca: certificate, rejectUnauthorized: true, timeout: 20000,
      headers: authenticated ? { Authorization: authorization } : {},
    }, (response) => {
      const chunks = [];
      response.on("data", (chunk) => chunks.push(chunk));
      response.on("end", () => resolve({ code: response.statusCode, headers: response.headers,
        body: Buffer.concat(chunks) }));
      response.on("error", () => reject(new Error("Display response interrupted")));
    });
    request.on("timeout", () => request.destroy(new Error("Read-only display request timed out")));
    request.on("error", () => reject(new Error("Read-only display request failed")));
  });
}
async function getJSON(endpoint) {
  const response = await get(endpoint);
  assert.equal(response.code, 200, `GET ${endpoint} failed`);
  return JSON.parse(response.body);
}
const before = await getJSON("/api/backend/jobs");
const status = await getJSON("/api/ai-windows");
assert.deepEqual(status.windows.map((window) => window.id), ["deepseek", "doubao"]);
assert.ok(status.windows.every((window) => window.available));
assert.equal((await get("/api/ai-windows", false)).code, 401, "Public windows require main-site authentication");
const captured = [];
for (const id of ["deepseek", "doubao"]) {
  const response = await get(`/api/ai-windows/${id}/frame`);
  assert.equal(response.code, 200);
  assert.equal(response.headers["content-type"], "image/jpeg");
  assert.match(response.headers["cache-control"], /no-store/);
  const pixels = await sharp(response.body).stats();
  assert.ok(pixels.channels.some((channel) => channel.stdev > 15), `${id} frame is blank`);
  const image = await sharp(response.body).metadata();
  assert.ok(image.width >= 600 && image.height >= 400);
  const digest = createHash("sha256").update(response.body).digest("hex");
  captured.push({ id, digest, width: image.width, height: image.height });
  await fs.writeFile(path.join(output, `${id}.jpg`), response.body);
}
assert.notEqual(captured[0].digest, captured[1].digest, "The providers must not share a desktop screenshot");
const browser = await chromium.launch({
  headless: true,
  ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}),
  args: [`--ignore-certificate-errors-spki-list=${spki}`],
});
const results = [];
const mutations = [];
try {
  for (const viewport of [{ width: 1440, height: 1100 }, { width: 768, height: 1024 },
    { width: 390, height: 844 }, { width: 320, height: 740 }]) {
    const context = await browser.newContext({ viewport });
    await context.route("**/*", (route) => {
      const request = route.request();
      if (new URL(request.url()).origin !== base.origin) return route.abort();
      if (!["GET", "HEAD"].includes(request.method())) {
        mutations.push({ method: request.method(), path: new URL(request.url()).pathname });
        return route.abort();
      }
      return route.continue({ headers: { ...request.headers(), authorization } });
    });
    const page = await context.newPage();
    const errors = [];
    let navigations = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("framenavigated", (frame) => { if (frame === page.mainFrame()) navigations++; });
    await page.goto(base.href, { waitUntil: "domcontentloaded" });
    await page.evaluate(() => consoleSelectView("ai-windows"));
    await page.waitForFunction(() => ["deepseek", "doubao"].every((id) => {
      const image = document.querySelector(`#ai-${id}-frame`);
      return !image.hidden && image.naturalWidth > 0
        && document.querySelector(`#ai-${id}-state`).dataset.state === "online";
    }), null, { timeout: 60000 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1), false);
    await page.screenshot({ path: path.join(output, `live-${viewport.width}.png`), fullPage: true });
    const image = await sharp(path.join(output, `live-${viewport.width}.png`)).stats();
    assert.ok(image.channels.some((channel) => channel.stdev > 20));
    assert.equal(navigations, 1);
    assert.deepEqual(errors, []);
    results.push({ ...viewport, bothFramesVisible: true, horizontalOverflow: false, pageErrors: 0 });
    await context.close();
  }
  const after = await getJSON("/api/backend/jobs");
  const previouslyPaused = before.jobs.filter((job) => job.status === "paused");
  assert.ok(previouslyPaused.every((job) => after.jobs.find((item) => item.id === job.id)?.status === "paused"));
  assert.deepEqual(mutations, []);
  const report = { results, frames: captured, productionMutations: 0,
    pausedJobsPreserved: previouslyPaused.length, output };
  await fs.writeFile(path.join(output, "result.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
} finally {
  await browser.close();
}
