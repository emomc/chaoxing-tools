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
const output = path.resolve(process.argv[2] || "account-picker-ui-check");
await fs.mkdir(output, { recursive: true });
const id = (value) => value.toString(16).padStart(32, "0");
const accounts = ["Alpha Account", "Beta Account", "Gamma Account"].map((label, index) => ({
  id: id(index + 1), label, username_masked: `18***0${index + 1}`, revision: 1,
  completed_courses: index, can_delete: true, current_job: null,
}));
const requests = [];
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    requests.push({ path: url.pathname, method: req.method });
    const apiPath = url.pathname.replace(/^\/api\/backend/, "");
    let data;
    if (url.pathname === "/api/health") data = { status: "ok", name: "xingguang", storage: {} };
    else if (url.pathname === "/api/items") data = { items: [] };
    else if (url.pathname === "/api/backend") data = { configured: true, url: "http://127.0.0.1:3100" };
    else if (apiPath === "/health") data = {
      status: "ok", max_workers: 30, jobs: {}, answers: {}, storage: { engine: "sqlite" },
      ai_configured: true, ai_channel: "web", ai_model: "deepseek-search",
      ai_api_configured: false, question_bank: { entries: 0, hits: 0, shared_waits: 0 },
    };
    else if (apiPath === "/accounts") data = { accounts };
    else if (apiPath === "/jobs") data = { jobs: [] };
    else if (apiPath === "/resources") data = { status: "partial", platform: "linux" };
    else if (apiPath === "/question-bank/stats") data = { entries: 0, courses: [], storage: {} };
    else {
      const match = apiPath.match(/^\/accounts\/([a-f0-9]{32})\/courses$/);
      if (match) data = {
        account_id: match[1], state: "done", updated_at: 1700000000,
        courses: [{ id: "101", title: "Offline course", summary: {
          status: "ready", task_count: 2, completed_count: 0, remaining_count: 2, point_count: 2,
        } }],
      };
    }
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
  ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
    ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}),
});
const root = `http://127.0.0.1:${server.address().port}`;
const results = [];
try {
  for (const viewport of [{ width: 1440, height: 1000 }, { width: 390, height: 844 }]) {
    const context = await browser.newContext({ viewport });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(root, { waitUntil: "networkidle" });
    await page.evaluate(() => consoleSelectView("tasks"));
    await page.locator("#add-job").click();
    await page.locator("#job-dialog[open]").waitFor();
    const input = page.locator("#job-account-input");
    await page.waitForFunction(() => document.querySelector("#job-account-input").value.length > 0);
    await input.focus();
    await page.locator("#job-account-options:not([hidden])").waitFor();
    assert.equal(await page.locator("#job-account-options .account-option").count(), 3);
    await input.fill("beta");
    assert.equal(await page.locator("#job-account-options .account-option").count(), 1);
    await page.screenshot({ path: path.join(output, `picker-${viewport.width}.png`), fullPage: true });
    await page.locator("#job-account-options .account-option").click();
    assert.match(await input.inputValue(), /Beta Account/);
    assert.equal(await page.locator("#job-account").inputValue(), accounts[1].id);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
    assert.equal(overflow, false);
    const pixels = await sharp(path.join(output, `picker-${viewport.width}.png`)).stats();
    assert.ok(pixels.channels.some((channel) => channel.stdev > 20));
    assert.deepEqual(errors, []);
    results.push({ ...viewport, options: 3, filtered: 1, selected: true, horizontalOverflow: false });
    await context.close();
  }
  assert.ok(requests.some((request) => request.path === `/api/backend/accounts/${accounts[1].id}/courses`));
  await fs.writeFile(path.join(output, "result.json"), JSON.stringify({ results }, null, 2));
  console.log(JSON.stringify({ results, output }, null, 2));
} finally {
  await browser.close();
  await new Promise((resolve) => { server.closeAllConnections(); server.close(resolve); });
}
