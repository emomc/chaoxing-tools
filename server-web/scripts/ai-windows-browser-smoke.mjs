import assert from "node:assert/strict";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright-core");
const sharp = require(process.env.SHARP_MODULE || "sharp");
const staticDir = fileURLToPath(new URL("../internal/server/static/", import.meta.url));
const output = path.resolve(process.argv[2] || "ai-windows-ui-check");
await fs.mkdir(output, { recursive: true });
const frames = {};
for (const [id, background] of [["deepseek", "#426db5"], ["doubao", "#218a69"]]) {
  frames[id] = await sharp({ create: {
    width: 800, height: 500, channels: 3, background,
  } }).jpeg().toBuffer();
}
let failing = false;
const requests = [];
const inputs = [];
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    requests.push({ path: url.pathname, method: req.method });
    const input = /^\/api\/ai-windows\/(deepseek|doubao)\/input$/.exec(url.pathname);
    if (input) {
      assert.equal(req.method, "POST");
      let raw = "";
      for await (const chunk of req) raw += chunk;
      inputs.push({ provider: input[1], ...JSON.parse(raw) });
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ ok: true }));
      return;
    }
    assert.equal(req.method, "GET", "The display must never modify a job or an AI conversation");
    const frame = /^\/api\/ai-windows\/(deepseek|doubao)\/frame$/.exec(url.pathname);
    if (frame) {
      if (failing && frame[1] === "deepseek") {
        res.writeHead(503, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: "offline" }));
      } else {
        res.writeHead(200, { "Content-Type": "image/jpeg", "X-Frame-Captured-At": String(Date.now()) });
        res.end(frames[frame[1]]);
      }
      return;
    }
    const apiPath = url.pathname.replace(/^\/api\/backend/, "");
    let data;
    if (url.pathname === "/api/ai-windows") data = { windows: [
      { id: "deepseek", available: true, busy: false, interactive: true },
      { id: "doubao", available: true, busy: false, interactive: true },
    ] };
    else if (url.pathname === "/api/health") data = { status: "ok", name: "xingguang", storage: {} };
    else if (url.pathname === "/api/items") data = { items: [] };
    else if (url.pathname === "/api/backend") data = { configured: true, url: "http://127.0.0.1:3100" };
    else if (apiPath === "/health") data = {
      status: "ok", max_workers: 30, jobs: {}, answers: {}, storage: { engine: "sqlite" },
    };
    else if (apiPath === "/accounts") data = { accounts: [] };
    else if (apiPath === "/jobs") data = { jobs: [] };
    else if (apiPath === "/resources") data = { status: "partial", platform: "linux" };
    else if (apiPath === "/question-bank/stats") data = { entries: 0, courses: [], storage: {} };
    if (data) {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(data));
      return;
    }
    if (url.pathname.startsWith("/api/")) throw new Error(`Unexpected API: ${url.pathname}`);
    if (url.pathname === "/favicon.ico") { res.writeHead(204); res.end(); return; }
    const name = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
    assert.equal(path.basename(name), name);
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
const browser = await chromium.launch({
  headless: true,
  ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}),
});
const root = `http://127.0.0.1:${server.address().port}`;
const frameRequests = (provider) => requests.filter((r) => r.path.startsWith("/api/ai-windows")
  && (!provider || r.path === `/api/ai-windows/${provider}/frame`)).length;
