// The basic page against a real API and a real Postgres (UI-03). It is started by the Rust test
// `crates/api/tests/ui_browser.rs`, which serves the API and gives this script its address and the
// test user's sign-in in the environment. It drives the page in Chrome the way a person would: it
// signs in, opens two accounts, moves money, presses the button again, and reads the balances.
//
// It prints counts and the names of what failed, never a token, a password or an account number.

import { existsSync } from "node:fs";
import { join } from "node:path";
import puppeteer from "puppeteer-core";

const base = process.env.E2E_URL;
const username = process.env.E2E_USERNAME;
const password = process.env.E2E_PASSWORD;
if (!base || !username || !password) throw new Error("E2E_URL, E2E_USERNAME and E2E_PASSWORD are needed");

function findBrowser() {
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH;
  for (const dir of (process.env.PATH || "").split(":")) {
    for (const name of ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]) {
      if (dir && existsSync(join(dir, name))) return join(dir, name);
    }
  }
  throw new Error("no Chrome found: set CHROME_PATH to its full path");
}

const problems = [];
let checks = 0;
function expect(ok, what) {
  checks += 1;
  if (!ok) problems.push(what);
}

const browser = await puppeteer.launch({
  executablePath: findBrowser(),
  headless: true,
  args: ["--no-sandbox", "--disable-gpu"],
});
try {
  const page = await browser.newPage();
  page.on("pageerror", (e) => problems.push(`page error: ${e.message}`));
  page.on("console", (m) => {
    if (/content security policy/i.test(m.text())) problems.push("the page broke its own content security policy");
  });
  // What the page saw, so the payee's details can be searched for in it afterwards.
  const logged = [];
  const replies = [];
  const sentRequests = [];
  page.on("request", (r) => {
    if (r.url().includes("/v1/")) sentRequests.push({ url: r.url(), method: r.method(), body: r.postData() ?? "" });
  });
  page.on("console", (m) => logged.push(m.text()));
  page.on("response", async (r) => {
    if (r.url().includes("/v1/")) replies.push(await r.text().catch(() => ""));
  });
  const text = (id) => page.$eval(`#${id}`, (e) => e.textContent);
  const shown = (id) => page.waitForFunction((i) => !document.getElementById(i).hidden, { timeout: 15000 }, id);
  const set = async (id, value) => {
    await page.$eval(`#${id}`, (e) => (e.value = ""));
    await page.focus(`#${id}`);
    await page.keyboard.type(value);
  };

  await page.goto(`${base}/ui`);
  await set("username", username);
  await set("password", password);
  await page.keyboard.press("Enter");
  await shown("signed-in");
  const waitForText = (id, words) =>
    page.waitForFunction((i, w) => document.getElementById(i).textContent.includes(w), { timeout: 15000 }, id, words);
  const go = async (name) => {
    await page.click(`#nav-${name}`);
    await shown(`screen-${name}`);
  };
  expect((await text("cell-pill")) === "Ready", "the header said the cell is ready");
  expect((await text("cell")).startsWith("Cell "), "the header named the cell");
  // A new cell, so the overview has nothing to show yet and says so.
  await page.waitForFunction(() => !document.getElementById("ov-accounts-empty").hidden, { timeout: 15000 });
  expect((await text("ov-count")) === "", "no count was shown for no accounts");
  await go("accounts");

  // Two accounts. The payer may go below zero, so no funding is needed.
  await set("currency", "GBP");
  await set("overdraft", "100000");
  await page.click("#open-button");
  await shown("opened");
  const payer = await page.$eval("#account", (e) => e.value);
  await set("overdraft", "0");
  await page.click("#open-button");
  await page.waitForFunction((was) => document.getElementById("account").value !== was, { timeout: 15000 }, payer);
  const payee = await page.$eval("#account", (e) => e.value);
  expect(/^acc_/.test(payer) && /^acc_/.test(payee) && payer !== payee, "two different accounts were opened");

  // Both accounts are in the list, each with its balances. The list may run to more than one page.
  await go("accounts");
  await page.waitForFunction(() => document.querySelectorAll("#account-cards .account-card").length > 0, {
    timeout: 15000,
  });
  for (let i = 0; i < 20; i += 1) {
    const listed = await page.$eval("#account-cards", (e) => e.textContent);
    if ((listed.includes(payer) && listed.includes(payee)) || (await page.$eval("#list-more", (e) => e.hidden))) break;
    await page.click("#list-more");
    await page.waitForFunction(
      (n) => document.querySelectorAll("#account-cards .account-card").length > n,
      { timeout: 15000 },
      await page.$$eval("#account-cards .account-card", (e) => e.length),
    );
  }
  const listed = await page.$eval("#account-cards", (e) => e.textContent);
  expect(listed.includes(payer) && listed.includes(payee), "both new accounts were in the list");
  expect(listed.includes("0.00 GBP"), "the list showed balances");
  expect((await text("list-empty")).length > 0 && (await page.$eval("#list-empty", (e) => e.hidden)), "the empty state was hidden");

  // A transfer in three steps: details, review, receipt. Then the same details again.
  await go("move");
  await set("payer", payer);
  await set("payee", payee);
  await set("amount", "25.00");
  await page.click("#move-button");
  await shown("review");
  const key = await text("key");
  expect(/^[0-9a-f-]{36}$/.test(key), "the review showed the request key the page made");
  expect((await text("r-amount")) === "25.00 GBP 2500 GBP in minor units", "the review showed the amount in pounds");
  expect((await text("r-payer")) === payer && (await text("r-payee")) === payee, "the review showed from and to");
  // Going back keeps what was typed, and the same details keep the same key.
  await page.click("#review-back");
  await shown("step-details");
  expect((await page.$eval("#amount", (e) => e.value)) === "25.00", "going back kept the amount typed");
  await page.click("#move-button");
  await shown("review");
  expect((await text("key")) === key, "going back and forward kept the key");
  await page.click("#send-button");
  await shown("moved");
  const journal = await text("m-journal");
  expect((await text("m-key")) === key, "the receipt showed the same key");
  expect(/^jr_/.test(journal), "a journal was named");
  expect((await text("m-status")) === "posted", "the transfer was posted");
  expect((await text("m-amount")) === "25.00 GBP 2500 GBP in minor units", "the receipt showed the amount in pounds");
  expect((await text("moved-repeat")).includes("was posted"), "the first send was not a repeat");

  await page.click("#move-again");
  await page.waitForFunction(() => document.getElementById("moved-repeat").textContent.includes("repeat of"), {
    timeout: 15000,
  });
  expect((await text("m-key")) === key, "sending again used the same key");
  expect((await text("m-journal")) === journal, "the repeat named the same journal");

  // The money moved once, not twice.
  const balance = async (account) => {
    await go("accounts");
    await set("account", account);
    // Wait until the button has a box on the page before pressing it: a click made in the moment a
    // screen is still settling can find no point to press. If it still fails, say what the page
    // looked like, in words that name no account.
    await page.waitForSelector("#read-button", { visible: true, timeout: 15000 });
    try {
      // The keyboard, not a mouse press: this step is about what the page does with the account, and
      // a press needs the button to be inside the viewport at the moment it is made, which a tall
      // page on a small CI window does not always give it. The keyboard walk covers real focus.
      await page.focus("#read-button");
      await page.keyboard.press("Enter");
    } catch (e) {
      const seen = await page.evaluate(() => {
        const b = document.getElementById("read-button");
        const r = b ? b.getBoundingClientRect() : null;
        return JSON.stringify({
          screen: [...document.querySelectorAll(".screen")].filter((x) => !x.hidden).map((x) => x.id),
          box: r && [Math.round(r.width), Math.round(r.height)],
          viewport: [innerWidth, innerHeight],
        });
      });
      throw new Error(`${e.message} (${seen})`);
    }
    await page.waitForFunction(
      (a) => !document.getElementById("account-view").hidden && document.getElementById("account").value === a,
      { timeout: 15000 },
      account,
    );
    return text("b-posted");
  };
  expect((await balance(payee)) === "25.00 GBP 2500 GBP in minor units", "the payee holds the amount once");
  expect((await balance(payer)) === "-25.00 GBP -2500 GBP in minor units", "the payer paid it once");

  // The overview shows the new numbers: both accounts, what is available, and the movements.
  const overview = async (rows) => {
    await go("overview");
    await page
      .waitForFunction((n) => document.querySelectorAll("#ov-moves-rows tr").length === n, { timeout: 8000 }, rows)
      .catch(async () => {
        const state = await page.evaluate(() => ({
          rows: document.querySelectorAll("#ov-moves-rows tr").length,
          note: document.getElementById("ov-moves-note").textContent,
          error: document.getElementById("ov-moves-error").textContent,
        }));
        problems.push(`the overview listed ${state.rows} movements, not ${rows} (${state.note} ${state.error})`);
      });
    return page.$eval("#screen-overview", (e) => e.innerText);
  };
  let seen = await overview(2);
  expect(seen.includes("2 accounts"), "the overview counted both accounts");
  expect(seen.includes("25.00 GBP") && seen.includes("975.00 GBP"), "the overview showed what is available (the payer has an overdraft)");
  expect(seen.includes("Debit") && seen.includes("Credit"), "the overview showed both sides of the transfer");

  // A different amount is a new request with its own key and journal.
  await go("move");
  await page.click("#move-new");
  await shown("step-details");
  await set("payer", payer);
  await set("payee", payee);
  await set("amount", "1");
  await page.click("#move-button");
  await shown("review");
  expect((await text("key")) !== key, "a changed amount made a new key");
  await page.click("#send-button");
  await page.waitForFunction(() => document.getElementById("m-amount").textContent.startsWith("1.00 GBP"), { timeout: 15000 });
  expect((await text("m-journal")) !== journal, "a changed amount made a new journal");
  expect((await balance(payee)) === "26.00 GBP 2600 GBP in minor units", "the second transfer was added");
  seen = await overview(4);
  expect(seen.includes("26.00 GBP") && seen.includes("974.00 GBP"), "the overview changed after the second transfer");

  // Activity: both transfers are on the timeline, newest first, and the first one is marked as sent
  // again. Opening it shows its two entries and how fresh the read is.
  await go("activity");
  await page.waitForFunction(() => document.querySelectorAll("#act-list > li").length === 2, { timeout: 15000 });
  const rowsText = await page.$$eval("#act-list > li", (els) => els.map((e) => e.innerText));
  expect(rowsText[1].includes(`Journal ${journal}`), "the first transfer was on the timeline, older");
  expect(rowsText[1].includes("Repeat") && !rowsText[0].includes("Repeat"), "only the transfer sent again was marked");
  expect(!rowsText[0].includes(`Journal ${journal}`), "the newest transfer was a different journal");
  await page.click("#act-list > li:nth-child(2) button");
  await page.waitForFunction(() => document.querySelector("#act-list > li:nth-child(2) .journal-panel").innerText.includes("Read as of"), { timeout: 15000 });
  const opened = await page.$eval("#act-list > li:nth-child(2) .journal-panel", (e) => e.innerText);
  expect(opened.includes(payer) && opened.includes(payee) && opened.includes("State"), "the opened journal showed both entries");
  expect(/Read as of\s+\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC/.test(opened), "the opened journal said how fresh the read was");

  // An amount the currency cannot hold is refused before it is sent.
  await go("move");
  await page.click("#move-new");
  await set("payer", payee);
  await set("payee", payer);
  await set("amount", "1.005");
  await page.click("#move-button");
  await page.waitForFunction(() => !document.getElementById("move-error").hidden, { timeout: 15000 });
  expect((await text("move-error")).includes("decimal places"), "too many decimals were refused before review");

  // A transfer the cell declines is said in the page's words, on the review step.
  await set("amount", "9999.99");
  await page.click("#move-button");
  await shown("review");
  await page.click("#send-button");
  await page.waitForFunction(() => !document.getElementById("send-error").hidden, { timeout: 15000 });
  expect((await text("send-error")).includes("declined"), "a transfer without enough was declined");
  expect(!(await text("send-error")).includes(payer), "no account number was repeated in the error");

  // Pay another bank, in a cell that runs the simulator: send a payment, settle it, send another and
  // return it. The payer's balance shows each. The payee's details are searched for in the page's
  // storage, its address, its log and every reply, and found nowhere.
  const SORT = "20-45-67";
  const NUMBER = "13572468";
  await go("pay");
  expect((await text("pay-notice")).includes("No real money moves"), "the pay screen said the rail is simulated");
  const pay = async (amount) => {
    await set("pay-payer", payer);
    await set("pay-sort", SORT);
    await set("pay-number", NUMBER);
    await set("pay-amount", amount);
    await page.click("#pay-button");
    await shown("pay-review");
    expect((await text("pr-payee")).includes(SORT), "the review showed the sort code for checking");
    await page.click("#pay-send");
    await shown("pay-receipt");
  };
  await pay("10.00");
  expect(/^pay_[a-z0-9]+$/.test(await text("pm-ref")), "the receipt named the payment");
  expect((await text("pay-state")).startsWith("Sent"), "the state line said sent");
  expect((await text("pm-payee")).includes("not kept"), "the receipt did not show the payee's details");
  await page.waitForFunction(() => !document.getElementById("pay-sim").hidden, { timeout: 15000 });
  await page.click("#pay-settle");
  await page.waitForFunction(() => document.getElementById("pay-state").textContent.startsWith("Settled"), { timeout: 15000 });
  await page.click("#pay-refresh");
  await page.waitForFunction(() => document.getElementById("pm-read").textContent.includes("As of"), { timeout: 15000 });
  expect((await text("pay-state")).startsWith("Settled"), "reading the payment again still said settled");
  expect((await balance(payer)) === "-36.00 GBP -3600 GBP in minor units", "the settled payment took 10.00 from the payer");
  await go("pay");
  await page.click("#pay-new");
  await pay("5.00");
  await page.waitForFunction(() => !document.getElementById("pay-sim").hidden, { timeout: 15000 });
  await page.click("#pay-return");
  await page.waitForFunction(() => document.getElementById("pay-state").textContent.startsWith("Returned"), { timeout: 15000 });
  expect(/^jr_/.test(await text("pm-return")), "the receipt named the journal that returned the payment");
  expect((await balance(payer)) === "-36.00 GBP -3600 GBP in minor units", "the returned payment gave its 5.00 back");
  await go("pay");
  const inPage = await page.evaluate(() => ({
    storage: JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie]),
    address: location.href,
    words: document.body.innerText,
  }));
  const hunt = (what, haystack) => {
    for (const secret of [SORT, SORT.replaceAll("-", ""), NUMBER]) {
      expect(!haystack.includes(secret), `the payee's details were not in ${what}`);
    }
  };
  hunt("storage", inPage.storage);
  hunt("the address", inPage.address);
  hunt("the page after sending", inPage.words);
  hunt("the log", logged.join("\n"));
  hunt("any reply", replies.join("\n"));
  expect(replies.length > 10 && replies.some((r) => r.includes("pay_")), "the replies searched were real ones");

  // Saved payees and limits: held in page variables only. A payee is saved, shown masked, paid from
  // its own button, and a limit refuses a payment before anything is sent. Its details are then
  // searched for in storage, the address, the log, every reply, and every request: they appear in
  // the one payment request that used them and nowhere else.
  const P_SORT = "309876";
  const P_NUMBER = "24681357";
  await go("payees");
  await set("payee-name", "Gas");
  await set("payee-sort", "30-98-76");
  await set("payee-number", P_NUMBER);
  await page.click("#payee-add");
  await page.waitForFunction(() => document.querySelectorAll("#payee-list li").length === 1);
  const card = await text("payee-list");
  expect(card.includes("••-••-76") && card.includes("••••1357") && !card.includes(P_NUMBER), "the payee was shown masked");
  await set("limit-payment", "10.00");
  await page.click("#limit-save");
  await page.click("#payee-list button:not(.quiet)");
  await shown("pay-details");
  await set("pay-payer", payer);
  await set("pay-amount", "10.01");
  const before = sentRequests.length;
  await page.click("#pay-button");
  await waitForText("pay-error", "guard rail");
  expect(sentRequests.length === before, "a payment over the limit sent nothing");
  await set("pay-amount", "10.00");
  await page.click("#pay-button");
  await shown("pay-review");
  await page.click("#pay-send");
  await shown("pay-receipt");
  await page.waitForFunction(() => !document.getElementById("pay-sim").hidden, { timeout: 15000 });
  await page.click("#pay-settle");
  await page.waitForFunction(() => document.getElementById("pay-state").textContent.startsWith("Settled"), { timeout: 15000 });
  const withDetails = sentRequests.filter((r) => r.body.includes(P_NUMBER) || r.body.includes(P_SORT) || r.url.includes(P_NUMBER));
  expect(withDetails.length === 1 && withDetails[0].url.endsWith("/v1/payments") && withDetails[0].method === "POST", "the saved details went in one payment request and no other");
  const after = await page.evaluate(() => ({
    storage: JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie]),
    address: location.href,
  }));
  for (const [what, haystack] of [["storage", after.storage], ["the address", after.address], ["the log", logged.join("\n")], ["any reply", replies.join("\n")]]) {
    expect(!haystack.includes(P_NUMBER) && !haystack.includes(P_SORT), `the saved payee was not in ${what}`);
  }
  await page.click("#sign-out");
  // The sign-in form is never hidden, so wait for the signed-in part to go: sign-out finishes with
  // a request to end the session and clears the form afterwards, which a fast machine hides.
  await page.waitForFunction(() => document.getElementById("signed-in").hidden, { timeout: 15000 });
  expect(!(await page.evaluate(() => document.body.innerText)).includes(P_NUMBER), "sign-out left no saved payee in the page");
  await set("username", username);
  await set("password", password);
  await page.keyboard.press("Enter");
  await shown("signed-in");

  // The walkthrough, twice. Each run opens two new accounts, sends one transfer and its repeat.
  // The earlier accounts are not touched.
  const tourRun = async () => {
    await go("start");
    for (const n of [1, 2, 3, 4]) {
      await page.click(`#tour-${n}-do`);
      await page.waitForFunction(
        (i) => document.getElementById(`tour-${i}-result`).textContent.startsWith("Done"),
        { timeout: 15000 },
        n,
      );
    }
    const result = async (n) => text(`tour-${n}-result`);
    const first = (await result(1)).match(/acc_[A-Za-z0-9]+/)?.[0];
    const second = (await result(2)).match(/acc_[A-Za-z0-9]+/)?.[0];
    expect(Boolean(first) && Boolean(second) && first !== second, "the walkthrough opened two accounts");
    expect(!(await result(3)).includes("repeat") && /jr_/.test(await result(3)), "step 3 sent a new transfer");
    expect((await result(4)).includes("a repeat of the same journal"), "step 4 was a repeat of the same journal");
    expect((await result(4)).includes("holds 25.00 GBP"), "the second account still held the amount once");
    return [first, second];
  };
  const tourOne = await tourRun();
  await page.click("#tour-restart");
  const tourTwo = await tourRun();
  expect(tourOne.every((a) => !tourTwo.includes(a)), "running it again made new accounts");
  expect((await balance(payee)) === "26.00 GBP 2600 GBP in minor units", "the walkthrough did not touch earlier accounts");

  // Every screen, one after the other, against the real cell: the menu marks it, it alone is
  // showing, its heading has focus, and the page has said nothing about a failure to the console.
  for (const name of ["overview", "accounts", "move", "activity", "pay", "products", "payees", "start"]) {
    await go(name);
    const state = await page.evaluate((n) => ({
      current: [...document.querySelectorAll('[aria-current="page"]')].map((e) => e.id).join(),
      showing: [...document.querySelectorAll(".screen")].filter((e) => !e.hidden).length,
      focus: document.activeElement.id,
      heading: n === "overview" ? "overview-heading" : `screen-${n}-heading`,
    }), name);
    expect(state.current === `nav-${name}` && state.showing === 1, `${name}: the menu and the screen agreed`);
    expect(state.focus === state.heading, `${name}: its heading took focus`);
  }
  // Products: an Open button takes the person to the opening form with that kind chosen.
  await go("products");
  await page.click(".product-open");
  await shown("screen-accounts");
  expect((await text("open-chosen")).length > 0, "a product's Open button chose a kind of account");
} finally {
  await browser.close();
}
console.log(`browser checks: ${checks}, problems: ${problems.length}`);
for (const p of problems) console.log(`problem: ${p}`);
process.exit(problems.length === 0 ? 0 : 1);
