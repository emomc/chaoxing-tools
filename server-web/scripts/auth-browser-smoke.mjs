import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright-core");
const root = path.dirname(fileURLToPath(import.meta.url));
const output = path.resolve(root, "..", "..", ".remote-deploy", "auth-browser-check");
await fs.mkdir(output, { recursive: true });
const temporary = await fs.mkdtemp(path.join(os.tmpdir(), "xingguang-auth-"));
const token = "offline-backend-token-with-more-than-32-characters";
const tokenFile = path.join(temporary, "token");
await fs.writeFile(tokenFile, token);
const accountA = "a".repeat(32);
const accountB = "b".repeat(32);
const jobID = "c".repeat(32);
const accounts = [
  { id: accountA, label: "Alpha Account", username_masked: "18***01", revision: 1, can_delete: true, current_job: null },
  { id: accountB, label: "Beta Account", username_masked: "18***02", revision: 1, can_delete: true, current_job: null },
];
const jobs = [];
let submissions = 0;
const api = http.createServer(async (req, res) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  assert.equal(req.headers.authorization, `Bearer ${token}`);
  const url = new URL(req.url, "http://localhost");
  const send = (value, status = 200) => {
    res.writeHead(status, { "Content-Type": "application/json" });
    res.end(JSON.stringify(value));
  };
  if (url.pathname === "/v1/health") return send({
    status: "ok", max_workers: 30, jobs: {}, answers: {}, ai_configured: true,
  });
  if (url.pathname === "/v1/accounts") return send({ accounts });
  if (url.pathname === "/v1/jobs" && req.method === "GET") return send({ jobs });
  if (url.pathname === "/v1/jobs" && req.method === "POST") {
    submissions++;
    const body = JSON.parse(raw);
    assert.deepEqual(body.course_ids, ["101"]);
    assert.equal(body.quota_confirmed, undefined);
    const job = {
      id: jobID, account_id: body.account_id, label: "Alpha Account",
      status: "queued", course_ids: body.course_ids, progress: {}, updated_at: 1700000000,
    };
    jobs.push(job);
    return send(job, 201);
  }
  const courses = url.pathname.match(/^\/v1\/accounts\/([a-f0-9]{32})\/courses$/);
  if (courses) return send({
    account_id: courses[1], state: "done", updated_at: 1700000000,
    courses: [{ id: "101", title: "Offline course", summary: {
      status: "ready", task_count: 2, completed_count: 0, remaining_count: 2, point_count: 2,
    } }],
  });
  const job = url.pathname.match(/^\/v1\/jobs\/([a-f0-9]{32})$/);
  if (job) return send(jobs.find((item) => item.id === job[1]) || {});
  res.writeHead(404, { "Content-Type": "application/json" });
  res.end(JSON.stringify({ error: "offline" }));
});
api.listen(0, "127.0.0.1");
await once(api, "listening");
let child;
let browser;
let log = "";
try {
  child = spawn(path.resolve(root, "..", "..", ".remote-deploy", "xingguang-auth-preview.exe"), [
    "-open=false", "-port", "0", "-data", path.join(temporary, "console"),
    "-backend-url", `http://127.0.0.1:${api.address().port}`, "-backend-token-file", tokenFile,
  ], {
    windowsHide: true, stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, XINGGUANG_OWNER_USERNAME: "owner", XINGGUANG_OWNER_PASSWORD: "fixture-passphrase-for-local-smoke" },
  });
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (chunk) => {
    log = (log + chunk.toString("utf8")).slice(-8192);
  });
  for (let i = 0; i < 100 && !/http:\/\/127\.0\.0\.1:\d+\//.test(log); i++) {
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  const match = log.match(/http:\/\/127\.0\.0\.1:\d+\//);
  assert.ok(match, log);
  const base = match[0];
  browser = await chromium.launch({
    headless: true,
    ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
      ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}),
  });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto(base);
  await page.waitForURL(/login\.html/);
  await page.locator("#login-username").fill("owner");
  await page.locator("#login-password").fill("fixture-passphrase-for-local-smoke");
  await page.locator("#login-submit").click();
  await page.locator("#overview-view").waitFor();
  assert.equal(await page.locator("#service-nav").isVisible(), true);
  assert.equal(await page.locator("#ai-windows-tab").isVisible(), true);
  assert.match(await page.locator("#session-user-name").innerText(), /最高管理员/);

  await page.locator("#service-nav").click();
  await page.locator("#users-tab").click();
  await page.locator("#add-user").click();
  await page.locator("#user-dialog[open]").waitFor();
  await page.locator("#user-username").fill("student");
  await page.locator("#user-password").fill("student-password");
  await page.locator("#user-credits").fill("1");
  await page.locator(`#user-account-options input[value="${accountA}"]`).waitFor();
  await page.locator(`#user-account-options input[value="${accountA}"]`).check();
  await page.locator("#save-user").click();
  await page.locator("#user-dialog").waitFor({ state: "hidden" });
  await page.locator("#users-list .user-card").filter({ hasText: "student" }).waitFor();
  await page.locator("#logout").click();
  await page.waitForURL(/login\.html/);

  await page.locator("#login-username").fill("student");
  await page.locator("#login-password").fill("student-password");
  await page.locator("#login-submit").click();
  await page.waitForTimeout(1200);
  assert.equal(new URL(page.url()).pathname, "/", `student login did not reach console: ${page.url()}`);
  const state = await page.evaluate(() => ({
    title: document.title,
    body: document.body.innerText.slice(0, 400),
    overviewHidden: document.querySelector("#overview-view")?.hidden,
    view: document.querySelector("#view-title")?.textContent,
  }));
  assert.equal(await page.locator("#overview-view").isVisible(), true,
    `console did not render: ${errors.join(" | ")} ${JSON.stringify(state)}`);
  assert.equal(await page.locator("#service-nav").isVisible(), false);
  assert.equal(await page.locator("#ai-windows-tab").isVisible(), false);
  assert.equal(await page.locator("#bank-tab").isVisible(), false);
  assert.equal(await page.locator("#add-account").isVisible(), false);
  assert.match(await page.locator("#session-user-name").innerText(), /剩余 1 门/);
  await page.locator("#accounts-tab").click();
  assert.equal(await page.locator("#accounts-list .account-card").count(), 1);

  await page.locator("#tasks-tab").click();
  await page.locator("#add-job").click();
  await page.locator("#job-dialog[open]").waitFor();
  await page.locator("#course-list input[type=checkbox]").first().waitFor();
  await page.locator("#course-list input[type=checkbox]").first().check();
  page.once("dialog", (dialog) => dialog.dismiss());
  await page.locator("#create-job").click();
  assert.equal(submissions, 0);
  page.once("dialog", (dialog) => dialog.accept());
  await page.locator("#create-job").click();
  await page.locator("#job-dialog").waitFor({ state: "hidden" });
  assert.equal(submissions, 1);
  await page.waitForFunction(() => document.querySelector("#session-user-name").textContent.includes("剩余 0 门"));
  await page.screenshot({ path: path.join(output, "student-tasks.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1), false);
  await page.screenshot({ path: path.join(output, "student-mobile.png"), fullPage: true });
  assert.deepEqual(errors, []);
  await fs.writeFile(path.join(output, "result.json"), JSON.stringify({
    ownerLogin: true, userCreated: true, accountAssigned: true, roleMenuIsolated: true,
    quotaConfirmation: true, creditsDeducted: true, submissionCount: submissions,
    horizontalOverflow: false,
  }, null, 2));
  console.log(JSON.stringify({ ok: true, output, submissions }, null, 2));
} finally {
  if (browser) await browser.close();
  if (child) {
    child.kill();
    await Promise.race([once(child, "exit"), new Promise((resolve) => setTimeout(resolve, 2000))]);
  }
  await new Promise((resolve) => { api.closeAllConnections(); api.close(resolve); });
  await new Promise((resolve) => setTimeout(resolve, 200));
  await fs.rm(temporary, { recursive: true, force: true }).catch(() => {});
}
