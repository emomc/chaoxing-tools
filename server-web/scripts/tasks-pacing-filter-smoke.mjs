import assert from "node:assert/strict";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright-core");
const staticDir = fileURLToPath(new URL("../internal/server/static/", import.meta.url));
const output = path.resolve(process.argv[2] || "tasks-pacing-filter-check");
await fs.mkdir(output, { recursive: true });

const NOW = Math.floor(Date.now() / 1000);
function job(id, status, label, progress, createdOffset) {
  return {
    id, account_id: "acc-" + id, label, status, course_ids: ["101"],
    options: { videos_only: true, submit: false, preview: false, human_pacing: true },
    progress, created_at: NOW - createdOffset, updated_at: NOW - createdOffset + 5,
    started_at: status === "running" ? NOW - createdOffset : null,
    finished_at: status === "succeeded" ? NOW - 60 : null, archived_at: null,
    worker_pid: status === "running" ? 4242 : null, error_code: "", outcome: "",
  };
}

const jobs = [
  job("job-brushing", "running", "18100000001",
    { phase: "video", course: "军事理论（同济大学版）", chapter: "4.2 中国武装力量构成",
      name: "4.2.1.mp4", position: 120, duration: 600, completed: 3, total: 12 }, 600),
  job("job-lunch", "running", "18200000002",
    { phase: "pacing", course: "国韵华章：中华传统戏曲鉴赏", chapter: "1.15 牢记中国国防耻辱【上】",
      name: "午饭时间，模拟休息，约 50 分钟", pacing_kind: "window", pacing_minutes: 50,
      pacing_until: NOW + 3000, completed: 5, total: 12 }, 900),
  job("job-jitter", "running", "18300000003",
    { phase: "pacing", course: "大学生心理健康教育", chapter: "2.1 情绪管理",
      name: "开始前的准备，约 18 秒", pacing_kind: "start", pacing_minutes: 0.3,
      pacing_until: NOW + 18, completed: 1, total: 9 }, 300),
  job("job-paused", "paused", "18400000004",
    { phase: "chapter", course: "大学生心理健康教育", chapter: "3.2 压力应对" }, 1200),
];

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    const send = (status, data) => {
      res.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(data));
    };
    for await (const _ of req) { /* drain */ }
    if (url.pathname === "/api/session") {
      return send(200, { user: { id: "owner", username: "owner", role: "owner", credits: 0 } });
    }
    if (url.pathname === "/api/health") return send(200, { status: "ok", storage: { engine: "sqlite" } });
    if (url.pathname === "/api/items") return send(200, { items: [] });
    if (url.pathname === "/api/ai-windows") return send(200, { windows: [] });
    if (url.pathname === "/api/backend") return send(200, { configured: true, url: "http://127.0.0.1:3100" });
    const api = url.pathname.replace(/^\/api\/backend/, "");
    if (api === "/health") {
      return send(200, {
        status: "ok", max_workers: 30, jobs: { running: 3, queued: 0 }, answers: {},
        storage: { engine: "sqlite" }, ai_channel: "api", ai_api_configured: true,
        ai_api_model: "text-model", ai_api_vision_model: "", ai_api_protocol: "responses",
        ai_api_source: "console", ai_workers_alive: 1, ai_workers: 1,
      });
    }
    if (api === "/accounts") return send(200, { accounts: [] });
    if (api === "/jobs") return send(200, { jobs });
    if (api === "/resources") return send(200, { status: "partial", platform: "linux" });
    if (api === "/question-bank/stats") return send(200, { entries: 0, courses: [], storage: {} });
    if (url.pathname === "/favicon.ico") { res.writeHead(204); res.end(); return; }
    assert.ok(!url.pathname.startsWith("/api/"), `Unexpected API: ${url.pathname}`);
    const name = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
    const content = await fs.readFile(path.join(staticDir, name));
    const types = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
      ".css": "text/css; charset=utf-8", ".png": "image/png" };
    res.writeHead(200, { "Content-Type": types[path.extname(name)] || "application/octet-stream" });
    res.end(content);
  } catch (error) {
    res.writeHead(500, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: error.message }));
  }
});
server.listen(0, "127.0.0.1");
await new Promise((resolve) => server.once("listening", resolve));
const origin = `http://127.0.0.1:${server.address().port}`;

const browser = await chromium.launch({
  headless: true,
  ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
    ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}),
});
const results = [];
try {
  for (const viewport of [{ width: 1440, height: 1100 }, { width: 390, height: 844 }]) {
    const context = await browser.newContext({ viewport });
    await context.route("**/*", (route) => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(origin, { waitUntil: "networkidle" });
    await page.waitForFunction(() => typeof backendConnected !== "undefined" && backendConnected);
    await page.evaluate(() => consoleSelectView("tasks"));
    await page.waitForFunction(() => document.querySelectorAll("#jobs > li").length === 4);

    const ids = () => page.evaluate(
      () => [...document.querySelectorAll("#jobs > li")].map((node) => node.getAttribute("data-job-id")));

    await page.locator("#filter-active").click();
    assert.deepEqual(await ids(), ["job-brushing"]);
    await page.locator("#filter-pacing").click();
    assert.deepEqual(await ids(), ["job-jitter", "job-lunch"]);
    assert.equal(await page.locator("#filter-pacing").getAttribute("aria-pressed"), "true");
    const visibleRows = await page.evaluate(() => [...document.querySelectorAll("#jobs > li")]
      .map((item) => [item.getAttribute("data-job-id"), [...item.querySelectorAll(".job-detail")]
        .filter((row) => !row.hidden).map((row) => row.textContent)]));
    const rowsFor = (id) => visibleRows.find(([jobId]) => jobId === id)[1];
    assert.ok(rowsFor("job-lunch").some((row) => row.includes("拟人节奏等待中 · 午饭时间，模拟休息，约 50 分钟")),
      `pacing reason must be visible: ${JSON.stringify(rowsFor("job-lunch"))}`);
    assert.ok(rowsFor("job-jitter").some((row) => row.includes("开始前的准备，约 18 秒")));
    assert.equal(await page.locator("#count").textContent(), "2 / 4 个任务");

    await page.locator("#filter-all").click();
    assert.equal(await page.locator("#jobs > li").count(), 4);
    await page.locator("#filter-pacing").click();

    const layout = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth > innerWidth + 1,
      clipped: [...document.querySelectorAll("#jobs > li *")]
        .filter((node) => node.getClientRects().length && node.children.length === 0)
        .filter((node) => {
          const rect = node.getBoundingClientRect();
          return rect.left < -1 || rect.right > innerWidth + 1;
        }).length,
    }));
    assert.deepEqual(layout, { overflow: false, clipped: 0 });
    await page.screenshot({
      path: path.join(output, `tasks-pacing-${viewport.width}.png`), fullPage: true,
    });
    assert.deepEqual(errors, []);
    results.push(viewport.width);
    await context.close();
  }
  console.log(JSON.stringify({ ok: true, viewports: results, output }));
} finally {
  await browser.close();
  server.close();
}
