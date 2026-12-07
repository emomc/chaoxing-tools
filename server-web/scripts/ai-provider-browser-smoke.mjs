import assert from "node:assert/strict";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright-core");
const staticDir = fileURLToPath(new URL("../internal/server/static/", import.meta.url));
const output = path.resolve(process.argv[2] || "ai-provider-ui-check");
await fs.mkdir(output, { recursive: true });

const providerStatus = {
  configured: true, editable: true, source: "console",
  endpoint: "https://api.example.com/v1", protocol: "responses",
  model: "text-model", model_fallbacks: [], vision_model: "",
  timeout: 240, has_key: true, key_source: "console",
};
const conversations = [
  {
    id: 42, created_at: Math.floor(Date.now() / 1000), job_id: "a".repeat(32),
    channel: "api", protocol: "responses", model: "text-model", route: "text", stage: "",
    prompt: "QUESTION_DATA: 2 + 2 = ?\nOPTIONS: A)3 B)4", response: '{"Answer":["B"]}',
    prompt_chars: 34, response_chars: 15, images: 0, status: "ok", error: "",
    elapsed_ms: 1840, truncated: 0,
  },
  {
    id: 41, created_at: Math.floor(Date.now() / 1000) - 30, job_id: "",
    channel: "web", protocol: "chat", model: "deepseek-search", route: "vision", stage: "solve",
    prompt: "QUESTION_DATA: 图片题\nOPTIONS: A)甲 B)乙", response: "",
    prompt_chars: 28, response_chars: 0, images: 1, status: "error",
    error: "AI_RATE_LIMITED", elapsed_ms: 9200, truncated: 0,
  },
];
const providerSaves = [];
let savedProvider = { ...providerStatus };

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://127.0.0.1");
    const send = (status, data) => {
      res.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(data));
    };
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const body = raw ? JSON.parse(raw) : {};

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
    if (url.pathname === "/api/backend") {
      send(200, { configured: true, url: "http://127.0.0.1:3100" });
      return;
    }
    const api = url.pathname.replace(/^\/api\/backend/, "");
    switch (api) {
      case "/health":
        send(200, {
          status: "ok", max_workers: 30, jobs: {}, answers: {}, storage: { engine: "sqlite" },
          ai_channel: savedProvider.configured ? "api" : "web",
          ai_api_configured: savedProvider.configured,
          ai_api_model: savedProvider.model, ai_api_vision_model: savedProvider.vision_model,
          ai_api_protocol: savedProvider.protocol, ai_api_source: savedProvider.source,
        });
        return;
      case "/ai/provider":
        if (req.method === "PUT") {
          providerSaves.push(body);
          savedProvider = {
            ...savedProvider, configured: true, source: "console",
            endpoint: body.endpoint || savedProvider.endpoint,
            protocol: body.protocol || savedProvider.protocol,
            model: body.model || savedProvider.model,
            vision_model: body.vision_model ?? savedProvider.vision_model,
            model_fallbacks: body.model_fallbacks || [],
            timeout: body.timeout || savedProvider.timeout,
            has_key: body.clear_key ? false : savedProvider.has_key || Boolean(body.api_key),
          };
        }
        send(200, savedProvider);
        return;
      case "/ai/models":
        send(200, {
          protocol: savedProvider.protocol,
          models: [{ id: "text-model" }, { id: "vision-model" }],
        });
        return;
      case "/ai/test":
        assert.equal(req.method, "POST");
        assert.deepEqual(body, {});
        send(200, {
          ok: true, model: savedProvider.model, elapsed_ms: 1840,
          reply: '{"Answer":["B"]}',
        });
        return;
      case "/ai/conversations":
        if (url.searchParams.get("after")) {
          send(200, { conversations: [], latest: conversations[0].id, retention: 500 });
          return;
        }
        send(200, { conversations, latest: conversations[0].id, retention: 500 });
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
      default:
        break;
    }
    if (url.pathname === "/api/ai-windows") {
      send(200, { windows: [] });
      return;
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

    await page.evaluate(() => consoleSelectView("connection"));
    await page.waitForFunction(
      () => document.querySelector("#ai-provider-status")?.textContent.includes("已就绪"),
    );
    assert.equal(await page.locator("#ai-provider-endpoint").inputValue(),
      "https://api.example.com/v1");
    assert.equal(await page.locator("#ai-provider-key").getAttribute("type"), "password");
    assert.equal(await page.locator("#ai-provider-key").inputValue(), "");
    assert.match(await page.locator("#ai-provider-key").getAttribute("placeholder"), /已保存/);
    assert.equal(await page.locator("#ai-protocol-responses").getAttribute("aria-pressed"), "true");

    await page.locator("#ai-provider-fetch").click();
    await page.waitForFunction(
      () => document.querySelectorAll("#ai-provider-models option").length === 2,
    );
    assert.match(await page.locator("#ai-provider-result").textContent(), /已获取 2 个模型/);

    await page.selectOption("#ai-provider-model", "vision-model").catch(async () => {
      await page.locator("#ai-provider-model").fill("vision-model");
    });
    await page.locator("#ai-provider-test").click();
    await page.waitForFunction(
      () => document.querySelector("#ai-provider-result")?.textContent.includes("测试成功"),
    );
    assert.match(await page.locator("#ai-provider-result").textContent(),
      /测试成功 · (?:text|vision)-model · 1\.8 秒/);

    await page.locator("#ai-protocol-responses").click();
    await page.locator("#ai-provider-save").click();
    await page.waitForFunction(
      () => document.querySelector("#ai-provider-result")?.textContent.includes("已保存"),
    );
    const save = providerSaves.at(-1);
    assert.equal(save.protocol, "responses");
    assert.equal(save.model, "vision-model");
    assert.equal("api_key" in save, false, "an empty key input must not overwrite the stored key");
    await page.waitForFunction(
      () => document.querySelector("#ai-channel-api")?.getAttribute("aria-pressed") === "true"
      || document.querySelector("#ai-channel-status")?.textContent.includes("Responses API"),
    );

    await page.evaluate(() => consoleSelectView("ai-chat"));
    await page.waitForFunction(() => document.querySelectorAll("#ai-chat-list li").length === 2);
    const items = await page.evaluate(() => [...document.querySelectorAll("#ai-chat-list li")]
      .map((node) => ({ status: node.dataset.status, text: node.textContent })));
    assert.match(items[0].text, /API AI · Responses API/);
    assert.match(items[0].text, /text-model/);
    assert.match(items[0].text, /QUESTION_DATA: 2 \+ 2/);
    assert.match(items[0].text, /\{"Answer":\["B"\]\}/);
    assert.match(items[0].text, /1\.8 秒/);
    assert.equal(items[0].status, "ok");
    assert.match(items[1].text, /网页 AI · Chat Completions/);
    assert.match(items[1].text, /AI_RATE_LIMITED/);
    assert.match(items[1].text, /1 张图片/);
    assert.equal(items[1].status, "error");
    await page.locator("#ai-chat-list li").first().locator("details").first().click();
    assert.ok(await page.locator("#ai-chat-list li").first().locator("pre").first().isVisible(),
      "the request block must expand on click");
    assert.equal(await page.locator("#ai-chat-state").textContent(), "实时更新");
    await page.waitForFunction(
      () => document.querySelector("#ai-chat-summary")?.textContent.includes("2 条"),
    );

    const layout = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth > innerWidth + 1,
      clipped: [...document.querySelectorAll("#ai-chat-view .ai-chat-item header span")]
        .filter((node) => node.getClientRects().length)
        .filter((node) => {
          const rect = node.getBoundingClientRect();
          return rect.left < -1 || rect.right > innerWidth + 1;
        }).length,
    }));
    assert.deepEqual(layout, { overflow: false, clipped: 0 });
    await page.screenshot({
      path: path.join(output, `ai-chat-${viewport.width}.png`), fullPage: true,
    });
    await page.evaluate(() => consoleSelectView("connection"));
    await page.waitForTimeout(150);
    await page.screenshot({
      path: path.join(output, `ai-provider-${viewport.width}.png`), fullPage: true,
      mask: [page.locator("#ai-provider-key")],
    });
    assert.deepEqual(errors, []);
    results.push(viewport.width);
    await context.close();
  }
  console.log(JSON.stringify({ ok: true, viewports: results, saves: providerSaves.length }));
} finally {
  await browser.close();
  server.close();
}
