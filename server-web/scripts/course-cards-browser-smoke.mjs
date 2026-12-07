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
const output = path.resolve(process.argv[2] || "course-cards-ui-check");
await fs.mkdir(output, { recursive: true });
const id = (value) => value.toString(16).padStart(32, "0");
const titles = [
  "\u519b\u4e8b\u7406\u8bba\uff08\u540c\u6d4e\u5927\u5b66\u7248\uff09",
  "\u5927\u5b66\u751f\u519b\u4e8b\u6280\u80fd\u8bad\u7ec3-A\u7c7b\u5b66\u751f\uff08\u5b8c\u6574\u8bfe\u7a0b\u540d\u79f0\uff09",
  "\u6bdb\u6cfd\u4e1c\u601d\u60f3\u548c\u4e2d\u56fd\u7279\u8272\u793e\u4f1a\u4e3b\u4e49\u7406\u8bba\u4f53\u7cfb\u6982\u8bba",
];
const catalog = ["101", "202", "303"].map((courseID, index) => ({
  id: courseID, title: titles[index], summary: {
    status: "ready", task_count: 60, completed_count: index ? 10 : 60,
    remaining_count: index ? 50 : 0, point_count: 60, locked_count: 0,
  },
}));
const records = () => [1, 2, 3].map((index) => ({
  id: id(index), account_id: id(index + 100), label: `Account ${index}`,
  status: index === 3 ? "paused" : "running", course_ids: ["101", "202", "303"],
  created_at: 1700000000 + index, updated_at: 1700000000,
  progress: {
    course_id: "202", course: titles[1], chapter_id: "42", chapter: "Chapter 42",
    phase: "video", name: "42.mp4", position: 120, duration: 600, video_state: "playing",
    completed: 10, total: 60, outline_updated_at: 1,
    ...(index === 3 ? { manual_tasks: [
      { type: "hyperlink", title: "新时代主题成就展", card_num: "2" },
      { type: "document", title: "课程附件说明.pdf", card_num: "3" },
    ] } : {}),
  },
}));
let jobs = records();
let mutations = 0;
const server = http.createServer(async (req, res) => {
  try {
    if (req.method !== "GET") mutations += 1;
    assert.equal(req.method, "GET");
    const url = new URL(req.url, "http://127.0.0.1");
    const apiPath = url.pathname.replace(/^\/api\/backend/, "");
    let data;
    if (url.pathname === "/api/health") data = { status: "ok", name: "xingguang", storage: {} };
    else if (url.pathname === "/api/items") data = { items: [] };
    else if (url.pathname === "/api/backend") data = { configured: true, url: "http://127.0.0.1:3100" };
    else if (apiPath === "/health") data = { status: "ok", max_workers: 30, jobs: { running: 2 }, answers: {} };
    else if (apiPath === "/accounts") data = { accounts: records().map((job) => ({
      id: job.account_id, label: job.label, username_masked: "***", created_at: 1700000000,
    })) };
    else if (apiPath === "/jobs") data = { jobs };
    else if (apiPath === "/resources") data = { status: "partial", platform: "linux" };
    else if (apiPath === "/question-bank/stats") data = { entries: 0, courses: [], storage: {} };
    else {
      const match = apiPath.match(/^\/accounts\/([a-f0-9]{32})\/courses(?:\/(\d+))?$/);
      if (match) {
        const [, accountID, courseID] = match;
        data = { account_id: accountID, state: "done", updated_at: 1700000000, courses: catalog };
        if (courseID) {
          const course = catalog.find((entry) => entry.id === courseID);
          assert.ok(course);
          data = { ...data, course_id: courseID, detail: {
            course, totals: course.summary,
            points: Array.from({ length: 60 }, (_, index) => ({
              id: String(index + 1), title: `${course.title} - Chapter ${index + 1}`,
              task_count: 1, completed_count: index < 10 || courseID === "101" ? 1 : 0,
              remaining_count: index < 10 || courseID === "101" ? 0 : 1,
              completed: index < 10 || courseID === "101", locked: false,
            })),
          } };
        }
      }
    }
    if (data) {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(data));
      return;
    }
    if (url.pathname.startsWith("/api/")) throw new Error(`Unexpected API ${url.pathname}`);
    if (url.pathname === "/favicon.ico") { res.writeHead(204); res.end(); return; }
    const name = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
    assert.equal(path.basename(name), name);
    const types = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8" };
    res.writeHead(200, { "Content-Type": types[path.extname(name)] || "application/octet-stream" });
    res.end(await fs.readFile(path.join(staticDir, name)));
  } catch (error) {
    res.writeHead(500, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: error.message }));
  }
});
server.listen(0, "127.0.0.1");
await new Promise((resolve) => server.once("listening", resolve));
let browser;
const results = [];
try {
  browser = await chromium.launch({ headless: true,
    ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}) });
  for (const viewport of [{ width: 1440, height: 1100 }, { width: 768, height: 1024 },
    { width: 390, height: 844 }, { width: 320, height: 740 }]) {
    jobs = records();
    const context = await browser.newContext({ viewport });
    const page = await context.newPage();
    const errors = [];
    let navigations = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("framenavigated", (frame) => { if (frame === page.mainFrame()) navigations += 1; });
    await page.goto(`http://127.0.0.1:${server.address().port}/`, { waitUntil: "networkidle" });
    await page.evaluate(() => selectView("tasks"));
    const card = (index) => page.locator(`#jobs [data-job-id="${id(index)}"]`);
    const course = (index, courseID) => card(index).locator(`.job-course[data-course-id="${courseID}"]`);
    await page.waitForFunction(() => document.querySelectorAll("#jobs .course-detail-item[aria-current=step]").length === 3);
    assert.equal(await page.locator("#jobs .job-course").count(), 9);
    for (const index of [1, 2, 3]) {
      assert.deepEqual(await card(index).locator(".job-course-identity > strong").allTextContents(), titles);
      assert.equal(await card(index).locator(".job-courses-heading > span").textContent(), "\u5171 3 \u95e8 \u00b7 \u5df2\u5b8c\u6210 1 \u95e8");
      assert.equal(await course(index, "202").evaluate((element) => element.open), true);
    }
    await course(1, "303").locator("summary").click();
    await course(1, "303").locator(".course-detail-item").first().waitFor();
    const retained = await page.evaluate(async () => {
      const card = document.querySelector("#jobs > .job");
      const selected = card.querySelector('[data-course-id="303"]');
      const current = card.querySelector('[data-course-id="202"]');
      const row = selected.querySelector(".course-detail-item");
      const list = selected.querySelector(".course-detail-list");
      list.scrollTop = 160;
      current.open = false;
      await refreshBackend();
      return { sameCard: card === document.querySelector("#jobs > .job"),
        sameCourse: selected === card.querySelector('[data-course-id="303"]'),
        sameRow: row === selected.querySelector(".course-detail-item"),
        open: selected.open, currentClosed: !current.open, scrollTop: list.scrollTop };
    });
    assert.deepEqual(retained, { sameCard: true, sameCourse: true, sameRow: true,
      open: true, currentClosed: true, scrollTop: 160 });
    jobs[0].progress = { ...jobs[0].progress, course_id: "303", course: titles[2], chapter_id: "43", chapter: "Chapter 43" };
    await page.evaluate(() => refreshBackend());
    await page.waitForFunction(() => document.querySelector('#jobs > .job [data-course-id="303"] [aria-current=step]')
      ?.textContent.includes("Chapter 43"));
    const layout = await page.evaluate(() => {
      const groups = [...document.querySelectorAll("#jobs .job-course")];
      const manualNames = [...document.querySelectorAll("#jobs .job-manual-task-title")];
      return { overflow: document.documentElement.scrollWidth > innerWidth + 1,
        clippedNames: groups.filter((group) => {
          const name = group.querySelector("strong");
          const header = group.querySelector("summary");
          return name.scrollWidth > name.clientWidth + 1 || name.getBoundingClientRect().bottom > header.getBoundingClientRect().bottom;
        }).length,
        clippedManualNames: manualNames.filter((name) => name.scrollWidth > name.clientWidth + 1).length,
        currentGroups: document.querySelectorAll('#jobs [data-current="true"]').length,
        paused: document.querySelectorAll('#jobs .job[data-status="paused"]').length };
    });
    assert.deepEqual(layout, { overflow: false, clippedNames: 0, clippedManualNames: 0, currentGroups: 3, paused: 1 });
    await page.evaluate(() => window.scrollTo(0, 0));
    const pageImage = await page.screenshot({ path: path.join(output, `page-${viewport.width}.png`), fullPage: true });
    const bounds = await card(1).locator(".job-courses").boundingBox();
    await sharp(pageImage).extract({ left: Math.floor(bounds.x), top: Math.floor(bounds.y),
      width: Math.floor(bounds.width), height: Math.floor(bounds.height) })
      .toFile(path.join(output, `courses-${viewport.width}.png`));
    const pixels = await sharp(path.join(output, `courses-${viewport.width}.png`)).stats();
    assert.ok(pixels.channels.some((channel) => channel.stdev > 20));
    assert.equal(navigations, 1);
    assert.deepEqual(errors, []);
    results.push({ ...viewport, allCourses: true, allJobs: true, stableNodes: true, scrollPreserved: true, horizontalOverflow: false });
    await context.close();
  }
  assert.equal(mutations, 0);
  console.log(JSON.stringify({ results, mutations, output }, null, 2));
} finally {
  if (browser) await browser.close();
  await new Promise((resolve) => { server.closeAllConnections(); server.close(resolve); });
}
