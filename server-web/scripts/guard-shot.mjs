/* Screenshot the video progress guard card in 拟人节奏 for both phone and desktop widths.
 *
 *   node scripts/guard-shot.mjs [output-dir]
 */
import fs from "node:fs/promises";
import path from "node:path";
import { createRequire } from "node:module";
import { launchBrowser, startConsoleStub } from "./mobile-fixtures.mjs";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright-core");
const output = path.resolve(process.argv[2] || "guard-shot");
await fs.mkdir(output, { recursive: true });

const stub = await startConsoleStub();
const browser = await launchBrowser(chromium);
const shots = [];
try {
  for (const [name, viewport, mobile] of [
    ["phone", { width: 390, height: 844 }, true],
    ["desktop", { width: 1280, height: 900 }, false],
  ]) {
    const context = await browser.newContext({ viewport, isMobile: mobile, hasTouch: mobile, deviceScaleFactor: 2 });
    await context.route("**/*", (route) => new URL(route.request().url()).origin === stub.origin
      ? route.continue() : route.abort());
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(stub.origin, { waitUntil: "networkidle" });
    await page.waitForFunction(() => typeof backendConnected !== "undefined" && backendConnected);
    await page.evaluate(() => consoleSelectView("pacing"));
    await page.waitForTimeout(700);
    const card = page.locator("#pacing-view .guard-card");
    await card.scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    await card.screenshot({ path: path.join(output, `${name}-guard.png`) });
    const state = await page.evaluate(() => ({
      speed: document.querySelector("#guard-max-speed")?.value ?? "",
      quiet: document.querySelector("#guard-quiet-hours")?.checked ?? null,
      autoPause: document.querySelector("#guard-rollback-pause")?.checked ?? null,
      recheck: document.querySelector("#guard-recheck")?.value ?? "",
      state: document.querySelector("#guard-state")?.textContent ?? "",
      note: document.querySelector("#guard-note")?.textContent ?? "",
      rollbacks: document.querySelectorAll("#guard-rollback-list li").length,
      emptyHidden: document.querySelector("#guard-rollback-empty")?.hidden ?? null,
    }));
    shots.push({ name, ...state, errors });
    await context.close();
  }
  console.log(JSON.stringify({ ok: true, shots, output }));
} finally {
  await browser.close();
  await stub.close();
}
