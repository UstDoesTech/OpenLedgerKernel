// The accessibility check for the kernel's basic page (UI-01).
//
// It serves the real files in `ui/` under the real content security policy (read from the Rust
// source, so the two cannot drift), stands in for the API with a few fixed answers, drives the page
// in Chrome and runs axe-core in every state a person can reach: signed out, a failed sign-in, a
// locked-out sign-in, every one of the eight screens, the theme switched, and signed out again, in
// light and dark. Any violation fails it. It also walks the page with the keyboard alone, through
// the header controls, the menu and a screen, and checks that focus is visible.
//
// It prints counts, and the rule names of any violation. Nothing it uses is a real credential.

import { existsSync, readFileSync } from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..", "..");
const axeSource = readFileSync(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");

const policy = readFileSync(join(root, "crates/api/src/ui.rs"), "utf8").match(
  /CONTENT_SECURITY_POLICY: &str = "([^"]+)"/,
)?.[1];
if (!policy) throw new Error("the content security policy is not in crates/api/src/ui.rs");

const files = {
  "/ui": ["index.html", "text/html; charset=utf-8"],
  "/ui/": ["index.html", "text/html; charset=utf-8"],
  "/ui/app.js": ["app.js", "text/javascript; charset=utf-8"],
  "/ui/style.css": ["style.css", "text/css; charset=utf-8"],
  "/ui/money.js": ["money.js", "text/javascript; charset=utf-8"],
  "/ui/currencies.js": ["currencies.js", "text/javascript; charset=utf-8"],
};

const USER = "user@example.test";
const RIGHT = "the right password";
const TOKEN = "not-a-real-token";
let ready = true;
let accountsMode = "none";
let cellMode = "full";
let entriesMode = "one";
let transferMode = "ok";
// Whether this cell runs the payment simulator, and where the one payment is.
let payMode = "off";
let keyboardControls = 0;
let payState = "sent";
const payBodies = [];
const seenKeys = new Set();
const sentKeys = [];

function readBody(req) {
  return new Promise((done) => {
    let text = "";
    req.on("data", (c) => (text += c));
    req.on("end", () => done(text));
  });
}

