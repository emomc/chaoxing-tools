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
const output = path.resolve(process.argv[2] || "batch-ui-check");
await fs.mkdir(output, { recursive: true });
const id = (value) => value.toString(16).padStart(32, "0");
const records = () => Array.from({ length: 20 }, (_, index) => ({
  id: id(index + 1), account_id: id(index + 101), label: `Practice ${index + 1}`,
  status: ["paused", "paused", "running", "failed", "cancelled"][index] || "paused",
  course_ids: [String(index + 201)], created_at: 1700000000, updated_at: 1700000000,
  progress: { course: `Course ${index + 1}`, completed: 2, total: 10 },
}));
let jobs = records();
const mutations = [];
const allowed = {
  resume: ["paused"], pause: ["queued", "starting", "running", "retry_wait"],
  retry: ["succeeded", "failed", "cancelled", "needs_attention"],
  cancel: ["queued", "starting", "running", "retry_wait", "paused", "needs_attention"],
  delete: ["succeeded", "failed", "cancelled", "needs_attention"],
};
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    const apiPath = url.pathname.replace(/^\/api\/backend/, "");
    let data;
    if (req.method === "POST" && apiPath === "/jobs/batch") {
      let raw = "";
      for await (const chunk of req) raw += chunk;
      const body = JSON.parse(raw);
      mutations.push(body);
      const results = body.job_ids.map((jobID) => {
        const job = jobs.find((item) => item.id === jobID);
        if (!job || !allowed[body.action]?.includes(job.status) || (body.action === "resume" && jobID === id(2))) {
          return { id: jobID, ok: false, code: "STATE_CONFLICT",
            error: "Another job is already active for this account" };
        }
        if (body.action === "delete") {
          jobs = jobs.filter((item) => item !== job);
          return { id: jobID, ok: true, deleted: true };
        }
        job.status = { resume: "queued", retry: "queued", pause: "paused", cancel: "cancelled" }[body.action];
        return { id: jobID, ok: true, job: { ...job } };
      });
      data = { action: body.action, results };
    } else {
      assert.equal(req.method, "GET", `Unexpected mutation: ${req.method} ${url.pathname}`);
      if (url.pathname === "/api/health") data = { status: "ok", name: "xingguang", storage: {} };
      else if (url.pathname === "/api/items") data = { items: [] };
      else if (url.pathname === "/api/backend") data = { configured: true, url: "http://127.0.0.1:3100" };
      else if (apiPath === "/health") data = {
        status: "ok", max_workers: 30, jobs: {}, answers: {}, storage: { engine: "sqlite" },
      };
      else if (apiPath === "/accounts") data = { accounts: records().map((job) => ({
        id: job.account_id, label: job.label, username_masked: "***", created_at: 1700000000,
      })) };
      else if (apiPath === "/jobs") data = { jobs };
      else if (/^\/accounts\/[a-f0-9]{32}\/courses(?:\/\d+)?$/.test(apiPath)) {
        data = { state: "idle", courses: [], chapters: [] };
      } else if (apiPath === "/resources") data = { status: "partial", platform: "linux" };
      else if (apiPath === "/question-bank/stats") data = { entries: 0, courses: [], storage: {} };
    }
    if (data) {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(data));
      return;
    }
    if (url.pathname.startsWith("/api/")) throw new Error(`Unexpected API: ${req.method} ${url.pathname}`);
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
const results = [];
try {
  for (const viewport of [{ width: 1440, height: 1100 }, { width: 768, height: 1024 },
    { width: 390, height: 844 }, { width: 320, height: 740 }]) {
    jobs = records();
    mutations.length = 0;
    const context = await browser.newContext({ viewport });
    const page = await context.newPage();
    const errors = [];
    let navigations = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("framenavigated", (frame) => { if (frame === page.mainFrame()) navigations++; });
    await page.goto(`http://127.0.0.1:${server.address().port}/`, { waitUntil: "networkidle" });
    await page.evaluate(() => consoleSelectView("tasks"));
    await page.locator("#jobs > .job").first().waitFor();
    const card = (value) => page.locator(`#jobs [data-job-id="${id(value)}"]`);
    await card(1).locator('input[type="checkbox"]').check();
    await card(2).locator('input[type="checkbox"]').check();
    await page.locator("#quick-resume-jobs").click();
    await page.locator("#job-batch-dialog[open]").waitFor();
    assert.equal(mutations.length, 0);
    assert.equal(await page.locator("#job-batch-submit-label").textContent(), "开启 2 项");
    assert.equal(await page.locator(`#job-batch-list [data-job-id="${id(3)}"] input`).isDisabled(), true);
    await page.locator("#job-batch-search").fill("Course");
    const retained = await page.evaluate(async () => {
      const row = document.querySelector("#job-batch-list > li");
      const checkbox = document.querySelector("#jobs input[type=checkbox]");
      const scroll = document.querySelector(".job-batch-body");
      scroll.scrollTop = 180;
      const position = scroll.scrollTop;
      await refreshBackend();
      return {
        sameRow: row === document.querySelector("#job-batch-list > li"),
        sameCheckbox: checkbox === document.querySelector("#jobs input[type=checkbox]"),
        position, after: scroll.scrollTop,
      };
    });
    assert.equal(retained.sameRow, true);
    assert.equal(retained.sameCheckbox, true);
    assert.ok(retained.position > 0);
    assert.equal(retained.after, retained.position);
    const layout = await page.evaluate(() => {
      const dialog = document.querySelector("#job-batch-dialog");
      const submit = document.querySelector("#job-batch-submit").getBoundingClientRect();
      const overlaps = [...dialog.querySelectorAll("input:not([type=checkbox]), select, button")]
        .filter((element) => !element.hidden && element.getClientRects().length)
        .filter((element) => {
          const rect = element.getBoundingClientRect();
          return rect.left < 0 || rect.right > innerWidth + 1;
        }).length;
      return { overflow: document.documentElement.scrollWidth > innerWidth + 1,
        dialogOverflow: dialog.scrollWidth > dialog.clientWidth + 1,
        submitVisible: submit.top >= 0 && submit.bottom <= innerHeight, overlaps };
    });
    assert.deepEqual(layout, { overflow: false, dialogOverflow: false, submitVisible: true, overlaps: 0 });
    await page.screenshot({ path: path.join(output, `batch-${viewport.width}.png`), fullPage: true });
    const pixels = await sharp(path.join(output, `batch-${viewport.width}.png`)).stats();
    assert.ok(pixels.channels.some((channel) => channel.stdev > 20));
    await page.locator("#job-batch-submit").click();
    await page.locator("#job-batch-result").filter({ hasText: "成功 1 项 · 失败 1 项" }).waitFor();
    assert.deepEqual(mutations, [{ action: "resume", job_ids: [id(1), id(2)] }]);
    await page.waitForFunction(() => !document.querySelector("#job-batch-action").disabled);
    assert.equal(await page.locator(`#job-batch-list [data-job-id="${id(2)}"] input`).isChecked(), true);
    assert.equal(await page.locator(`#job-batch-list [data-job-id="${id(1)}"] input`).isChecked(), false);
    await page.locator("#job-batch-clear").click();
    await page.locator("#job-batch-action").selectOption("delete");
    await page.locator(`#job-batch-list [data-job-id="${id(4)}"] input`).check();
    assert.equal(await page.locator("#job-batch-submit").isDisabled(), true);
    await page.locator("#job-batch-confirm").check();
    await page.locator(`#job-batch-list [data-job-id="${id(5)}"] input`).check();
    assert.equal(await page.locator("#job-batch-confirm").isChecked(), false);
    await page.locator("#job-batch-confirm").check();
    await page.screenshot({ path: path.join(output, `delete-${viewport.width}.png`), fullPage: true });
    await page.locator("#job-batch-submit").click();
    await page.locator("#job-batch-result").filter({ hasText: "成功 2 项 · 失败 0 项" }).waitFor();
    await page.waitForFunction(() => !document.querySelector("#job-batch-action").disabled);
    assert.equal(await card(4).count(), 0);
    assert.equal(await card(5).count(), 0);
    await page.locator("#job-batch-action").selectOption("pause");
    await page.locator("#job-batch-select-all").check();
    await page.locator("#job-batch-submit").click();
    await page.locator("#job-batch-result").filter({ hasText: "成功 2 项 · 失败 0 项" }).waitFor();
    await page.locator("#job-batch-close").click();
    assert.equal(await page.locator("#job-batch-dialog").evaluate((element) => element.open), false);
    assert.deepEqual(mutations.map((item) => item.action), ["resume", "delete", "pause"]);
    assert.equal(navigations, 1);
    assert.deepEqual(errors, []);
    results.push({ ...viewport, selectionPreserved: true, partialFailures: true,
      deleteConfirmation: true, actionIcons: true, scrollPreserved: true, horizontalOverflow: false });
    await context.close();
  }
  await fs.writeFile(path.join(output, "result.json"), JSON.stringify({ results, productionMutations: 0 }, null, 2));
  console.log(JSON.stringify({ results, productionMutations: 0, output }, null, 2));
} finally {
  await browser.close();
  await new Promise((resolve) => { server.closeAllConnections(); server.close(resolve); });
}
