import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../internal/server/static/session-ui.js", import.meta.url), "utf8");

async function boot(session) {
  const elements = new Map();
  const element = (selector) => {
    if (!elements.has(selector)) elements.set(selector, {
      hidden: false, textContent: "", title: "", addEventListener() {},
    });
    return elements.get(selector);
  };
  const ownerFeatures = [element("#users-tab"), element("#connection-tab")];
  const redirects = [];
  const context = vm.createContext({
    document: {
      body: { classList: { toggle() {} } },
      querySelector: element,
      querySelectorAll: () => ownerFeatures,
    },
    location: { replace: (url) => redirects.push(url) },
    fetch: async () => ({ ok: true, status: 200, json: async () => session }),
  });
  vm.runInContext(source, context);
  await vm.runInContext("currentUserPromise", context);
  return { elements, redirects, context };
}

test("local session opens owner features and hides website login controls", async () => {
  const result = await boot({ user: { username: "local", role: "owner" }, login_required: false });
  assert.deepEqual(result.redirects, []);
  for (const id of ["logout", "sidebar-logout", "change-password", "sidebar-change-password", "users-tab"]) {
    assert.equal(result.elements.get(`#${id}`).hidden, true, id);
  }
  assert.equal(result.elements.get("#connection-tab").hidden, false);
  assert.match(result.elements.get("#session-user-name").textContent, /免登录/);
  assert.equal(vm.runInContext("currentUser.login_required", result.context), false);
});

test("authenticated owner retains user management and login controls", async () => {
  const result = await boot({ user: { username: "owner", role: "owner" }, login_required: true });
  for (const id of ["logout", "sidebar-logout", "change-password", "sidebar-change-password", "users-tab"]) {
    assert.equal(result.elements.get(`#${id}`).hidden, false, id);
  }
  assert.match(result.elements.get("#session-user-name").textContent, /最高管理员/);
});

test("older session responses keep the authenticated behavior", async () => {
  const result = await boot({ user: { username: "member", role: "user", credits: 2 } });
  assert.equal(result.elements.get("#users-tab").hidden, true);
  assert.equal(result.elements.get("#connection-tab").hidden, true);
  assert.equal(result.elements.get("#logout").hidden, false);
  assert.match(result.elements.get("#session-user-name").textContent, /2 门课程/);
});
