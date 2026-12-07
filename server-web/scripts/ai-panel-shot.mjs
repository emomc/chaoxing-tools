/* Screenshot the AI channel / image API panels in 连接设置 for both phone and desktop widths.
 *
 *   node scripts/ai-panel-shot.mjs [output-dir]
 */
import fs from "node:fs/promises";
import path from "node:path";
import { createRequire } from "node:module";
import { launchBrowser, startConsoleStub } from "./mobile-fixtures.mjs";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright-core");
const output = path.resolve(process.argv[2] || "ai-panel-shot");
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
    if (mobile) {
      await page.evaluate(() => consoleSelectView("connection"));
    } else {
      await page.locator("#service-nav").click();
    }
    await page.waitForTimeout(600);
    const panel = page.locator("#ai-vision-provider-panel");
    await panel.scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    await panel.screenshot({ path: path.join(output, `${name}-vision-provider.png`) });
    await page.locator("#ai-channel-title").scrollIntoViewIfNeeded();
    await page.waitForTimeout(200);
    await page.locator("#ai-channel-switch").screenshot({ path: path.join(output, `${name}-channel.png`) });
    const state = await page.evaluate(() => ({
      direct: document.querySelector("#ai-vision-direct")?.checked ?? null,
      fallback: document.querySelector("#ai-vision-fallback")?.checked ?? null,
      model: document.querySelector("#ai-vision-provider-model")?.placeholder ?? "",
      note: document.querySelector("#ai-channel-note")?.textContent ?? "",
    }));
    shots.push({ name, ...state, errors });
    await context.close();
  }
  console.log(JSON.stringify({ ok: true, shots, output }));
} finally {
  await browser.close();
  await stub.close();
}
