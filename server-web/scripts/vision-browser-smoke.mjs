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
const output = path.resolve(process.argv[2] || "vision-ui-check");
await fs.mkdir(output, { recursive: true });
const questionID = "a".repeat(32);
const failedID = "d".repeat(32);
const accountID = "b".repeat(32);
const jobID = "c".repeat(32);
const png = await sharp(Buffer.from(
  '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="150">'
  + '<rect width="480" height="150" fill="white"/>'
  + '<text x="24" y="58" font-size="28" fill="#172d22">f(x) = x + 2</text>'
  + '<text x="24" y="112" font-size="24" fill="#172d22">f(3) = ?</text></svg>',
)).png().toBuffer();
const images = [1, 2].map((index) => ({
  id: `image_${index}`, sha256: String(index).repeat(64), mime_type: "image/png", byte_count: png.length,
}));
const question = {
  id: questionID, course_id: "101", course_title: "Higher Mathematics",
  title: "1. Calculate the value in [image_1]", type: "single", options: "A. [image_2]\nB. 5",
  answers: ["B. 5"], answer_preview: "B. 5", image_count: 2, images,
  validation: "vision_cross_checked", reusable: true,
  hits: 29, shared_waits: 29, content_bytes: png.length * 2 + 240,
  created_at: 1700000000, updated_at: 1700000100,
};
const failedQuestion = {
  ...question, id: failedID, state: "error", stage: "needs_review", needs_review: true,
  validation: "candidate", error: "AI_VISION_DISAGREEMENT", historical: false,
  answers: [], answer_preview: "", diagnostics: {
    solver_answers: ["B. 5"], verifier_answers: ["A. [image_2]"], agreement: false,
    readings: [{ id: "image_1", text: "f(x) = x + 2\nf(3) = ?" }],
    verification: { readable: true, reading_matches: true }, seconds: 24,
    stages: [
      { stage: "recognizing", status: "ok", model: "seed", attempt: 1, seconds: 7 },
      { stage: "solving", status: "ok", model: "deepseek-search", attempt: 1, seconds: 5 },
      { stage: "verifying", status: "ok", model: "seed", attempt: 1, seconds: 12 },
    ],
  },
};
const reviewedQuestion = {
  ...question, state: "done", stage: "done", needs_review: false, error: "", historical: false,
  diagnostics: { ...failedQuestion.diagnostics, verifier_answers: ["B. 5"], agreement: true },
};
const bankStats = {
  entries: 1, hits: 29, shared_waits: 29, course_count: 1, sampled_at: 1700000100,
  courses: [{ id: "101", title: question.course_title, entries: 1 }],
  storage: { content_bytes: png.length + 240, database_bytes: 1048576,
    question_bytes: 200, answer_bytes: 40, image_count: 1, image_bytes: png.length },
};
const requests = [];
const mutations = [];
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    requests.push(url.pathname);
    if (req.method !== "GET") {
      mutations.push(req.url);
      res.writeHead(405);
      res.end();
      return;
    }
    let data;
    const apiPath = url.pathname.replace(/^\/api\/backend/, "");
    if (url.pathname === "/api/health") data = { status: "ok", name: "xingguang", storage: {} };
    else if (url.pathname === "/api/items") data = { items: [] };
    else if (url.pathname === "/api/backend") data = { configured: true, url: "http://127.0.0.1:3100" };
    else if (apiPath === "/health") data = {
      status: "ok", max_workers: 30, ai_configured: true, ai_workers: 1, ai_workers_alive: 1,
      jobs: { running: 1 }, answers: { running: 1 }, question_bank: { entries: 1, hits: 29, shared_waits: 29 },
      storage: { engine: "sqlite", database_bytes: 1048576 },
    };
    else if (apiPath === "/accounts") data = {
      accounts: [{ id: accountID, label: "Offline practice", username_masked: "***", created_at: 1700000000 }],
    };
    else if (apiPath === "/jobs") data = { jobs: [{
      id: jobID, account_id: accountID, label: "Image question practice", status: "running",
      course_ids: ["101"], created_at: 1700000000, updated_at: 1700000100, error_code: "",
      progress: { course: question.course_title, chapter: "1.1 Formula",
        phase: "workid", ai_state: "vision_verifying", ai_mode: "vision", ai_image_count: 2,
        ai_type: "single", ai_question: question.title, completed: 3, total: 8 },
    }] };
    else if (apiPath === "/resources") data = { sampled_at: 1700000100, status: "partial", platform: "linux" };
    else if (apiPath === "/question-bank/stats") data = bankStats;
    else if (apiPath === "/question-bank") data = { items: [question], total: 1, pages: 1, page: 1, page_size: 20 };
    else if (apiPath === "/image-questions") data = {
      items: [failedQuestion, reviewedQuestion], total: 2, pages: 1, page: 1, page_size: 20,
      counts: { total: 2, review: 1, active: 0, done: 1, error: 1 },
      courses: [{ id: "101", title: question.course_title, entries: 2 }], sampled_at: 1700000100,
    };
    else if (apiPath === `/image-questions/${failedID}`) data = failedQuestion;
    else if (apiPath === `/image-questions/${questionID}`) data = reviewedQuestion;
    else if (apiPath === `/question-bank/${questionID}`) data = question;
    else if ([`/question-bank/${questionID}`, `/image-questions/${questionID}`,
      `/image-questions/${failedID}`].some((prefix) => apiPath.startsWith(`${prefix}/images/`))) {
      const image = images.find((item) => apiPath.endsWith("/" + item.id));
      assert.ok(image);
      data = { ...image, data_url: `data:image/png;base64,${png.toString("base64")}` };
    }
    if (data) {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(data));
      return;
    }
    if (url.pathname.startsWith("/api/")) throw new Error(`Unexpected test API path ${url.pathname}`);
    if (url.pathname === "/favicon.ico") { res.writeHead(204); res.end(); return; }
    const filename = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
    assert.equal(path.basename(filename), filename);
    const content = await fs.readFile(path.join(staticDir, filename));
    const types = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
      ".css": "text/css; charset=utf-8", ".png": "image/png" };
    res.writeHead(200, { "Content-Type": types[path.extname(filename)] || "application/octet-stream" });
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
    const context = await browser.newContext({ viewport });
    const page = await context.newPage();
    const errors = [];
    let navigations = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("framenavigated", (frame) => { if (frame === page.mainFrame()) navigations++; });
    await page.goto(`http://127.0.0.1:${server.address().port}/`, { waitUntil: "networkidle" });
    await page.evaluate(() => consoleSelectView("bank"));
    await page.locator(".bank-row").waitFor();
    await page.getByText(/原图复核 · 两路一致/).first().waitFor();
    await page.locator(".bank-row > button").click();
    await page.waitForFunction(() => [...document.querySelectorAll(".bank-image img")]
      .length === 2 && [...document.querySelectorAll(".bank-image img")].every(
      (image) => image.complete && image.naturalWidth > 0,
    ));
    const imageRequests = requests.filter((route) => route.includes("/images/")).length;
    await page.evaluate(() => refreshInsights(true));
    assert.equal(requests.filter((route) => route.includes("/images/")).length, imageRequests);
    const layout = await page.evaluate(() => ({
      viewport: innerWidth, document: document.documentElement.scrollWidth,
      images: [...document.querySelectorAll(".bank-image img")].map((image) => {
        const rect = image.getBoundingClientRect();
        return { left: rect.left, right: rect.right, width: rect.width, height: rect.height,
          naturalWidth: image.naturalWidth };
      }),
    }));
    assert.ok(layout.document <= layout.viewport + 1, `Horizontal overflow: ${JSON.stringify(layout)}`);
    for (const image of layout.images) {
      assert.ok(image.left >= 0 && image.right <= viewport.width + 1 && image.width > 0 && image.height > 0);
    }
    const bankShot = path.join(output, `bank-${viewport.width}.png`);
    await page.screenshot({ path: bankShot, fullPage: true });
    const pixels = await sharp(bankShot).stats();
    assert.ok(pixels.channels.some((channel) => channel.stdev > 20));
    await page.locator("#bank-detail-close").click();
    await page.evaluate(() => consoleSelectView("images"));
    await page.locator(".image-review-row").first().waitFor();
    await page.locator("#images-detail-failure-code").filter({ hasText: "AI_VISION_DISAGREEMENT" }).waitFor();
    await page.waitForFunction(() => [...document.querySelectorAll("#images-detail .bank-image img")]
      .length >= 2 && [...document.querySelectorAll("#images-detail .bank-image img")].every(
      (image) => image.complete && image.naturalWidth > 0,
    ));
    const reviewImages = requests.filter((route) => route.startsWith("/api/backend/image-questions/")
      && route.includes("/images/")).length;
    const imageLayout = await page.evaluate(() => ({
      viewport: innerWidth, document: document.documentElement.scrollWidth,
      images: [...document.querySelectorAll("#images-detail .bank-image img")].map((image) => {
        const rect = image.getBoundingClientRect();
        return { left: rect.left, right: rect.right, width: rect.width, height: rect.height };
      }),
    }));
    assert.ok(imageLayout.document <= imageLayout.viewport + 1,
      `Image review overflow: ${JSON.stringify(imageLayout)}`);
    for (const image of imageLayout.images) {
      assert.ok(image.left >= 0 && image.right <= viewport.width + 1 && image.width > 0 && image.height > 0);
    }
    await page.screenshot({ path: path.join(output, `image-review-${viewport.width}.png`), fullPage: true });
    await page.locator("#images-detail-title .image-preview").click();
    await page.locator("#image-original-dialog[open]").waitFor();
    await page.locator("#image-zoom-in").click();
    assert.equal(await page.locator("#image-zoom-value").textContent(), "125%");
    await page.evaluate(() => {
      window.retainedReviewRow = document.querySelector(".image-review-row");
      window.retainedReviewImage = document.querySelector("#images-detail-title img");
      return loadImageReview();
    });
    assert.equal(await page.locator("#image-zoom-value").textContent(), "125%");
    assert.equal(await page.locator("#image-original-dialog").evaluate((dialog) => dialog.open), true);
    assert.equal(requests.filter((route) => route.startsWith("/api/backend/image-questions/")
      && route.includes("/images/")).length, reviewImages);
    assert.equal(await page.evaluate(() => window.retainedReviewRow === document.querySelector(".image-review-row")
      && window.retainedReviewImage === document.querySelector("#images-detail-title img")), true);
    assert.ok(await page.locator("#image-original").evaluate((image) => image.complete && image.naturalWidth > 0));
    await page.screenshot({ path: path.join(output, `original-${viewport.width}.png`), fullPage: true });
    await page.locator("#image-original-close").click();
    await page.locator(".image-review-row").nth(1).click();
    await page.locator("#images-detail-quality").filter({ hasText: "两路一致 · 未人工确认" }).waitFor();
    assert.equal(await page.locator("#images-failure-section").isVisible(), false);
    await page.evaluate(() => consoleSelectView("tasks"));
    await page.getByText("豆包正在独立复核原图 · 2 张图片", { exact: true }).waitFor();
    await page.screenshot({ path: path.join(output, `tasks-${viewport.width}.png`), fullPage: true });
    assert.equal(navigations, 1);
    assert.deepEqual(errors, []);
    results.push({ ...viewport, bankImages: layout.images.length, reviewImages: imageLayout.images.length,
      originalViewer: true, horizontalOverflow: false, pageReloads: 0, scriptErrors: 0 });
    await context.close();
  }
  assert.deepEqual(mutations, []);
  await fs.writeFile(path.join(output, "result.json"), JSON.stringify({ results, courseMutations: 0 }, null, 2));
  console.log(JSON.stringify({ results, courseMutations: 0, output }, null, 2));
} finally {
  await browser.close();
  await new Promise((resolve) => { server.closeAllConnections(); server.close(resolve); });
}
