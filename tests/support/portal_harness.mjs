// Runs the portal page's own script (src/handover/web/static/app.js) under node, with a
// stand-in for the browser: a fake `fetch` that answers from the test's table, a fake
// document that holds only the elements the test names, and an EventSource that does
// nothing. The test passes JSON on stdin and reads JSON from stdout:
//   {"api": {"/api/portal/x": {...}}, "elements": ["#id"], "steps": [["applyScene", {...}]],
//    "settle_ms": 1500, "pick": ["page", "run.run_id"]}
// It prints {"calls": [every path fetched], "scrolled": [selectors scrolled to],
//            "opened": [selectors opened], "state": {picked values},
//            "results": [the return value of each "call" entry, in order],
//            "windowScrolls": [{x, y} for each window.scrollTo]}.
import fs from "node:fs";
import vm from "node:vm";

const appPath = process.argv[2];
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const started = Date.now();
const calls = [];
const scrolled = [];
const windowScrolls = [];
const sandbox = {
  console, setTimeout, clearTimeout, setInterval: () => 0, URLSearchParams, Date, JSON,
  Promise, Set, Math, Object, Array, Number, String, Error,
  location: { hash: "" },
  EventSource: class { addEventListener() {} close() {} },
  window: { addEventListener() {}, scrollTo(x, y) { windowScrolls.push({ x, y }); },
    Alpine: { data(name, make) { sandbox.__make = make; } } },
  document: {
    addEventListener(name, callback) { if (name === "alpine:init") sandbox.__init = callback; },
    querySelector(selector) {
      // An element is a selector, or {selector, visible_after_ms}: drawn but hidden until then.
      const found = (input.elements || []).find((e) => (e.selector || e) === selector);
      if (!found) return null;
      const visible = Date.now() - started >= (found.visible_after_ms || 0);
      return {
        offsetParent: visible ? {} : null,
        getClientRects: () => (visible ? [{}] : []),
        scrollIntoView(options) { scrolled.push({ selector, options: options || null, visible }); },
      };
    },
  },
  fetch: async (path) => {
    calls.push(path);
    // "failing": paths that answer 404, such as a report that is not built yet.
    if ((input.failing || []).includes(path)) {
      return { ok: false, json: async () => ({ detail: "not found" }), statusText: "Not Found" };
    }
    const body = (input.api || {})[path] ?? {};
    return { ok: true, json: async () => body, statusText: "OK" };
  },
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(appPath, "utf8"), sandbox);
sandbox.__init();
const page = sandbox.__make();
page.me = { is_hr: true, employee_id: "E021" };
page.$nextTick = (callback) => { if (callback) callback(); return Promise.resolve(); };
page.$refs = {};
Object.assign(page, input.state || {});
// The step ["useApi", {...}] swaps answers in the fake API table, so a test can show the
// server's state before and after a write.
page.useApi = (table) => { input.api = { ...(input.api || {}), ...table }; };
for (const [method, ...args] of input.steps || []) {
  await page[method](...args);
  await new Promise((resolve) => setTimeout(resolve, 20));
}
await new Promise((resolve) => setTimeout(resolve, input.settle_ms ?? 1500));
const pick = (path) => {
  if (path.endsWith("()")) return page[path.slice(0, -2)]();
  return path.split(".").reduce((value, key) => (value == null ? value : value[key]), page);
};
const state = {};
for (const path of input.pick || []) state[path] = pick(path);
// "call": [["helper", arg, ...]] runs a view helper with arguments and returns its results in
// order, so a test can check what the page would write for a given value.
const results = (input.call || []).map(([name, ...args]) => page[name](...args));
process.stdout.write(JSON.stringify({ calls, scrolled, windowScrolls, state, results }));