const server = http.createServer(async (req, res) => {
  const path = req.url.split("?")[0];
  const page = files[path];
  if (req.method === "GET" && page) {
    res.writeHead(200, {
      "content-type": page[1],
      "content-security-policy": policy,
      "cache-control": "no-store",
    });
    res.end(readFileSync(join(root, "ui", page[0])));
  } else if (req.method === "GET" && path === "/__ready/off") {
    ready = false;
    res.writeHead(204);
    res.end();
  } else if (req.method === "GET" && path === "/__ready/on") {
    ready = true;
    res.writeHead(204);
    res.end();
  } else if (req.method === "GET" && path.startsWith("/__accounts/")) {
    accountsMode = path.split("/")[2];
    res.writeHead(204);
    res.end();
  } else if (req.method === "GET" && path.startsWith("/__transfers/")) {
    transferMode = path.split("/")[2];
    res.writeHead(204);
    res.end();
  } else if (req.method === "GET" && path.startsWith("/__pay/")) {
    payMode = path.split("/")[2];
    res.writeHead(204);
    res.end();
  } else if (req.method === "GET" && path.startsWith("/__paystate/")) {
    payState = path.split("/")[2];
    res.writeHead(204);
    res.end();
  } else if (req.method === "GET" && path.startsWith("/__entries/")) {
    entriesMode = path.split("/")[2];
    res.writeHead(204);
    res.end();
  } else if (req.method === "GET" && path === "/v1/journals/jr_test1") {
    res.writeHead(200, { "content-type": "application/json", "ledger-as-of": "2026-12-09T14:30:05Z" });
    res.end(
      JSON.stringify({
        journal_id: "jr_test1",
        type: "transfer",
        state: "posted",
        value_date: "2026-12-09",
        posted_at: "2026-12-09T14:30:00Z",
        held_at: "cell-test",
        entries: [
          { account_id: "acc_test1", side: "debit", amount: { minor: -2500, currency: "GBP" } },
          { account_id: "acc_test2", side: "credit", amount: { minor: 2500, currency: "GBP" } },
        ],
      }),
    );
  } else if (req.method === "GET" && path.startsWith("/v1/journals/")) {
    res.writeHead(500, { "content-type": "application/json" });
    res.end(JSON.stringify({ title: "jr_leaky went wrong" }));
  } else if (req.method === "GET" && path.startsWith("/__cell/")) {
    cellMode = path.split("/")[2];
    res.writeHead(204);
    res.end();
  } else if (req.method === "GET" && path === "/healthz" && cellMode === "minimal") {
    // A cell that supplies none of the optional fields: only its name and status.
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ cell: "cell-min", status: "ok" }));
  } else if (req.method === "GET" && path === "/healthz") {
    res.writeHead(ready ? 200 : 503, { "content-type": "application/json" });
    res.end(
      JSON.stringify({
        cell: "cell-test",
        status: ready ? "ok" : "draining",
        accounts_homed: 2,
        leases_held: 2,
        draining: !ready,
      }),
    );
  } else if (
    (path.startsWith("/v1/accounts") || path === "/v1/transfers" || path.startsWith("/v1/payments")) &&
    req.headers.authorization !== `Bearer ${TOKEN}`
  ) {
    res.writeHead(401, { "content-type": "application/json" });
    res.end(JSON.stringify({ code: "unauthenticated" }));
  } else if (req.method === "POST" && path === "/v1/transfers") {
    const body = JSON.parse((await readBody(req)) || "{}");
    const key = req.headers["idempotency-key"];
    if (!key) {
      res.writeHead(400, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "no key" }));
    } else if (transferMode === "decline") {
      res.writeHead(422, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "declined for acc_secret" }));
    } else if (body.payee_account_id === "acc_declined") {
      // The server's own words can carry an identifier. The page must not show them.
      res.writeHead(422, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "acc_declined has too little", detail: "acc_declined" }));
    } else {
      const replayed = seenKeys.has(key);
      seenKeys.add(key);
      sentKeys.push(key);
      res.writeHead(201, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          journal_id: "jr_test1",
          status: "posted",
          payer_account_id: body.payer_account_id,
          payee_account_id: body.payee_account_id,
          amount: body.amount,
          watermarks: [
            { cell: "cell-test", watermark: 7 },
            { cell: "cell-other", watermark: 3 },
          ],
          replayed,
        }),
      );
    }
  } else if (req.method === "POST" && path === "/v1/payments") {
    const body = JSON.parse((await readBody(req)) || "{}");
    payBodies.push(body);
    if (!req.headers["idempotency-key"]) {
      res.writeHead(400, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "no key" }));
    } else if (body.payee?.account_number === "00000000") {
      // The server's own words can carry an identifier. The page must not show them.
      res.writeHead(422, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "acc_test1 has too little", detail: "acc_test1" }));
    } else {
      res.writeHead(201, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          payment_id: "pay_test1",
          state: payState,
          payer_account_id: body.payer_account_id,
          amount: body.amount,
          journal_id: "jr_pay1",
          ...(payState === "returned" ? { return_journal_id: "jr_payback1" } : {}),
          watermark: 7,
          replayed: false,
        }),
      );
    }
  } else if (req.method === "GET" && path === "/v1/payments/pay_test1") {
    res.writeHead(200, { "content-type": "application/json", "ledger-as-of": "2026-12-09T15:00:00Z" });
    res.end(
      JSON.stringify({
        payment_id: "pay_test1",
        state: payState,
        payer_account_id: "acc_test1",
        amount: { minor: 2500, currency: "GBP" },
        journal_id: "jr_pay1",
        ...(payState === "returned" ? { return_journal_id: "jr_payback1" } : {}),
      }),
    );
  } else if (req.method === "POST" && path.startsWith("/v1/payments/") && path.endsWith("/simulate")) {
    const body = JSON.parse((await readBody(req)) || "{}");
    if (payMode !== "sim") {
      res.writeHead(403, { "content-type": "application/json" });
      res.end(JSON.stringify({ code: "simulator_off", title: "acc_test1 is off" }));
    } else if (path !== "/v1/payments/pay_test1/simulate") {
      res.writeHead(404, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "no such payment" }));
    } else if ((body.outcome === "return" && payState === "settled") || (body.outcome === "settle" && payState === "returned")) {
      res.writeHead(409, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "acc_test1 cannot move" }));
    } else {
      payState = body.outcome === "settle" ? "settled" : "returned";
      res.writeHead(200, { "content-type": "application/json", "ledger-as-of": "2026-12-09T15:01:00Z" });
      res.end(
        JSON.stringify({
          payment_id: "pay_test1",
          state: payState,
          payer_account_id: "acc_test1",
          amount: { minor: 2500, currency: "GBP" },
          journal_id: "jr_pay1",
          ...(payState === "returned" ? { return_journal_id: "jr_payback1" } : {}),
        }),
      );
    }
  } else if (req.method === "POST" && path === "/v1/accounts") {
    const body = JSON.parse((await readBody(req)) || "{}");
    if (!req.headers["idempotency-key"]) {
      res.writeHead(400, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "no key" }));
    } else if (body.currency === "XXX") {
      // The server's own words can carry an identifier. The page must not show them.
      res.writeHead(400, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "acc_secretword is not allowed", detail: "acc_secretword" }));
    } else {
      res.writeHead(201, { "content-type": "application/json" });
      const second = body.overdraft_limit?.minor === 0;
      res.end(JSON.stringify({ account_id: second ? "acc_test2" : "acc_test1", currency: body.currency, status: "open" }));
    }
  } else if (req.method === "GET" && path === "/v1/accounts" && req.headers.authorization === `Bearer ${TOKEN}`) {
    if (accountsMode === "fail") {
      res.writeHead(500, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "acc_leaky went wrong" }));
    } else {
      const home = { cell: "cell-test", epoch: 1 };
      const some = [
        { account_id: "acc_test1", product: "current", currency: "GBP", status: "open", home },
        { account_id: "acc_test2", product: "current", currency: "JPY", status: "open", home: { cell: "cell-other", epoch: 1 } },
      ];
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ accounts: accountsMode === "some" ? some : [] }));
    }
  } else if (req.method === "GET" && path.startsWith("/v1/accounts/")) {
    const [, , , id, rest] = path.split("/");
    if (rest === "entries" && (id === "acc_test1" || id === "acc_test2")) {
      const at = new Date().toISOString().replace(/\.[0-9]+Z$/, "Z");
      const one = id === "acc_test1";
      res.writeHead(200, { "content-type": "application/json" });
      if (entriesMode === "many" && one) {
        // 25 journals, oldest first, a minute apart, ending now.
        const items = [];
        for (let i = 0; i < 25; i += 1) {
          const t = new Date(Date.now() - (25 - i) * 60000).toISOString().replace(/\.[0-9]+Z$/, "Z");
          items.push({
            entry_id: `ent_n${i}`,
            journal_id: `jr_n${String(i).padStart(2, "0")}`,
            account_id: id,
            epoch: 1,
            seq: i + 1,
            side: "debit",
            amount: { minor: -100 - i, currency: "GBP" },
            posted_at: t,
          });
        }
        res.end(JSON.stringify({ items }));
        return;
      }
      res.end(
        JSON.stringify({
          items: [
            {
              entry_id: `ent_${id}`,
              journal_id: "jr_test1",
              account_id: id,
              epoch: 1,
              seq: 1,
              side: one ? "debit" : "credit",
              amount: one ? { minor: -2500, currency: "GBP" } : { minor: 5000, currency: "JPY" },
              posted_at: at,
            },
          ],
        }),
      );
    } else if (id === "acc_broken") {
      res.writeHead(500, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "acc_broken blew up" }));
    } else if (id === "acc_test2" && rest === "balances") {
      const m = (minor) => ({ minor, currency: "JPY" });
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ account_id: id, posted: m(5000), held: m(0), available: m(5000), arranged_overdraft: m(0) }));
    } else if (id === "acc_test2") {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ account_id: id, currency: "JPY", status: "open", home: { cell: "cell-test", epoch: 1 } }));
    } else if (id === "acc_missing") {
      res.writeHead(404, { "content-type": "application/json" });
      res.end(JSON.stringify({ title: "acc_missing was not found" }));
    } else if (id !== "acc_test1") {
      res.writeHead(404);
      res.end();
    } else if (rest === "balances") {
      const m = (minor) => ({ minor, currency: "GBP" });
      res.writeHead(200, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          account_id: id,
          posted: m(12345),
          held: m(2000),
          available: m(60345),
          arranged_overdraft: m(50000),
        }),
      );
    } else {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          account_id: id,
          currency: "GBP",
          status: "open",
          home: { cell: "cell-test", epoch: 1 },
        }),
      );
    }
  } else if (req.method === "POST" && path === "/v1/sessions") {
    const body = JSON.parse((await readBody(req)) || "{}");
    if (body.username === "locked@example.test") {
      res.writeHead(429, { "content-type": "application/json" });
      res.end(JSON.stringify({ code: "too_many_attempts" }));
    } else if (body.username === USER && body.password === RIGHT) {
      res.writeHead(201, { "content-type": "application/json" });
      res.end(JSON.stringify({ token: TOKEN, expires_in: 1800, principal: "usr_test" }));
    } else {
      res.writeHead(401, { "content-type": "application/json" });
      res.end(JSON.stringify({ code: "invalid_credentials" }));
    }
  } else if (req.method === "POST" && path === "/v1/sessions:end") {
    res.writeHead(204);
    res.end();
  } else {
    res.writeHead(404);
    res.end();
  }
});
await new Promise((ready) => server.listen(0, "127.0.0.1", ready));
const base = `http://127.0.0.1:${server.address().port}`;

// Puppeteer does not search the path, so find the browser here: CHROME_PATH, or the first of the
// usual names in a directory on PATH.
function findBrowser() {
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH;
  const names = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"];
  for (const dir of (process.env.PATH || "").split(":")) {
    for (const name of names) {
      if (dir && existsSync(join(dir, name))) return join(dir, name);
    }
  }
  throw new Error("no Chrome found: set CHROME_PATH to its full path");
}

const browser = await puppeteer.launch({
  executablePath: findBrowser(),
  headless: true,
  args: ["--no-sandbox", "--disable-gpu"],
});

const problems = [];
let states = 0;
let violations = 0;
let others = 0;