const results = [];
try {
  for (const viewport of [{ width: 1440, height: 1100 }, { width: 768, height: 1024 },
    { width: 390, height: 844 }, { width: 320, height: 740 }]) {
    requests.length = 0;
    inputs.length = 0;
    const context = await browser.newContext({ viewport });
    await context.route("**/*", (route) => new URL(route.request().url()).origin === root
      ? route.continue() : route.abort());
    const page = await context.newPage();
    const errors = [];
    let navigations = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("framenavigated", (frame) => { if (frame === page.mainFrame()) navigations++; });
    await page.goto(root, { waitUntil: "networkidle" });
    assert.equal(frameRequests(), 0, "Hidden AI display must not poll");
    await page.evaluate(() => consoleSelectView("ai-windows"));
    await page.waitForFunction(() => ["deepseek", "doubao"].every((id) => {
      const image = document.querySelector(`#ai-${id}-frame`);
      return !image.hidden && image.naturalWidth === 800;
    }));
    const colors = await page.evaluate(() => ["deepseek", "doubao"].map((id) => {
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 1;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(document.querySelector(`#ai-${id}-frame`), 0, 0, 1, 1);
      return [...ctx.getImageData(0, 0, 1, 1).data];
    }));
    assert.ok(colors[0][2] > colors[0][1] + 40, "DeepSeek must show its own frame");
    assert.ok(colors[1][1] > colors[1][2] + 20, "Doubao must show its own frame");
    const layout = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth > innerWidth + 1,
      clipped: [...document.querySelectorAll("#ai-windows-view button, #ai-windows-view h2")]
        .filter((node) => node.getClientRects().length)
        .some((node) => {
          const rect = node.getBoundingClientRect();
          return rect.left < 0 || rect.right > innerWidth + 1;
        }),
    }));
    assert.deepEqual(layout, { overflow: false, clipped: false });
    await page.screenshot({ path: path.join(output, `windows-${viewport.width}.png`), fullPage: true });
    const pixels = await sharp(path.join(output, `windows-${viewport.width}.png`)).stats();
    assert.ok(pixels.channels.some((channel) => channel.stdev > 20));
    await page.locator("#ai-deepseek-pause").click();
    const paused = frameRequests("deepseek");
    const unpaused = frameRequests("doubao");
    await page.waitForTimeout(2300);
    assert.equal(frameRequests("deepseek"), paused);
    assert.ok(frameRequests("doubao") > unpaused, "Pausing DS must not pause Doubao");
    await page.locator("#ai-deepseek-pause").click();
    await page.waitForFunction(() => document.querySelector("#ai-deepseek-state").dataset.state === "online");
    const oldFrame = await page.locator("#ai-deepseek-frame").getAttribute("src");
    failing = true;
    await page.locator("#ai-deepseek-refresh").click();
    await page.waitForFunction(() => document.querySelector("#ai-deepseek-state").dataset.state === "degraded");
    assert.equal(await page.locator("#ai-deepseek-frame").getAttribute("src"), oldFrame);
    failing = false;
    await page.waitForFunction(() => document.querySelector("#ai-deepseek-state").dataset.state === "online");
    await page.locator("#ai-deepseek-zoom-in").click();
    assert.equal(await page.locator("#ai-deepseek-zoom").textContent(), "120%");
    await page.locator("#ai-deepseek-zoom-out").click();
    assert.equal(await page.locator("#ai-deepseek-zoom-out").isDisabled(), true);
    await page.locator('#ai-window-layout [data-layout="deepseek"]').click();
    assert.equal(await page.locator("#ai-window-doubao").isVisible(), false);
    const single = frameRequests("doubao");
    await page.waitForTimeout(2200);
    assert.equal(frameRequests("doubao"), single);
    await page.locator("#ai-deepseek-fullscreen").click();
    await page.waitForFunction(() => document.fullscreenElement?.id === "ai-window-deepseek");
    await page.waitForFunction(() => document.querySelector(".ai-window-surface")
      ?.dataset.interactive === "true");
    await page.locator("#ai-deepseek-frame").click();
    await page.keyboard.type("offline");
    await page.keyboard.press("Enter");
    await page.waitForTimeout(300);
    assert.ok(inputs.some((input) => input.provider === "deepseek" && input.type === "click"),
      JSON.stringify({ inputs, surface: await page.locator("#ai-window-deepseek .ai-window-surface")
        .evaluate((node) => ({ interactive: node.dataset.interactive, rect: node.getBoundingClientRect().toJSON() })) }));
    assert.equal(inputs.filter((input) => input.type === "text").map((input) => input.text).join(""),
      "offline");
    assert.ok(inputs.some((input) => input.type === "key" && input.key === "Enter"));
    await page.locator("#ai-deepseek-fullscreen").click();
    await page.waitForFunction(() => !document.fullscreenElement);
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    const hidden = frameRequests();
    await page.waitForTimeout(2300);
    assert.equal(frameRequests(), hidden, "Hidden browser pages must stop all AI polling");
    await page.evaluate(() => {
      delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await page.waitForFunction(() => document.querySelector("#ai-deepseek-state").dataset.state === "online");
    await page.evaluate(() => consoleSelectView("notes"));
    const away = frameRequests();
    await page.waitForTimeout(2300);
    assert.equal(frameRequests(), away, "Other views must not poll browser frames");
    assert.equal(navigations, 1);
    assert.deepEqual(errors, []);
    assert.ok(requests.filter((request) => request.method !== "GET")
      .every((request) => request.path.endsWith("/input")));
    results.push({ ...viewport, independentFrames: true, pause: true, reconnect: true,
      hiddenPollingStopped: true, zoom: true, fullscreen: true, fullscreenInput: true,
      horizontalOverflow: false });
    await context.close();
  }
  await fs.writeFile(path.join(output, "result.json"), JSON.stringify({ results, productionMutations: 0 }, null, 2));
  console.log(JSON.stringify({ results, productionMutations: 0, output }, null, 2));
} finally {
  await browser.close();
  await new Promise((resolve) => { server.closeAllConnections(); server.close(resolve); });
}
