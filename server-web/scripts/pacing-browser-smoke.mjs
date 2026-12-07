import assert from "node:assert/strict";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright-core");
const staticDir = fileURLToPath(new URL("../internal/server/static/", import.meta.url));
const output = path.resolve(process.argv[2] || "pacing-ui-check");
await fs.mkdir(output, { recursive: true });

const NOW = Math.floor(Date.now() / 1000);
const pacing = {
  clock: { now: NOW, time: "12:10", date: "2026-10-22", minute_of_day: 730, timezone: "Asia/Shanghai" },
  config: {
    enabled: true, timezone: "Asia/Shanghai", exit_on_long_pause: true, exit_after: 300,
    exit_kinds: ["group", "window"], session_hooks: true,
  },
  windows: [
    {
      name: "lunch", label: "午饭", start: "11:40", end: "13:00", start_minute: 700,
      end_minute: 780, wraps: false, chance: 0.7, cap_minutes: 60, active: true, starts_in_minutes: 0,
    },
    {
      name: "dinner", label: "晚饭", start: "17:30", end: "19:00", start_minute: 1050,
      end_minute: 1140, wraps: false, chance: 0.7, cap_minutes: 60, active: false, starts_in_minutes: 320,
    },
    {
      name: "night", label: "夜间休息", start: "23:30", end: "07:00", start_minute: 1410,
      end_minute: 420, wraps: true, chance: 1, cap_minutes: 90, active: false, starts_in_minutes: 680,
    },
  ],
  gaps: {
    answer: [1, 15], job: [2, 18], chapter: [8, 45], micro: [60, 300],
    course: [120, 600], group: [600, 1800], start: [10, 120],
  },
  labels: {
    windows: { lunch: "午饭", dinner: "晚饭", night: "夜间休息" },
    gaps: {
      answer: "看题思考", job: "切换任务点", chapter: "翻到下一节", micro: "离开一下",
      course: "换一门课", group: "这组刷完了歇一会", start: "开始学习",
    },
  },
  group_size: [2, 3],
  micro_break_chance: 0.05,
};
const resting = [
  {
    id: "a".repeat(32), account_id: "acc-1", account: "18100000001", masked: "181***01",
    course: "军事理论（同济大学版）", chapter: "4.2 中国武装力量构成",
    reason: "午饭时间，模拟休息，约 1 小时（已按上限截断）", kind: "window",
    until: NOW + 2400, minutes: 60, updated_at: NOW,
  },
  {
    id: "b".repeat(32), account_id: "acc-2", account: "18200000002", masked: "182***02",
    course: "国韵华章：中华传统戏曲鉴赏", chapter: "1.15 牢记中国国防耻辱【上】",
    reason: "这组刷完了，歇一会，约 22 分钟", kind: "group", until: NOW + 1320, minutes: 22,
    updated_at: NOW,
  },
];

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    const send = (status, data) => {
      res.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(data));
    };
    let raw = "";
    for await (const chunk of req) raw += chunk;

    if (url.pathname === "/api/session") {
      send(200, { user: { id: "owner", username: "owner", role: "owner", credits: 0 } });
      return;
    }
    if (url.pathname === "/api/health") {
      send(200, { status: "ok", name: "xingguang", storage: { engine: "sqlite" } });
      return;
    }
    if (url.pathname === "/api/items") {
      send(200, { items: [] });
      return;
    }
    if (url.pathname === "/api/ai-windows") {
      send(200, { windows: [] });
      return;
    }
    if (url.pathname === "/api/backend") {
      send(200, { configured: true, url: "http://127.0.0.1:3100" });
      return;
    }
    const api = url.pathname.replace(/^\/api\/backend/, "");
    switch (api) {
      case "/health":
        send(200, {
          status: "ok", max_workers: 30, jobs: { running: 2, queued: 0 }, answers: {},
          storage: { engine: "sqlite" }, ai_channel: "api", ai_api_configured: true,
          ai_api_model: "text-model", ai_api_vision_model: "", ai_api_protocol: "responses",
          ai_api_source: "console", ai_workers_alive: 1, ai_workers: 1,
        });
        return;
      case "/accounts":
        send(200, { accounts: [] });
        return;
      case "/jobs":
        send(200, { jobs: [] });
        return;
      case "/resources":
        send(200, { status: "partial", platform: "linux" });
        return;
      case "/question-bank/stats":
        send(200, { entries: 0, courses: [], storage: {} });
        return;
      case "/pacing":
        send(200, { pacing, resting });
        return;
      default:
        break;
    }
    if (url.pathname === "/favicon.ico") {
      res.writeHead(204);
      res.end();
      return;
    }
    assert.ok(!url.pathname.startsWith("/api/"), `Unexpected API: ${url.pathname}`);
    const name = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
    assert.equal(path.basename(name), name);
    const content = await fs.readFile(path.join(staticDir, name));
    const types = {
      ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
      ".css": "text/css; charset=utf-8", ".png": "image/png",
    };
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

    await page.evaluate(() => consoleSelectView("pacing"));
    await page.waitForFunction(() => document.querySelectorAll("#pacing-windows li").length === 3);

    assert.equal(await page.locator("#pacing-clock").textContent(), "12:10");
    assert.match(await page.locator("#pacing-now").textContent(), /现在是午饭时间（11:40–13:00）/);
    assert.match(await page.locator("#pacing-next").textContent(), /70% 的任务会停下来休息/);
    assert.equal(await page.locator("#pacing-flag").getAttribute("data-state"), "on");

    const windows = await page.evaluate(() => [...document.querySelectorAll("#pacing-windows li")]
      .map((node) => ({
        name: node.dataset.name, active: node.dataset.active, text: node.textContent,
      })));
    assert.deepEqual(windows.map((item) => item.name), ["lunch", "dinner", "night"]);
    assert.equal(windows[0].active, "true");
    assert.match(windows[0].text, /70% 概率 · 最长 60 分钟/);
    assert.match(windows[0].text, /进行中/);
    assert.match(windows[2].text, /100% 概率 · 最长 90 分钟/);

    const bands = await page.evaluate(() => document.querySelectorAll("#pacing-track .pacing-band").length);
    assert.equal(bands, 4, "night must render as two segments");
    assert.equal(await page.evaluate(
      () => document.querySelectorAll("#pacing-track .pacing-now-line").length), 1);

    const resting = await page.evaluate(() => [...document.querySelectorAll("#pacing-resting li")]
      .map((node) => ({ kind: node.dataset.kind, text: node.textContent })));
    assert.equal(resting.length, 2);
    assert.equal(resting[0].kind, "group", "the soonest break comes first");
    assert.match(resting[1].text, /午饭时间，模拟休息/);
    assert.match(resting[1].text, /还剩 \d+ 分钟（预计 \d\d:\d\d 结束）/);
    assert.equal(await page.locator("#pacing-resting-empty").isVisible(), false);

    const gapRows = await page.evaluate(() => [...document.querySelectorAll("#pacing-gaps tr")]
      .map((node) => node.textContent));
    assert.equal(gapRows.length, 7);
    assert.ok(gapRows.some((row) => row.includes("看题思考") && row.includes("1 秒–15 秒")));
    assert.match(await page.locator("#pacing-note").textContent(), /每 2–3 门课一组/);

    const layout = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth > innerWidth + 1,
      clipped: [...document.querySelectorAll("#pacing-view *")]
        .filter((node) => node.getClientRects().length && node.children.length === 0)
        .filter((node) => {
          const rect = node.getBoundingClientRect();
          return rect.left < -1 || rect.right > innerWidth + 1;
        }).length,
    }));
    assert.deepEqual(layout, { overflow: false, clipped: 0 });
    await page.screenshot({
      path: path.join(output, `pacing-${viewport.width}.png`), fullPage: true,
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