async function audit(page, name) {
  states += 1;
  await page.evaluate(axeSource);
  const result = await page.evaluate(() => axe.run(document));
  for (const v of result.violations) {
    violations += v.nodes.length;
    problems.push(`${name}: ${v.id} (${v.nodes.length})`);
  }
}

async function type(page, selector, text) {
  await page.focus(selector);
  await page.keyboard.type(text);
}

const axeProblems = () => problems.filter((p) => /\(\d+\)$/.test(p)).length;
try {
  for (const scheme of ["light", "dark"]) {
    const page = await browser.newPage();
    await browser.defaultBrowserContext().overridePermissions(base, ["clipboard-read", "clipboard-write"]);
    await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: scheme }]);
    page.on("console", (m) => {
      if (/content security policy/i.test(m.text())) problems.push(`${scheme}: ${m.text()}`);
    });
    page.on("pageerror", (e) => problems.push(`${scheme}: page error ${e.message}`));
    await page.goto(`${base}/ui`);
    await page.waitForFunction(() => document.getElementById("cell").textContent.includes("cell-test"));
    await audit(page, `${scheme} signed out`);
    if (!(await page.$eval("#cell-pill", (e) => e.textContent)).includes("Ready")) {
      problems.push(`${scheme}: the header did not say the cell is ready`);
    }
    // The theme button works before sign-in: it flips the page to the other theme and back.
    const colour = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const before = await colour();
    await page.click("#theme");
    if ((await colour()) === before) problems.push(`${scheme}: the theme button did not change the colours`);
    await audit(page, `${scheme} signed out, other theme`);
    await page.click("#theme");
    if ((await colour()) !== before) problems.push(`${scheme}: the theme did not switch back`);

    // A failed sign-in, then a locked-out one.
    await type(page, "#username", USER);
    await type(page, "#password", "wrong");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => !document.getElementById("sign-in-error").hidden);
    await audit(page, `${scheme} failed sign-in`);
    await page.$eval("#username", (e) => (e.value = ""));
    await type(page, "#username", "locked@example.test");
    await type(page, "#password", "anything");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() =>
      document.getElementById("sign-in-error").textContent.includes("Too many"),
    );
    await audit(page, `${scheme} locked out`);

    // The keyboard alone: from the top, to the fields, the button, in and out.
    await page.reload();
    await page.waitForFunction(() => document.getElementById("cell").textContent.includes("cell-test"));
    const order = [];
    for (let i = 0; i < 4; i += 1) {
      await page.keyboard.press("Tab");
      order.push(await page.evaluate(() => document.activeElement.id));
      const outline = await page.evaluate(() => {
        const s = getComputedStyle(document.activeElement);
        return s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2;
      });
      if (!outline) problems.push(`${scheme}: no visible focus on ${order.at(-1)}`);
    }
    if (order.join() !== "theme,username,password,sign-in-button") {
      problems.push(`${scheme}: tab order was ${order.join()}`);
    }
    await page.focus("#username");
    await page.keyboard.type(USER);
    await page.keyboard.press("Tab");
    await page.keyboard.type(RIGHT);
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => !document.getElementById("signed-in").hidden);
    if ((await page.$eval("#who", (e) => e.textContent)) !== "usr_test") {
      problems.push(`${scheme}: the principal was not shown`);
    }
    if ((await page.evaluate(() => document.activeElement.id)) !== "overview-heading") {
      problems.push(`${scheme}: focus did not move to the overview heading`);
    }
    await page.click("#check");
    await page.waitForFunction(() => document.getElementById("ready").textContent.includes("ready"));
    await audit(page, `${scheme} signed in`);

    // Every screen: the menu item says where you are, the heading takes focus, and axe is clean.
    const said = (id) => page.$eval(`#${id}`, (e) => e.textContent);
    const visible = (id) => page.$eval(`#${id}`, (e) => !e.hidden);
    const waitFor = (id) => page.waitForFunction((i) => !document.getElementById(i).hidden, {}, id);
    const screens = ["overview", "accounts", "move", "activity", "pay", "products", "payees", "start"];
    const go = async (name) => {
      await page.click(`#nav-${name}`);
      await page.waitForFunction((n) => !document.getElementById(`screen-${n}`).hidden, {}, name);
    };
    for (const name of screens) {
      await go(name);
      const current = await page.$$eval('[aria-current="page"]', (els) => els.map((e) => e.id));
      if (current.join() !== `nav-${name}`) problems.push(`${scheme}: the menu marked ${current.join()} for ${name}`);
      const shown = await page.$$eval(".screen", (els) => els.filter((e) => !e.hidden).length);
      if (shown !== 1) problems.push(`${scheme}: ${shown} screens were showing for ${name}`);
      const heading = name === "overview" ? "overview-heading" : `screen-${name}-heading`;
      if ((await page.evaluate(() => document.activeElement.id)) !== heading) {
        problems.push(`${scheme}: focus did not move to the ${name} heading`);
      }
      await audit(page, `${scheme} screen ${name}`);
    }
    // The overview: empty (above), loaded with accounts and movements, a cell that sends only its
    // name and status, and a failed read.
    await go("overview");
    await page.waitForFunction(() => !document.getElementById("ov-accounts-empty").hidden);
    await fetch(`${base}/__accounts/some`);
    await page.click("#ov-refresh");
    await page.waitForFunction(() => document.querySelectorAll("#ov-accounts-rows tr").length === 2);
    await page.waitForFunction(() => document.querySelectorAll("#ov-moves-rows tr").length === 2);
    const ovText = await page.$eval("#screen-overview", (e) => e.innerText);
    for (const want of ["2 accounts", "603.45 GBP", "5,000 JPY", "-25.00 GBP", "Debit", "Credit", "Leases held", "2 of 2"]) {
      if (!ovText.includes(want)) problems.push(`${scheme}: the overview did not show ${want}`);
    }
    if (!(await page.$eval("#ov-accounts-empty", (e) => e.hidden))) problems.push(`${scheme}: the empty state stayed on`);
    await audit(page, `${scheme} overview: loaded`);
    await fetch(`${base}/__cell/minimal`);
    await page.click("#check");
    await page.waitForFunction(() => document.getElementById("cell").textContent.includes("cell-min"));
    const minimal = await page.$eval("#screen-overview", (e) => e.innerText);
    if (/undefined|NaN|null/.test(minimal) || minimal.includes("Leases held") || minimal.includes("of 2 accounts")) {
      problems.push(`${scheme}: a cell with no optional fields was shown with made-up details`);
    }
    if (!minimal.includes("This cell is ready.")) problems.push(`${scheme}: the minimal cell was not said to be ready`);
    await audit(page, `${scheme} overview: cell with no optional fields`);
    await fetch(`${base}/__cell/full`);
    await page.click("#check");
    await page.waitForFunction(() => !document.getElementById("ov-leases-row").hidden);
    await fetch(`${base}/__accounts/fail`);
    await page.click("#ov-refresh");
    await waitFor("ov-accounts-error");
    if ((await said("ov-accounts-error")).includes("acc_leaky")) problems.push(`${scheme}: the overview showed the server's words`);
    await audit(page, `${scheme} overview: failed`);
    await fetch(`${base}/__accounts/none`);
    await page.click("#ov-refresh");
    await page.waitForFunction(() => document.getElementById("ov-accounts-error").hidden);
    await page.click("#theme");
    await audit(page, `${scheme} overview, other theme`);
    await page.click("#theme");

    // The keyboard alone, backwards from the overview heading to the header, then forwards again:
    // the menu, the sign-out button and the theme button are all reachable, each with visible focus.
    await page.focus("#overview-heading");
    const back = [];
    for (let i = 0; i < 10; i += 1) {
      await page.keyboard.down("Shift");
      await page.keyboard.press("Tab");
      await page.keyboard.up("Shift");
      back.push(await page.evaluate(() => document.activeElement.id));
    }
    const wantBack = [...screens].reverse().map((n) => `nav-${n}`).concat(["sign-out", "theme"]);
    if (back.join() !== wantBack.join()) problems.push(`${scheme}: backwards tab order was ${back.join()}`);
    const forward = [];
    for (let i = 0; i < 10; i += 1) {
      await page.keyboard.press("Tab");
      forward.push(await page.evaluate(() => document.activeElement.id));
      const outline = await page.evaluate(() => {
        const s = getComputedStyle(document.activeElement);
        return s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2;
      });
      if (!outline) problems.push(`${scheme}: no visible focus on ${forward.at(-1)}`);
    }
    const wantForward = ["sign-out", ...screens.map((n) => `nav-${n}`), "check"];
    if (forward.join() !== wantForward.join()) problems.push(`${scheme}: forward tab order was ${forward.join()}`);
    // The menu works from the keyboard: Enter on an item opens its screen.
    await page.focus("#nav-accounts");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => !document.getElementById("screen-accounts").hidden);

    // The keyboard alone, through the Accounts screen.
    const stops = [];
    for (let i = 0; i < 8; i += 1) {
      await page.keyboard.press("Tab");
      stops.push(await page.evaluate(() => document.activeElement.id));
      const outline = await page.evaluate(() => {
        const s = getComputedStyle(document.activeElement);
        return s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2;
      });
      if (!outline) problems.push(`${scheme}: no visible focus on ${stops.at(-1)}`);
    }
    if (stops.join() !== "list-refresh,list-open,list-tour,currency,overdraft,open-button,account,read-button") {
      problems.push(`${scheme}: signed-in tab order was ${stops.join()}`);
    }

    // Your accounts: the empty state, a list of two with money in each currency, a copy, a failure.
    await go("accounts");
    await page.waitForFunction(() => !document.getElementById("list-empty").hidden);
    await audit(page, `${scheme} accounts: empty`);
    await fetch(`${base}/__accounts/some`);
    await page.click("#list-refresh");
    await page.waitForFunction(() => document.querySelectorAll("#account-cards .account-card").length === 2);
    if (!(await page.$eval("#list-empty", (e) => e.hidden))) problems.push(`${scheme}: the empty state stayed on a list`);
    const cards = await page.$$eval("#account-cards .account-card", (els) => els.map((e) => e.textContent));
    if (!cards[0].includes("acc_test1") || !cards[0].includes("123.45 GBP") || !cards[0].includes("603.45 GBP")) {
      problems.push(`${scheme}: the first card was ${cards[0]}`);
    }
    if (!cards[1].includes("5,000 JPY") || cards[1].includes("5000.")) {
      problems.push(`${scheme}: the second card did not show yen without decimals: ${cards[1]}`);
    }
    await audit(page, `${scheme} accounts: list`);
    await page.bringToFront();
    await page.click("#account-cards .account-card:nth-child(2) button");
    await page.waitForFunction(() => document.getElementById("copied").textContent !== "");
    if (!(await said("copied")).includes("copied.")) problems.push(`${scheme}: copy said: ${await said("copied")}`);
    if ((await page.evaluate(() => navigator.clipboard.readText())) !== "acc_test2") {
      problems.push(`${scheme}: the account number was not copied`);
    }
    await audit(page, `${scheme} accounts: copied`);
    await fetch(`${base}/__accounts/fail`);
    await page.click("#list-refresh");
    await waitFor("list-error");
    if ((await said("list-error")).includes("acc_leaky")) problems.push(`${scheme}: the server's words were shown in the list`);
    await audit(page, `${scheme} accounts: list failed`);
    await fetch(`${base}/__accounts/none`);
    await page.click("#list-refresh");
    await page.waitForFunction(() => document.getElementById("list-error").hidden);


    // Open an account: first a mistake caught at once, then one the server refuses, then it works.
    await page.$eval("#currency", (e) => (e.value = ""));
    await type(page, "#currency", "GB");
    await page.click("#open-button");
    await waitFor("open-error");
    await audit(page, `${scheme} open: currency mistake`);
    await page.$eval("#currency", (e) => (e.value = ""));
    await type(page, "#currency", "XXX");
    await page.click("#open-button");
    await page.waitForFunction(() => document.getElementById("open-error").textContent.includes("did not accept"));
    if ((await said("open-error")).includes("acc_secretword")) {
      problems.push(`${scheme}: the server's own words were shown`);
    }
    await audit(page, `${scheme} open: refused by the cell`);
    await page.$eval("#currency", (e) => (e.value = ""));
    await type(page, "#currency", "gbp");
    await page.$eval("#overdraft", (e) => (e.value = ""));
    await type(page, "#overdraft", "50000");
    await page.keyboard.press("Enter");
    await waitFor("opened");
    if ((await page.$eval("#account", (e) => e.value)) !== "acc_test1") {
      problems.push(`${scheme}: the new account number was not put in the box`);
    }
    if (await visible("open-error")) problems.push(`${scheme}: an old error was left showing`);
    await audit(page, `${scheme} open: account opened`);

    // Read it: the amounts are whole minor units and a currency, never a decimal.
    await page.focus("#account");
    await page.keyboard.press("Enter");
    await waitFor("account-view");
    const amounts = [];
    for (const id of ["b-posted", "b-held", "b-available", "b-overdraft"]) amounts.push(await said(id));
    // 12345 GBP is 123.45 GBP, with the whole minor units beneath it (D-32).
    const want = [
      "123.45 GBP 12345 GBP in minor units",
      "20.00 GBP 2000 GBP in minor units",
      "603.45 GBP 60345 GBP in minor units",
      "500.00 GBP 50000 GBP in minor units",
    ];
    if (amounts.join("|") !== want.join("|")) problems.push(`${scheme}: amounts were shown as ${amounts.join("|")}`);
    if (amounts.some((a) => /[£$€]/.test(a))) problems.push(`${scheme}: an amount has a currency symbol`);
    if ((await page.evaluate(() => document.activeElement.id)) !== "account-heading") {
      problems.push(`${scheme}: focus did not move to the account`);
    }
    await audit(page, `${scheme} read: account shown`);
    await page.$eval("#account", (e) => (e.value = ""));
    await type(page, "#account", "acc_missing");
    await page.keyboard.press("Enter");
    await waitFor("read-error");
    if (await visible("account-view")) problems.push(`${scheme}: an old account was left showing`);
    if ((await said("read-error")).includes("acc_missing")) {
      problems.push(`${scheme}: an identifier was repeated in an error`);
    }
    await audit(page, `${scheme} read: not found`);
    await page.$eval("#account", (e) => (e.value = ""));
    await type(page, "#account", "nope");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.getElementById("read-error").textContent.includes("starts with"));
    await audit(page, `${scheme} read: not an account number`);
    await page.$eval("#account", (e) => (e.value = ""));
    await type(page, "#account", "acc_broken");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.getElementById("read-error").textContent.includes("went wrong"));
    if ((await said("read-error")).includes("acc_broken")) problems.push(`${scheme}: a failed read repeated an identifier`);
    await audit(page, `${scheme} read: failed`);

    // Move money, in three steps: mistakes caught at once, a review, one the cell declines, back with
    // the details kept, a transfer, its repeat, and a changed amount with a key of its own.
    await go("move");
    const fill = async (id, text) => {
      await page.$eval(`#${id}`, (e) => (e.value = ""));
      await type(page, `#${id}`, text);
    };
    const focused = () => page.evaluate(() => document.activeElement.id);
    const onStep = async (id, heading, what) => {
      await waitFor(id);
      if ((await focused()) !== heading) problems.push(`${scheme}: focus did not move to ${what}`);
    };
    await fill("payer", "acc_test1");
    await fill("payee", "acc_test1");
    await fill("amount", "25.00");
    await page.click("#move-button");
    await waitFor("move-error");
    if (!(await said("move-error")).includes("two different")) problems.push(`${scheme}: same account not refused`);
    await audit(page, `${scheme} move: same account`);
    await fill("payee", "acc_test2");
    await fill("amount", "25.555");
    await page.click("#move-button");
    await page.waitForFunction(() => document.getElementById("move-error").textContent.includes("decimal places"));
    await audit(page, `${scheme} move: amount mistake`);
    await fill("amount", "2,500");
    await page.click("#move-button");
    await page.waitForFunction(() => document.getElementById("move-error").textContent.includes("No commas"));
    await fill("amount", "0.00");
    await page.click("#move-button");
    await page.waitForFunction(() => document.getElementById("move-error").textContent.includes("more than 0"));
    if (await visible("review")) problems.push(`${scheme}: a mistake reached the review step`);

    // Review, then a send the cell declines. The details stay on the review step.
    await fill("payee", "acc_declined");
    await fill("amount", "25.00");
    await page.click("#move-button");
    await onStep("review", "review-heading", "the review heading");
    if (await visible("move-error")) problems.push(`${scheme}: an old error was left showing`);
    if (await visible("step-details")) problems.push(`${scheme}: the details were still showing on review`);
    const reviewed = await page.$eval("#review", (e) => e.textContent);
    if (!reviewed.includes("acc_test1") || !reviewed.includes("acc_declined") || !reviewed.includes("25.00 GBP")) {
      problems.push(`${scheme}: the review did not show from, to and amount`);
    }
    await audit(page, `${scheme} move: review`);
    await page.click("#send-button");
    await page.waitForFunction(() => document.getElementById("send-error").textContent.includes("declined"));
    if ((await said("send-error")).includes("acc_declined") && !(await said("send-error")).includes("The cell declined")) {
      problems.push(`${scheme}: the server's own words were shown`);
    }
    if (await visible("moved")) problems.push(`${scheme}: a receipt was shown for a declined transfer`);
    await audit(page, `${scheme} move: declined by the cell`);
    // Back keeps what was typed.
    await page.click("#review-back");
    await onStep("step-details", "move-heading", "the details heading");
    const kept = await page.evaluate(() => [payer.value, payee.value, amount.value, document.getElementById("move-currency").value].join());
    if (kept !== "acc_test1,acc_declined,25.00,GBP") problems.push(`${scheme}: going back lost what was typed: ${kept}`);
    await audit(page, `${scheme} move: back to details`);

    // A good transfer: review, back, review again with the same key, then send.
    await fill("payee", "acc_test2");
    await page.keyboard.press("Enter");
    await onStep("review", "review-heading", "the review heading");
    const first = await said("key");
    if (!/^[0-9a-f-]{36}$/.test(first)) problems.push(`${scheme}: the request key was not made and shown`);
    await page.click("#review-back");
    await onStep("step-details", "move-heading", "the details heading");
    await page.click("#move-button");
    await onStep("review", "review-heading", "the review heading");
    if ((await said("key")) !== first) problems.push(`${scheme}: going back and forward changed the key`);
    await page.click("#send-button");
    await onStep("moved", "moved-heading", "the receipt heading");
    if ((await said("m-key")) !== first) problems.push(`${scheme}: the receipt showed a different key`);
    if ((await said("m-amount")) !== "25.00 GBP 2500 GBP in minor units" || !(await said("moved-repeat")).includes("was posted")) {
      problems.push(`${scheme}: the first transfer was not shown as posted`);
    }
    if ((await page.$$eval("#m-watermarks tr", (rows) => rows.length)) !== 2) {
      problems.push(`${scheme}: the watermarks were not listed`);
    }
    await audit(page, `${scheme} move: receipt`);
    // The same details again: the same key, and the cell says it is a repeat.
    await page.click("#move-again");
    await page.waitForFunction(() => document.getElementById("moved-repeat").textContent.includes("repeat of"));
    if ((await said("m-key")) !== first) problems.push(`${scheme}: sending again made a new key`);
    await audit(page, `${scheme} move: repeat`);
    // New transfer, a different amount: a key of its own, and not a repeat.
    await page.click("#move-new");
    await onStep("step-details", "move-heading", "the details heading");
    if (await visible("moved")) problems.push(`${scheme}: an old receipt was left showing`);
    await fill("payer", "acc_test1");
    await fill("payee", "acc_test2");
    await fill("amount", "1");
    await page.keyboard.press("Enter");
    await onStep("review", "review-heading", "the review heading");
    if ((await said("key")) === first) problems.push(`${scheme}: a changed amount kept the old key`);
    await page.click("#send-button");
    await onStep("moved", "moved-heading", "the receipt heading");
    if (!(await said("m-amount")).startsWith("1.00 GBP") || !(await said("moved-repeat")).includes("was posted")) {
      problems.push(`${scheme}: a changed amount was shown as a repeat`);
    }
    await audit(page, `${scheme} move: new transfer`);


    // Products: the list, then each Open button takes the person to the opening form with that kind
    // chosen and its starting values in the fields.
    await go("products");
    await audit(page, `${scheme} products: list`);
    for (const [product, currency, overdraft, name] of [
      ["plain", "GBP", "0", "Plain account"],
      ["overdraft", "GBP", "50000", "Account with an overdraft"],
      ["currency", "EUR", "0", "Account in another currency"],
    ]) {
      await go("products");
      await page.click(`.product-open[data-product="${product}"]`);
      await page.waitForFunction(() => !document.getElementById("screen-accounts").hidden);
      const got = await page.evaluate(() => [document.getElementById("currency").value, document.getElementById("overdraft").value, document.getElementById("open-chosen").textContent, document.activeElement.id].join("|"));
      if (!got.startsWith(`${currency}|${overdraft}|Chosen: ${name}`) || !got.endsWith("|currency")) {
        problems.push(`${scheme}: opening from ${product} gave ${got}`);
      }
      await audit(page, `${scheme} products: ${product} chosen`);
    }
    // Changing a field clears the note, because it no longer says what the form holds.
    await type(page, "#overdraft", "1");
    if ((await page.$eval("#open-chosen", (e) => e.textContent)) !== "") problems.push(`${scheme}: the chosen note stayed after an edit`);

    // The keyboard alone reaches every control on every screen: from the heading, Tab through the
    // screen and note each control that takes focus. Any visible, enabled control not reached fails.
    for (const name of screens) {
      await go(name);
      const wanted = await page.evaluate((n) => {
        const root = document.getElementById(`screen-${n}`);
        const found = [...root.querySelectorAll("button, input, select, textarea, a[href], [tabindex]:not([tabindex='-1'])")];
        const usable = found.filter((e) => !e.disabled && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== "hidden");
        // A group of radio buttons is one stop: Tab reaches the chosen one and the arrows move within.
        const keyOf = (e) => (e.type === "radio" ? `radio:${e.name}` : e);
        const seen = new Set();
        window.__wanted = usable.filter((e) => !seen.has(keyOf(e)) && seen.add(keyOf(e)));
        window.__group = (el) => window.__wanted.findIndex((w) => w === el || (w.type === "radio" && el.type === "radio" && w.name === el.name));
        return window.__wanted.length;
      }, name);
      const reached = new Set();
      for (let i = 0; i < wanted + 12; i += 1) {
        await page.keyboard.press("Tab");
        const index = await page.evaluate(() => window.__group(document.activeElement));
        if (index >= 0) reached.add(index);
        if (reached.size === wanted) break;
      }
      if (reached.size !== wanted) {
        const missed = await page.evaluate((r) => window.__wanted.map((e, i) => (r.includes(i) ? null : e.id || e.textContent.trim().slice(0, 20))).filter(Boolean), [...reached]);
        problems.push(`${scheme}: the keyboard did not reach ${missed.join(", ")} on ${name}`);
      }
      keyboardControls += wanted;
    }

    // Payees and limits: the empty list, a mistake, a saved payee shown masked, limits saved, a
    // payment refused over a limit, and the list empty again. Nothing here makes a request.
    {
      await go("payees");
      if (!(await visible("payees-empty"))) problems.push(`${scheme}: the empty list did not say it is empty`);
      await audit(page, `${scheme} payees: empty list`);
      await fill("payee-name", "Rent");
      await fill("payee-sort", "12-34");
      await fill("payee-number", "87654321");
      await page.click("#payee-add");
      await waitFor("payee-error");
      if (!(await said("payee-error")).includes("sort code")) problems.push(`${scheme}: a short sort code was not refused for a payee`);
      await audit(page, `${scheme} payees: form mistake`);
      await fill("payee-sort", "12-34-56");
      await page.click("#payee-add");
      await page.waitForFunction(() => document.querySelectorAll("#payee-list li").length === 1);
      const card = await said("payee-list");
      if (!card.includes("••-••-56") || !card.includes("••••4321") || card.includes("87654321") || card.includes("123456")) {
        problems.push(`${scheme}: the saved payee was not shown masked: ${card}`);
      }
      await audit(page, `${scheme} payees: one payee`);
      await fill("limit-payment", "10.00");
      await fill("limit-day", "15.00");
      await page.click("#limit-save");
      await page.waitForFunction(() => document.getElementById("limit-status").textContent.includes("10.00 GBP"));
      if (!(await said("limit-status")).includes("kernel does not enforce")) problems.push(`${scheme}: the limit status did not say it is a guard rail`);
      await audit(page, `${scheme} payees: limits saved`);
      await page.click("#payee-list button:not(.quiet)");
      await page.waitForFunction(() => !document.getElementById("screen-pay").hidden);
      const filled = await page.evaluate(() => [document.getElementById("pay-sort").value, document.getElementById("pay-number").value].join());
      if (filled !== "123456,87654321") problems.push(`${scheme}: Pay did not fill the saved details`);
      await fill("pay-payer", "acc_test1");
      await fill("pay-amount", "10.01");
      await page.click("#pay-button");
      await waitFor("pay-error");
      const refusal = await said("pay-error");
      if (!refusal.includes("guard rail") || !refusal.includes("does not enforce")) problems.push(`${scheme}: the limit refusal did not say it is a guard rail`);
      if (!(await visible("pay-details"))) problems.push(`${scheme}: a payment over the limit left the details step`);
      await audit(page, `${scheme} pay: limit refusal`);
      await go("payees");
      await page.click("#payee-list button.quiet");
      await page.waitForFunction(() => document.querySelectorAll("#payee-list li").length === 0);
      if (!(await visible("payees-empty"))) problems.push(`${scheme}: the list did not go back to empty`);
      await page.click("#limit-clear");
      await audit(page, `${scheme} payees: removed`);
    }

    // Pay another bank: the notice, mistakes, a review, a send the cell declines, a receipt in a cell
    // without the simulator, then in one with it: settled, and a second payment returned. Bank
    // details are never shown again after the send.
    await fetch(`${base}/__pay/off`);
    await fetch(`${base}/__paystate/sent`);
    {
      await go("pay");
      if (!(await said("pay-notice")).includes("No real money moves")) problems.push(`${scheme}: the pay screen did not say it is simulated`);
      await audit(page, `${scheme} pay: details`);
      await fill("pay-payer", "acc_test1");
      await fill("pay-sort", "12-34");
      await fill("pay-number", "87654321");
      await fill("pay-amount", "25.00");
      await page.click("#pay-button");
      await waitFor("pay-error");
      if (!(await said("pay-error")).includes("sort code")) problems.push(`${scheme}: a short sort code was not refused`);
      await audit(page, `${scheme} pay: sort code mistake`);
      await fill("pay-sort", "12-34-56");
      await fill("pay-number", "8765");
      await page.click("#pay-button");
      await page.waitForFunction(() => document.getElementById("pay-error").textContent.includes("eight digits"));
      await audit(page, `${scheme} pay: account number mistake`);
      // Inside this ledger: another field, the same screen.
      await page.click("#pay-route-ledger");
      if (!(await visible("pay-ledger-fields")) || (await visible("pay-bank-fields"))) problems.push(`${scheme}: the route did not change the fields`);
      await audit(page, `${scheme} pay: inside this ledger`);
      await fill("pay-payee", "acc_test1");
      await page.click("#pay-button");
      await page.waitForFunction(() => document.getElementById("pay-error").textContent.includes("two different"));
      await fill("pay-payee", "acc_test2");
      await page.click("#pay-button");
      await onStep("pay-review", "pay-review-heading", "the pay review heading");
      await audit(page, `${scheme} pay: review inside this ledger`);
      await page.click("#pay-send");
      await onStep("pay-receipt", "pay-receipt-heading", "the pay receipt heading");
      if (!(await said("pay-state")).includes("Posted")) problems.push(`${scheme}: a transfer inside the ledger was not shown as posted`);
      if (await visible("pay-sim")) problems.push(`${scheme}: simulator controls were shown for a transfer`);
      await audit(page, `${scheme} pay: receipt inside this ledger`);
      await page.click("#pay-new");
      await onStep("pay-details", "pay-heading", "the pay details heading");

      // Another bank. The cell declines the first one, and the details stay for a retry.
      await fill("pay-payer", "acc_test1");
      await fill("pay-sort", "12-34-56");
      await fill("pay-number", "00000000");
      await fill("pay-amount", "25.00");
      await page.click("#pay-button");
      await onStep("pay-review", "pay-review-heading", "the pay review heading");
      if (!(await said("pr-payee")).includes("12-34-56")) problems.push(`${scheme}: the review did not show the payee for checking`);
      await audit(page, `${scheme} pay: review`);
      await page.click("#pay-send");
      await page.waitForFunction(() => document.getElementById("pay-send-error").textContent.includes("declined"));
      if ((await said("pay-send-error")).includes("acc_test1")) problems.push(`${scheme}: the server's own words were shown for a payment`);
      await audit(page, `${scheme} pay: declined by the cell`);
      // Going back keeps what was typed. Then a good number is sent.
      await page.click("#pay-back");
      await onStep("pay-details", "pay-heading", "the pay details heading");
      await fill("pay-number", "87654321");
      await page.click("#pay-button");
      await onStep("pay-review", "pay-review-heading", "the pay review heading");
      await page.click("#pay-send");
      await onStep("pay-receipt", "pay-receipt-heading", "the pay receipt heading");
      if ((await said("pm-ref")) !== "pay_test1" || !(await said("pay-state")).startsWith("Sent")) problems.push(`${scheme}: the receipt did not show the reference and a sent state`);
      if (await visible("pay-sim")) problems.push(`${scheme}: simulator controls were shown in a cell without the simulator`);
      // The bank details are gone from the page once the cell answered.
      const left = await page.evaluate(() => [document.getElementById("pay-sort").value, document.getElementById("pay-number").value, document.body.innerText].join("|"));
      if (/12-34-56|123456|87654321/.test(left)) problems.push(`${scheme}: bank details were still on the page after sending`);
      await audit(page, `${scheme} pay: sent, no simulator`);
      await page.click("#pay-refresh");
      await page.waitForFunction(() => document.getElementById("pm-read").textContent.includes("As of"));
      await audit(page, `${scheme} pay: state read again`);
      await page.click("#pay-new");
    }
    // A cell that runs the simulator: the controls show, settle works, and a settled payment
    // cannot be returned.
    await fetch(`${base}/__pay/sim`);
    await go("overview");
    await go("pay");
    await fill("pay-payer", "acc_test1");
    await fill("pay-sort", "123456");
    await fill("pay-number", "87654321");
    await fill("pay-amount", "25");
    await page.click("#pay-button");
    await onStep("pay-review", "pay-review-heading", "the pay review heading");
    await page.click("#pay-send");
    await onStep("pay-receipt", "pay-receipt-heading", "the pay receipt heading");
    if (!(await visible("pay-sim"))) problems.push(`${scheme}: simulator controls were not shown in simulator mode`);
    await audit(page, `${scheme} pay: sent, simulator controls`);
    await page.click("#pay-settle");
    await page.waitForFunction(() => document.getElementById("pay-state").textContent.startsWith("Settled"));
    await audit(page, `${scheme} pay: settled`);
    await page.click("#pay-return");
    await page.waitForFunction(() => !document.getElementById("pay-receipt-error").hidden);
    if (!(await said("pay-state")).startsWith("Settled")) problems.push(`${scheme}: a settled payment changed state`);
    await audit(page, `${scheme} pay: a settled payment cannot return`);
    await page.click("#pay-new");
    await fetch(`${base}/__paystate/sent`);
    await fill("pay-payer", "acc_test1");
    await fill("pay-sort", "123456");
    await fill("pay-number", "87654321");
    await fill("pay-amount", "25");
    await page.click("#pay-button");
    await onStep("pay-review", "pay-review-heading", "the pay review heading");
    await page.click("#pay-send");
    await onStep("pay-receipt", "pay-receipt-heading", "the pay receipt heading");
    await page.click("#pay-return");
    await page.waitForFunction(() => document.getElementById("pay-state").textContent.startsWith("Returned"));
    if (!(await said("pm-return")).includes("jr_payback1")) problems.push(`${scheme}: the returning journal was not shown`);
    await audit(page, `${scheme} pay: returned`);
    // Leaving the screen with details typed takes them away.
    await page.click("#pay-new");
    await fill("pay-sort", "123456");
    await fill("pay-number", "87654321");
    await go("overview");
    await go("pay");
    if ((await page.$eval("#pay-sort", (e) => e.value)) !== "" || (await page.$eval("#pay-number", (e) => e.value)) !== "") {
      problems.push(`${scheme}: bank details survived leaving the screen`);
    }
    // A cell that is not in simulator mode refuses the controls. Show a receipt where the page was
    // told the mode wrongly, so the refusal is said in words.
    await fetch(`${base}/__pay/off`);
    await fetch(`${base}/__paystate/sent`);
    await fill("pay-payer", "acc_test1");
    await fill("pay-sort", "123456");
    await fill("pay-number", "87654321");
    await fill("pay-amount", "25");
    await page.click("#pay-button");
    await onStep("pay-review", "pay-review-heading", "the pay review heading");
    await page.click("#pay-send");
    await onStep("pay-receipt", "pay-receipt-heading", "the pay receipt heading");
    await page.click("#pay-new");
    if (payBodies.some((b) => b.payee && Object.keys(b.payee).join() !== "sort_code,account_number")) problems.push(`${scheme}: a payment sent more than the payee's two details`);

    // Activity: an empty timeline, a full page with the repeat marked and another cell named, the
    // journal opened, more loaded with "Show more", a failed journal read and a failed list.
    await go("activity");
    await fetch(`${base}/__accounts/none`);
    await page.click("#act-refresh");
    await waitFor("act-empty");
    await audit(page, `${scheme} activity: empty`);
    await fetch(`${base}/__accounts/some`);
    await page.click("#act-refresh");
    await page.waitForFunction(() => document.querySelectorAll("#act-list > li").length === 1);
    const act = await page.$eval("#act-list", (e) => e.innerText);
    for (const want of ["Journal jr_test1", "Repeat", "Sent again from this page once", "From cell cell-other", "-25.00 GBP", "5,000 JPY"]) {
      if (!act.includes(want)) problems.push(`${scheme}: the timeline did not show ${want}`);
    }
    if (act.includes("From cell cell-test")) problems.push(`${scheme}: this cell was named as another cell`);
    await audit(page, `${scheme} activity: a repeat and another cell`);
    await page.click("#act-list .move button");
    await page.waitForFunction(() => document.querySelector("#act-list .journal-panel").textContent.includes("Read as of"));
    const panel = await page.$eval("#act-list .journal-panel", (e) => e.innerText);
    for (const want of ["State", "posted", "Held at cell", "cell-test", "Read as of", "2026-12-09 14:30 UTC"]) {
      if (!panel.includes(want)) problems.push(`${scheme}: the opened journal did not show ${want}`);
    }
    if ((await page.$eval("#act-list .move button", (e) => e.getAttribute("aria-expanded"))) !== "true") {
      problems.push(`${scheme}: the row did not say it was open`);
    }
    await audit(page, `${scheme} activity: journal open`);
    await fetch(`${base}/__entries/many`);
    await page.click("#act-refresh");
    await page.waitForFunction(() => document.querySelectorAll("#act-list > li").length === 20);
    if (await page.$eval("#act-more", (e) => e.hidden)) problems.push(`${scheme}: no way to show more`);
    const firstThree = await page.$$eval("#act-list > li", (els) => els.slice(0, 3).map((e) => e.innerText));
    if (!firstThree[0].includes("jr_test1") || !firstThree[1].includes("jr_n24") || !firstThree[2].includes("jr_n23")) {
      problems.push(`${scheme}: the timeline was not newest first`);
    }
    await audit(page, `${scheme} activity: a full page`);
    await page.click("#act-more");
    await page.waitForFunction(() => document.querySelectorAll("#act-list > li").length === 26);
    if (!(await page.$eval("#act-more", (e) => e.hidden))) problems.push(`${scheme}: show more stayed after the end`);
    await page.click("#act-list > li:nth-child(2) button");
    await page.waitForFunction(() => document.querySelectorAll("#act-list .journal-panel [role=alert]").length === 1);
    if ((await page.$eval("#act-list", (e) => e.innerText)).includes("jr_leaky")) problems.push(`${scheme}: a journal failure repeated the server's words`);
    await audit(page, `${scheme} activity: a failed journal read`);
    await fetch(`${base}/__entries/one`);
    await fetch(`${base}/__accounts/fail`);
    await page.click("#act-refresh");
    await waitFor("act-error");
    await audit(page, `${scheme} activity: failed`);
    await fetch(`${base}/__accounts/none`);
    await page.click("#act-refresh");
    await page.waitForFunction(() => document.getElementById("act-error").hidden);

    const tourFrom = sentKeys.length;
    // The walkthrough: offered when there are no accounts, then every step, a failure and a retry,
    // skipping, and starting again.
    await go("overview");
    await fetch(`${base}/__accounts/none`);
    await page.click("#ov-refresh");
    await waitFor("ov-accounts-empty");
    await page.click("#ov-tour");
    await waitFor("screen-start");
    if ((await focused()) !== "screen-start-heading") problems.push(`${scheme}: the walkthrough offer did not move focus`);
    const done = (n) => page.$eval(`#tour-${n}-result`, (e) => e.textContent);
    const stepsEnabled = () => page.$$eval(".tour-step button", (els) => els.map((e) => `${e.id}:${e.disabled ? "off" : "on"}`).join());
    if (!(await stepsEnabled()).startsWith("tour-1-do:on,tour-1-skip:on,tour-2-do:off")) {
      problems.push(`${scheme}: only the first step should be open at the start: ${await stepsEnabled()}`);
    }
    await audit(page, `${scheme} walkthrough: start`);
    await page.click("#tour-1-do");
    await page.waitForFunction(() => document.getElementById("tour-1-result").textContent.includes("Done"));
    if (!(await done(1)).includes("acc_test1") || (await focused()) !== "tour-2-heading") {
      problems.push(`${scheme}: step 1 did not show its account or move on`);
    }
    await audit(page, `${scheme} walkthrough: step 1 done`);
    await page.click("#tour-2-do");
    await page.waitForFunction(() => document.getElementById("tour-2-result").textContent.includes("Done"));
    if (!(await done(2)).includes("acc_test2")) problems.push(`${scheme}: step 2 did not show its account`);
    // A transfer the cell declines is said in plain words, and the step can be tried again.
    await fetch(`${base}/__transfers/decline`);
    await page.click("#tour-3-do");
    await waitFor("tour-3-error");
    if ((await said("tour-3-error")).includes("acc_secret")) problems.push(`${scheme}: the walkthrough showed the server's words`);
    if ((await page.$eval("#tour-3", (e) => e.dataset.state)) !== "todo") problems.push(`${scheme}: a failed step was marked done`);
    await audit(page, `${scheme} walkthrough: a step failed`);
    await fetch(`${base}/__transfers/ok`);
    await page.click("#tour-3-do");
    await page.waitForFunction(() => document.getElementById("tour-3-result").textContent.includes("Done"));
    if (!(await done(3)).includes("jr_test1") || !(await done(3)).includes("25.00 GBP")) {
      problems.push(`${scheme}: step 3 did not show the journal and amount: ${await done(3)}`);
    }
    await audit(page, `${scheme} walkthrough: step 3 done`);
    await page.click("#tour-4-do");
    await page.waitForFunction(() => document.getElementById("tour-4-result").textContent.includes("Done"));
    const four = await done(4);
    if (!four.includes("a repeat of the same journal") || !four.includes("nothing new was written")) {
      problems.push(`${scheme}: step 4 did not say it was a repeat: ${four}`);
    }
    if (!(await visible("tour-end"))) problems.push(`${scheme}: the walkthrough did not say it was finished`);
    if ((await focused()) !== "tour-restart") problems.push(`${scheme}: focus did not move at the end`);
    await audit(page, `${scheme} walkthrough: finished`);
    // Again, skipping: the first step is skipped, so the transfer cannot be sent.
    await page.click("#tour-restart");
    if ((await focused()) !== "tour-1-heading") problems.push(`${scheme}: starting again did not move focus`);
    if ((await done(1)) !== "") problems.push(`${scheme}: an old result was left after starting again`);
    await page.click("#tour-1-skip");
    await page.click("#tour-2-do");
    await page.waitForFunction(() => document.getElementById("tour-2-result").textContent.includes("Done"));
    if (!(await stepsEnabled()).includes("tour-3-do:off")) problems.push(`${scheme}: the transfer was open without two accounts`);
    await page.click("#tour-3-skip");
    await page.click("#tour-4-skip");
    if (!(await visible("tour-end"))) problems.push(`${scheme}: skipping every step did not finish`);
    await audit(page, `${scheme} walkthrough: skipped`);
    const tourKeys = sentKeys.slice(tourFrom);
    if (tourKeys.length !== 2 || tourKeys[0] !== tourKeys[1]) {
      problems.push(`${scheme}: the walkthrough's two sends did not use one key: ${tourKeys.length} sent`);
    }
    sentKeys.length = tourFrom;

    // A cell that is not ready says so, in the header as well.
    await go("overview");
    await fetch(`${base}/__ready/off`);
    await page.click("#check");
    await page.waitForFunction(() => document.getElementById("ready").textContent.includes("draining"));
    if (!(await page.$eval("#cell-pill", (e) => e.textContent)).includes("Draining")) {
      problems.push(`${scheme}: the header did not say the cell is draining`);
    }
    await audit(page, `${scheme} cell draining`);
    await fetch(`${base}/__ready/on`);

    if (new Set(sentKeys).size !== sentKeys.length - 1) {
      problems.push(`${scheme}: the keys sent were ${sentKeys.length} with ${new Set(sentKeys).size} different`);
    }
    sentKeys.length = 0;
    await page.focus("#sign-out");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => !document.getElementById("signed-out").hidden);
    if ((await page.evaluate(() => document.activeElement.id)) !== "username") {
      problems.push(`${scheme}: focus did not return to the username`);
    }
    // Nothing the person typed or was given is left in the page or in storage.
    const left = await page.evaluate(() => ({
      stored: localStorage.length + sessionStorage.length,
      cookies: document.cookie.length,
      password: document.getElementById("password").value,
      who: document.getElementById("who").textContent,
      account: document.getElementById("account").value,
      posted: document.getElementById("b-posted").textContent,
      opened: document.getElementById("opened").textContent,
      url: location.href,
    }));
    if (
      left.stored || left.cookies || left.password || left.who || left.account || left.posted ||
      left.opened || left.url.includes("?")
    ) {
      problems.push(`${scheme}: something was left behind after signing out`);
    }
    await audit(page, `${scheme} signed out again`);
    await page.close();
  }
} finally {
  await browser.close();
  server.close();
}

others = problems.length - axeProblems();
console.log(`states checked: ${states}, violations: ${violations}, other problems: ${others}, controls reached by keyboard: ${keyboardControls}`);
if (problems.length > 0) {
  for (const p of problems) console.log(`  ${p}`);
  process.exit(1);
}
