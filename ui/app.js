// The basic page. Plain JavaScript, no framework and no request to any other site.
//
// The token a sign-in returns is kept in `session` below and nowhere else: not in storage, not in
// a cookie, not in a URL and not in any log. Reloading the page signs you out.
//
// Two rules for what the page says. Money is shown by ui/money.js alone: the figure in the
// currency's usual units made from an integer, with the whole minor units beneath it, and never a
// floating point number (D-32). And a failure is said in the page's own words: nothing the server
// sends in an error is shown, because it could carry an identifier.

import { addDigits, compareDigits, describeMoney, formatMoney, parseAmount, renderMoney } from "./money.js";

const $ = (id) => document.getElementById(id);

const session = { token: null, timer: null };
// The key of an account opening that has been sent and not yet answered, so that sending the same
// form again after a lost reply opens one account, not two.
let pending = null;
// The key of the transfer on the page. It is made when the details are first sent and kept while
// they stay the same, even after the cell answers, so pressing the button again is a repeat and
// never a second transfer. Changing any detail, or starting a new transfer, makes a new key.
let moving = null;
// Which account list answer is current. Signing out, or asking again, makes an older answer stale,
// so it is dropped instead of shown.
let listing = 0;
let nextCursor = null;
let overviewRun = 0;
let activityRun = 0;
// How many times each journal was sent again from this page, by journal. A repeat writes nothing,
// so the cell holds no trace of it: only the page that sent it can mark it.
const sentAgain = new Map();
// The timeline's journals, newest first, and how many are showing.
let timeline = [];
let timelineShown = 0;
// The name of the cell serving this page, when the cell said it.
let servingCell = null;

const SIGN_IN_MESSAGES = {
  401: "That username and password were not accepted.",
  404: "Sign-in is not set up on this cell.",
  429: "Too many tries. Wait a minute, then try again.",
};

function say(status) {
  if (status === 400) return "The cell did not accept that. Check what you typed.";
  if (status === 404) return "There is no such account on this cell.";
  if (status === 409) return "That was used before with different details. Change something and try again.";
  if (status === 421) return "That account is kept at a different cell. Use that cell's page.";
  if (status === 422) {
    return "The cell declined that. The paying account may not have enough available, or the currency may not match the accounts.";
  }
  if (status === 429) return "Too many requests. Wait a moment, then try again.";
  if (status === 503) return "This cell is not ready, or is draining. Check the cell, then try again.";
  if (status >= 500) return "Something went wrong at the cell. Try again.";
  return "That did not work. Try again.";
}

function showError(id, text) {
  const box = $(id);
  box.textContent = text;
  box.hidden = text === "";
}

function show(signedIn) {
  $("signed-out").hidden = signedIn;
  $("signed-in").hidden = !signedIn;
  $("menu").hidden = !signedIn;
  $("who-line").hidden = !signedIn;
  $("sign-out").hidden = !signedIn;
}

// ---- The shell: screens and theme ----

const SCREENS = ["overview", "accounts", "move", "activity", "pay", "products", "payees", "start"];

// Shows one screen and marks its menu item. The heading takes focus when asked, so a keyboard or
// screen reader person lands on the new screen.
function showScreen(name, focus) {
  for (const screen of SCREENS) {
    const open = screen === name;
    $(`screen-${screen}`).hidden = !open;
    const item = $(`nav-${screen}`);
    if (open) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  if (name === "accounts" && session.token !== null) loadAccounts(false);
  if (name === "overview" && session.token !== null) loadOverview();
  if (name === "activity" && session.token !== null) loadActivity();
  // Asked each time the screen opens, so the controls follow the cell and are never remembered.
  if (name === "pay" && session.token !== null) {
    simulatorOn = null;
    probeSimulator();
  }
  if (name !== "pay") leavePay();
  if (focus) $(name === "overview" ? "overview-heading" : `screen-${name}-heading`).focus();
}

function wantsDark() {
  const set = document.documentElement.dataset.theme;
  if (set) return set === "dark";
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function labelTheme() {
  $("theme").textContent = wantsDark() ? "Use light theme" : "Use dark theme";
}

// The choice lives in the page only. Nothing is stored, so a reload follows the system again.
function switchTheme() {
  document.documentElement.dataset.theme = wantsDark() ? "light" : "dark";
  labelTheme();
}

// ---- The cell ----

// Counts are said only when the cell sent both. A cell that sends neither is not guessed at.
function hasCounts(body) {
  return Number.isSafeInteger(body?.leases_held) && Number.isSafeInteger(body?.accounts_homed);
}

function readiness(body) {
  const counts = hasCounts(body)
    ? ` It holds the leases for ${body.leases_held} of ${body.accounts_homed} accounts kept here.`
    : "";
  if (body.status === "ok") return `This cell is ready.${counts}`;
  if (body.status === "draining") return "This cell is draining. It takes no new work.";
  if (body.status === "leases_missing") return `This cell is not ready.${counts}`;
  if (body.status === "control_plane_unavailable") {
    return "This cell cannot reach its control plane, so it is not ready.";
  }
  return "This cell is not ready.";
}

function setPill(text, good) {
  const pill = $("cell-pill");
  pill.textContent = text;
  pill.dataset.state = good ? "good" : "bad";
}

async function checkCell() {
  const line = $("cell");
  const ready = $("ready");
  try {
    const reply = await fetch("/healthz", { cache: "no-store", credentials: "omit" });
    const body = parseExact(await reply.text());
    servingCell = typeof body.cell === "string" ? body.cell : null;
    line.textContent = typeof body.cell === "string" ? `Cell ${body.cell}` : "This cell";
    ready.textContent = readiness(body);
    $("ov-name").textContent = typeof body.cell === "string" ? body.cell : "";
    $("ov-name-row").hidden = typeof body.cell !== "string";
    $("ov-leases").textContent = hasCounts(body) ? `${body.leases_held} of ${body.accounts_homed}` : "";
    $("ov-leases-row").hidden = !hasCounts(body);
    $("ov-cell-facts").hidden = typeof body.cell !== "string" && !hasCounts(body);
    if (body.status === "ok") setPill("Ready", true);
    else if (body.status === "draining") setPill("Draining", false);
    else setPill("Not ready", false);
  } catch {
    line.textContent = "This cell did not answer.";
    ready.textContent = "This cell did not answer.";
    $("ov-cell-facts").hidden = true;
    setPill("No answer", false);
  }
}

// ---- The session ----

function forget() {
  clearTimeout(session.timer);
  session.token = null;
  session.timer = null;
  pending = null;
  moving = null;
  $("who").textContent = "";
  showScreen("overview", false);
  $("ready").textContent = "Not checked yet.";
  $("currency").value = "GBP";
  $("overdraft").value = "0";
  $("account").value = "";
  for (const id of ["open-error", "read-error", "move-error"]) showError(id, "");
  clearTransfer();
  $("payer").value = "";
  $("payee").value = "";
  clearPayment();
  simulatorOn = null;
  forgetChoice();
  forgetPayees();
  $("opened").hidden = true;
  $("opened").textContent = "";
  listing += 1;
  overviewRun += 1;
  activityRun += 1;
  resetTour();
  sentAgain.clear();
  timeline = [];
  timelineShown = 0;
  $("act-list").replaceChildren();
  for (const id of ["act-empty", "act-more"]) $(id).hidden = true;
  $("act-note").textContent = "";
  showError("act-error", "");
  nextCursor = null;
  for (const id of ["ov-accounts-rows", "ov-moves-rows"]) $(id).replaceChildren();
  for (const id of ["ov-accounts", "ov-moves", "ov-accounts-empty", "ov-all-accounts"]) $(id).hidden = true;
  for (const id of ["ov-count", "ov-moves-note"]) $(id).textContent = "";
  for (const id of ["ov-accounts-error", "ov-moves-error"]) showError(id, "");
  $("ov-cell-facts").hidden = true;
  $("account-cards").replaceChildren();
  $("list-empty").hidden = true;
  $("list-more").hidden = true;
  $("copied").textContent = "";
  showError("list-error", "");
  $("account-view").hidden = true;
  for (const id of ["v-currency", "v-status", "v-cell", "b-posted", "b-held", "b-available", "b-overdraft"]) {
    $(id).replaceChildren();
  }
}

function signedOut(message) {
  forget();
  show(false);
  showError("sign-in-error", message);
  $("username").focus();
}

async function signIn(event) {
  event.preventDefault();
  showError("sign-in-error", "");
  const button = $("sign-in-button");
  button.disabled = true;
  try {
    const reply = await fetch("/v1/sessions", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        username: $("username").value.trim(),
        password: $("password").value,
      }),
      cache: "no-store",
      credentials: "omit",
    });
    if (!reply.ok) {
      $("password").value = "";
      showError("sign-in-error", SIGN_IN_MESSAGES[reply.status] ?? "Sign-in did not work. Try again.");
      $("password").focus();
      return;
    }
    const issued = parseExact(await reply.text());
    session.token = issued.token;
    session.timer = setTimeout(
      () => signedOut("Your session ended. Sign in again."),
      issued.expires_in * 1000,
    );
    $("who").textContent = issued.principal;
    $("username").value = "";
    $("password").value = "";
    show(true);
    loadOverview();
    $("overview-heading").focus();
    checkCell();
  } catch {
    showError("sign-in-error", "This cell did not answer. Try again.");
  } finally {
    button.disabled = false;
  }
}

async function signOut() {
  const token = session.token;
  forget();
  if (token !== null) {
    try {
      await fetch("/v1/sessions:end", {
        method: "POST",
        headers: { authorization: `Bearer ${token}` },
        cache: "no-store",
        credentials: "omit",
      });
    } catch {
      // The token still stops at its own expiry.
    }
  }
  signedOut("");
}

// ---- Query strings ----

// query-helper:start
// The one place a query string is made. Every value is percent-encoded, so a colon in a time goes out
// as %3A and a plus as %2B, and the API decodes it (K-32). A value that is null or undefined is left out.
function queryString(params) {
  return Object.entries(params)
    .filter(([, value]) => value !== null && value !== undefined)
    .map(([name, value]) => `${encodeURIComponent(name)}=${encodeURIComponent(String(value))}`)
    .join("&");
}
// query-helper:end

// ---- Calls with the token ----

// Returns { status, body } and never throws. A reply that says the token is no good ends the
// session, whatever was being asked.
async function call(path, options = {}) {
  try {
    const headers = { authorization: `Bearer ${session.token}` };
    if (options.body !== undefined) headers["content-type"] = "application/json";
    if (options.key !== undefined) headers["idempotency-key"] = options.key;
    const reply = await fetch(path, {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : stringifyExact(options.body),
      cache: "no-store",
      credentials: "omit",
    });
    if (reply.status === 401) {
      signedOut("Your session ended. Sign in again.");
      return { status: 401, body: null };
    }
    let body = null;
    try {
      body = parseExact(await reply.text());
    } catch {
      // A reply with no body, or one that is not JSON.
    }
    return { status: reply.status, body, asOf: reply.headers.get("ledger-as-of") };
  } catch {
    return { status: 0, body: null };
  }
}

function fail(errorId, result) {
  if (result.status === 401) return;
  showError(errorId, result.status === 0 ? "This cell did not answer. Try again." : say(result.status));
}

// ---- Money ----

// The other way round: an amount is held as digits (text), and goes out as a JSON integer, so it
// is never a floating point number on the way out either. Only digits can reach the pattern.
function stringifyExact(value) {
  return JSON.stringify(value).replace(
    /"minor":"(-?)0*([0-9]{1,19})"/g,
    (_, sign, digits) => `"minor":${sign}${digits}`,
  );
}

// Parses a reply so that no amount ever becomes a floating point number. Every "minor" value is
// put in quotes first, as text, and money.js reads it as an integer. A number past 2^53 would lose
// digits in JSON.parse, so it is never given the chance.
function parseExact(text) {
  return JSON.parse(text.replace(/"minor"\s*:\s*(-?[0-9]+)/g, '"minor":"$1"'));
}

// ---- Your accounts ----

const PAGE = 20;

// Copies text with the clipboard API where the browser allows it (a secure page, with focus), and
// otherwise with a hidden text box, which also works on a plain http address.
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const box = document.createElement("textarea");
    box.value = text;
    box.className = "offscreen";
    box.setAttribute("readonly", "");
    box.setAttribute("aria-hidden", "true");
    document.body.append(box);
    box.select();
    let done = false;
    try {
      done = document.execCommand("copy");
    } catch {
      done = false;
    }
    box.remove();
    return done;
  }
}

async function copyAccount(id) {
  const said = $("copied");
  const done = await copyText(id);
  said.textContent = done
    ? "Account number copied."
    : "The page could not copy it. Select the number and copy it yourself.";
}

// One card: the number with a copy button, the currency and status, and four amounts. Everything
// from the cell goes in as text. `balances` is null when its read failed.
function accountCard(account, balances) {
  const card = document.createElement("li");
  card.className = "account-card";
  const heading = document.createElement("h4");
  const number = document.createElement("code");
  number.textContent = account.account_id;
  const copy = document.createElement("button");
  copy.setAttribute("type", "button");
  copy.className = "quiet";
  copy.textContent = "Copy number";
  copy.setAttribute("aria-label", `Copy account number ${account.account_id}`);
  copy.addEventListener("click", () => copyAccount(account.account_id));
  heading.append(number, copy);
  card.append(heading);
  const facts = document.createElement("dl");
  const add = (label, fill) => {
    const group = document.createElement("div");
    const term = document.createElement("dt");
    term.textContent = label;
    const value = document.createElement("dd");
    fill(value);
    group.append(term, value);
    facts.append(group);
  };
  add("Currency", (dd) => (dd.textContent = account.currency));
  add("Status", (dd) => (dd.textContent = account.status));
  const shown = [
    ["Posted", balances?.posted],
    ["Held", balances?.held],
    ["Overdraft", balances?.arranged_overdraft],
    ["Available", balances?.available],
  ];
  for (const [label, amount] of shown) {
    add(label, (dd) => {
      if (!renderMoney(dd, amount)) dd.textContent = "Could not be read";
    });
  }
  card.append(facts);
  return card;
}

// Reads one page of the person's accounts and their balances. `more` adds the next page to the
// cards already shown; otherwise the list starts again.
async function loadAccounts(more) {
  const mine = (listing += 1);
  showError("list-error", "");
  const cursor = more ? nextCursor : null;
  const query = queryString({ limit: PAGE, cursor });
  const result = await call(`/v1/accounts?${query}`);
  if (mine !== listing) return;
  if (result.status !== 200 || !Array.isArray(result.body?.accounts)) {
    fail("list-error", result);
    if (result.status === 200) showError("list-error", "The cell's list could not be shown. Try again.");
    return;
  }
  const accounts = result.body.accounts.filter(
    (a) => typeof a?.account_id === "string" && typeof a?.currency === "string" && typeof a?.status === "string",
  );
  const balances = await Promise.all(
    accounts.map(async (a) => {
      const read = await call(`/v1/accounts/${encodeURIComponent(a.account_id)}/balances`);
      return read.status === 200 ? read.body : null;
    }),
  );
  if (mine !== listing) return;
  const cards = accounts.map((a, i) => accountCard(a, balances[i]));
  const list = $("account-cards");
  if (more) list.append(...cards);
  else list.replaceChildren(...cards);
  nextCursor = typeof result.body.next_cursor === "string" ? result.body.next_cursor : null;
  $("list-more").hidden = nextCursor === null;
  $("list-empty").hidden = list.children.length > 0;
}

// ---- Overview ----

const OVERVIEW_ACCOUNTS = 5;
const OVERVIEW_PAGES = 5;
const WINDOW_DAYS = 7;

// "2026-12-09T14:30:00Z" as "2026-12-09 14:30 UTC". Anything else is shown as it came.
function whenText(stamp) {
  const found = /^([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}:[0-9]{2})/.exec(stamp);
  return found === null ? stamp : `${found[1]} ${found[2]} UTC`;
}

// The time holds only digits, dashes, colons, T and Z, so it is sent as it is. (The cell reads a
// query value as sent and does not decode percent signs, so a colon must not be encoded.)
function windowStart() {
  const start = new Date(Date.now() - WINDOW_DAYS * 24 * 3600 * 1000);
  return start.toISOString().replace(/\.[0-9]+Z$/, "Z");
}

// One account's entries from the last week, followed page by page to the end. `complete` is false
// when there were too many pages to follow, so nothing partial is passed off as the latest.
async function recentEntries(account, since) {
  const items = [];
  let cursor = null;
  for (let page = 0; page < OVERVIEW_PAGES; page += 1) {
    const query = queryString({ limit: 200, posted_from: since, cursor });
    const read = await call(`/v1/accounts/${encodeURIComponent(account)}/entries?${query}`);
    if (read.status !== 200 || !Array.isArray(read.body?.items)) return { ok: false, items: [], complete: true };
    items.push(...read.body.items);
    cursor = typeof read.body.next_cursor === "string" ? read.body.next_cursor : null;
    if (cursor === null) return { ok: true, items, complete: true };
  }
  return { ok: true, items: [], complete: false };
}

// The cell's state is read by checkCell. This reads the person's accounts, what is available in
// the first few, and their newest movements. What a cell does not send is left out.
async function loadOverview() {
  const mine = (overviewRun += 1);
  for (const id of ["ov-accounts-error", "ov-moves-error"]) showError(id, "");
  checkCell();
  const result = await call(`/v1/accounts?${queryString({ limit: 200 })}`);
  if (mine !== overviewRun) return;
  if (result.status !== 200 || !Array.isArray(result.body?.accounts)) {
    fail("ov-accounts-error", result);
    for (const id of ["ov-accounts", "ov-accounts-empty", "ov-all-accounts"]) $(id).hidden = true;
    $("ov-count").textContent = "";
    $("ov-moves-note").textContent = "Movements are not shown because the accounts could not be read.";
    $("ov-moves").hidden = true;
    return;
  }
  const accounts = result.body.accounts.filter(
    (a) => typeof a?.account_id === "string" && typeof a?.currency === "string",
  );
  const more = typeof result.body.next_cursor === "string";
  $("ov-count").textContent =
    accounts.length === 0
      ? ""
      : `${more ? `${accounts.length} or more` : accounts.length} ${accounts.length === 1 && !more ? "account" : "accounts"}`;
  $("ov-accounts-empty").hidden = accounts.length > 0;
  $("ov-all-accounts").hidden = accounts.length === 0;
  const first = accounts.slice(0, OVERVIEW_ACCOUNTS);
  const since = windowStart();
  const [balances, entries] = await Promise.all([
    Promise.all(
      first.map(async (a) => {
        const read = await call(`/v1/accounts/${encodeURIComponent(a.account_id)}/balances`);
        return read.status === 200 ? read.body : null;
      }),
    ),
    Promise.all(first.map((a) => recentEntries(a.account_id, since))),
  ]);
  if (mine !== overviewRun) return;

  const rows = first.map((a, i) => {
    const row = document.createElement("tr");
    const name = document.createElement("th");
    name.scope = "row";
    name.textContent = a.account_id;
    const amount = document.createElement("td");
    if (!renderMoney(amount, balances[i]?.available)) amount.textContent = "Could not be read";
    row.append(name, amount);
    return row;
  });
  $("ov-accounts-rows").replaceChildren(...rows);
  $("ov-accounts").hidden = rows.length === 0;

  const moves = [];
  let unread = 0;
  let partial = false;
  for (const found of entries) {
    if (!found.ok) unread += 1;
    if (!found.complete) partial = true;
    for (const entry of found.items) {
      if (
        typeof entry?.posted_at === "string" &&
        typeof entry?.account_id === "string" &&
        typeof entry?.side === "string" &&
        formatMoney(entry?.amount) !== null
      ) {
        moves.push(entry);
      }
    }
  }
  moves.sort((a, b) => (a.posted_at < b.posted_at ? 1 : a.posted_at > b.posted_at ? -1 : 0));
  const newest = moves.slice(0, 5);
  const lines = newest.map((m) => {
    const row = document.createElement("tr");
    const when = document.createElement("th");
    when.scope = "row";
    when.textContent = whenText(m.posted_at);
    const account = document.createElement("td");
    account.textContent = m.account_id;
    const side = document.createElement("td");
    side.textContent = m.side === "debit" ? "Debit" : m.side === "credit" ? "Credit" : m.side;
    const amount = document.createElement("td");
    renderMoney(amount, m.amount);
    row.append(when, account, side, amount);
    return row;
  });
  $("ov-moves-rows").replaceChildren(...lines);
  $("ov-moves").hidden = lines.length === 0;
  if (unread > 0) showError("ov-moves-error", "Some movements could not be read. Try the overview again.");
  let note = "";
  if (accounts.length === 0) note = "There are no movements yet.";
  else if (partial) note = "Some accounts have too many recent movements to list here. See all activity.";
  else if (lines.length === 0 && unread === 0) note = `No movements in the last ${WINDOW_DAYS} days.`;
  else if (lines.length > 0) {
    note = `The newest movements in the last ${WINDOW_DAYS} days, from ${first.length === 1 ? "your account" : `your first ${first.length} accounts`}.`;
  }
  $("ov-moves-note").textContent = note;
}

// ---- Activity ----

const ACTIVITY_ACCOUNTS = 10;
const ACTIVITY_DAYS = 90;
const ACTIVITY_PAGES = 25;
const ACTIVITY_STEP = 20;

// All of one account's entries since a time, followed page by page to the end. Entries come oldest
// first, so stopping early would drop the newest. An account with more than the pages allow is
// left out and said so, rather than shown with its newest movements missing.
async function entriesSince(account, since) {
  const items = [];
  let cursor = null;
  for (let page = 0; page < ACTIVITY_PAGES; page += 1) {
    const query = queryString({ limit: 200, posted_from: since, cursor });
    const read = await call(`/v1/accounts/${encodeURIComponent(account)}/entries?${query}`);
    if (read.status !== 200 || !Array.isArray(read.body?.items)) return { ok: false, items: [], tooMany: false };
    items.push(...read.body.items);
    cursor = typeof read.body.next_cursor === "string" ? read.body.next_cursor : null;
    if (cursor === null) return { ok: true, items, tooMany: false };
  }
  return { ok: true, items: [], tooMany: true };
}

function sinceDays(days) {
  const start = new Date(Date.now() - days * 24 * 3600 * 1000);
  return start.toISOString().replace(/\.[0-9]+Z$/, "Z");
}

function legLine(leg) {
  const line = document.createElement("li");
  const side = document.createElement("span");
  side.textContent = leg.side === "debit" ? "Debit" : leg.side === "credit" ? "Credit" : leg.side;
  const account = document.createElement("code");
  account.textContent = leg.account;
  const amount = document.createElement("span");
  renderMoney(amount, leg.amount);
  line.append(side, account, amount);
  if (leg.cell !== null && servingCell !== null && leg.cell !== servingCell) {
    const where = document.createElement("span");
    where.className = "tag";
    where.textContent = `From cell ${leg.cell}`;
    line.append(where);
  }
  return line;
}

// Fills a journal's panel the first time it is opened: the legs this cell holds, where it holds
// them and how fresh the read is.
async function openJournal(item, button, panel) {
  const open = panel.hidden;
  panel.hidden = !open;
  button.setAttribute("aria-expanded", String(open));
  button.textContent = open ? "Hide entries" : "Show entries";
  if (!open || panel.dataset.loaded === "yes") return;
  panel.replaceChildren();
  const waiting = document.createElement("p");
  waiting.textContent = "Reading the journal.";
  panel.append(waiting);
  const result = await call(`/v1/journals/${encodeURIComponent(item.journal)}`);
  if (!session.token) return;
  panel.replaceChildren();
  const body = result.body;
  const legs = Array.isArray(body?.entries) ? body.entries : null;
  if (
    result.status !== 200 ||
    legs === null ||
    typeof body?.state !== "string" ||
    typeof body?.held_at !== "string" ||
    legs.some((l) => typeof l?.account_id !== "string" || typeof l?.side !== "string" || formatMoney(l?.amount) === null)
  ) {
    const problem = document.createElement("p");
    problem.className = "error";
    problem.setAttribute("role", "alert");
    problem.textContent = result.status === 200 ? "The cell's answer could not be shown exactly. Try again." : say(result.status);
    panel.append(problem);
    return;
  }
  const facts = document.createElement("dl");
  const add = (label, text) => {
    const term = document.createElement("dt");
    term.textContent = label;
    const value = document.createElement("dd");
    value.textContent = text;
    facts.append(term, value);
  };
  add("State", body.state);
  add("Held at cell", body.held_at);
  if (typeof body.posted_at === "string") add("Posted", whenText(body.posted_at));
  add("Read as of", typeof result.asOf === "string" ? whenText(result.asOf) : "not said by the cell");
  const table = document.createElement("table");
  const caption = document.createElement("caption");
  caption.textContent = "Entries this cell holds for the journal";
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const name of ["Account", "Side", "Amount"]) {
    const th = document.createElement("th");
    th.scope = "col";
    th.textContent = name;
    headRow.append(th);
  }
  head.append(headRow);
  const rows = document.createElement("tbody");
  for (const leg of legs) {
    const row = document.createElement("tr");
    const account = document.createElement("th");
    account.scope = "row";
    account.textContent = leg.account_id;
    const side = document.createElement("td");
    side.textContent = leg.side === "debit" ? "Debit" : leg.side === "credit" ? "Credit" : leg.side;
    const amount = document.createElement("td");
    renderMoney(amount, leg.amount);
    row.append(account, side, amount);
    rows.append(row);
  }
  table.append(caption, head, rows);
  panel.append(facts, table);
  panel.dataset.loaded = "yes";
}

function timelineItem(item, index) {
  const li = document.createElement("li");
  li.className = "move";
  const head = document.createElement("div");
  head.className = "move-head";
  const when = document.createElement("p");
  when.className = "move-when";
  when.textContent = whenText(item.at);
  const journal = document.createElement("p");
  const name = document.createElement("code");
  name.textContent = item.journal;
  journal.append("Journal ", name);
  const button = document.createElement("button");
  button.setAttribute("type", "button");
  button.className = "quiet";
  button.textContent = "Show entries";
  button.setAttribute("aria-expanded", "false");
  button.setAttribute("aria-label", `Show entries of journal ${item.journal}`);
  const panel = document.createElement("div");
  panel.className = "journal-panel";
  panel.hidden = true;
  button.setAttribute("aria-controls", `journal-panel-${index}`);
  panel.id = `journal-panel-${index}`;
  button.addEventListener("click", () => openJournal(item, button, panel));
  head.append(when, journal, button);
  li.append(head);
  const again = sentAgain.get(item.journal);
  if (again !== undefined) {
    const tag = document.createElement("p");
    const mark = document.createElement("span");
    mark.className = "tag";
    mark.textContent = "Repeat";
    tag.append(mark, again === 1 ? "Sent again from this page once. The repeat wrote nothing new." : `Sent again from this page ${again} times. The repeats wrote nothing new.`);
    li.append(tag);
  }
  const legs = document.createElement("ul");
  legs.className = "legs";
  legs.append(...item.legs.map(legLine));
  li.append(legs, panel);
  return li;
}

function drawTimeline() {
  const shown = timeline.slice(0, timelineShown);
  $("act-list").replaceChildren(...shown.map(timelineItem));
  $("act-more").hidden = timelineShown >= timeline.length;
}

// Reads the person's accounts and their recent entries, groups the entries by journal and shows the
// newest journals first. Only what the cell sends is shown.
async function loadActivity() {
  const mine = (activityRun += 1);
  showError("act-error", "");
  $("act-note").textContent = "";
  const result = await call(`/v1/accounts?${queryString({ limit: 200 })}`);
  if (mine !== activityRun) return;
  if (result.status !== 200 || !Array.isArray(result.body?.accounts)) {
    fail("act-error", result);
    $("act-empty").hidden = true;
    return;
  }
  const accounts = result.body.accounts.filter((a) => typeof a?.account_id === "string");
  const first = accounts.slice(0, ACTIVITY_ACCOUNTS);
  const since = sinceDays(ACTIVITY_DAYS);
  const found = await Promise.all(first.map((a) => entriesSince(a.account_id, since)));
  if (mine !== activityRun) return;

  const journals = new Map();
  let unread = 0;
  let tooMany = 0;
  found.forEach((f, i) => {
    if (!f.ok) unread += 1;
    if (f.tooMany) tooMany += 1;
    const cell = typeof first[i].home?.cell === "string" ? first[i].home.cell : null;
    for (const e of f.items) {
      if (
        typeof e?.journal_id !== "string" ||
        typeof e?.posted_at !== "string" ||
        typeof e?.side !== "string" ||
        formatMoney(e?.amount) === null
      ) {
        continue;
      }
      const item = journals.get(e.journal_id) ?? { journal: e.journal_id, at: e.posted_at, legs: [] };
      if (e.posted_at > item.at) item.at = e.posted_at;
      item.legs.push({ account: first[i].account_id, side: e.side, amount: e.amount, cell });
      journals.set(e.journal_id, item);
    }
  });
  timeline = [...journals.values()].sort((a, b) =>
    a.at < b.at ? 1 : a.at > b.at ? -1 : a.journal < b.journal ? 1 : -1,
  );
  timelineShown = timeline.length < ACTIVITY_STEP ? timeline.length : ACTIVITY_STEP;
  drawTimeline();
  // Empty only when nothing was left unread or left out, so a failure never looks like "nothing".
  $("act-empty").hidden = !(timeline.length === 0 && unread === 0 && tooMany === 0);
  if (unread > 0) showError("act-error", "Some accounts could not be read, so their movements are missing. Try again.");
  const notes = [];
  if (timeline.length > 0 || unread === 0) {
    notes.push(`Movements from the last ${ACTIVITY_DAYS} days in ${first.length === 1 ? "your account" : `your first ${first.length} accounts`}, newest first.`);
  }
  if (accounts.length > first.length) notes.push(`${accounts.length - first.length} more accounts are not included.`);
  if (tooMany > 0) notes.push(`${tooMany === 1 ? "One account has" : `${tooMany} accounts have`} too many recent movements to list here and ${tooMany === 1 ? "is" : "are"} left out.`);
  $("act-note").textContent = notes.join(" ");
}

// ---- First-run walkthrough ----

// Four steps that use the same requests as the other screens: open two accounts, send a transfer,
// send it again. State is kept in the page only. Starting again makes new accounts and new keys.
let tour = null;

function newTour() {
  return {
    state: ["todo", "todo", "todo", "todo"],
    keys: [crypto.randomUUID(), crypto.randomUUID(), crypto.randomUUID(), null],
    first: null,
    second: null,
    transfer: null,
    busy: false,
  };
}

function tourText(n, text) {
  $(`tour-${n}-result`).textContent = text;
}

// What each step can do now: a step opens when the one before is done or skipped, and the transfer
// steps need what they send. A skipped step is not retried by the page.
function canDo(i) {
  if (tour.state[i] !== "todo") return false;
  if (i > 0 && tour.state[i - 1] === "todo") return false;
  if (i === 2) return tour.first !== null && tour.second !== null;
  if (i === 3) return tour.transfer !== null;
  return true;
}

function drawTour() {
  for (let i = 0; i < 4; i += 1) {
    const n = i + 1;
    const open = tour.state[i] === "todo" && (i === 0 || tour.state[i - 1] !== "todo");
    $(`tour-${n}-do`).disabled = tour.busy || !canDo(i);
    $(`tour-${n}-skip`).disabled = tour.busy || !open;
    $(`tour-${n}`).dataset.state = tour.state[i];
  }
  $("tour-end").hidden = tour.state.includes("todo");
}

function resetTour() {
  tour = newTour();
  for (let n = 1; n <= 4; n += 1) {
    tourText(n, "");
    showError(`tour-${n}-error`, "");
  }
  drawTour();
}

function tourNext(i) {
  if (i < 3) $(`tour-${i + 2}-heading`).focus();
  else if (!$("tour-end").hidden) $("tour-restart").focus();
}

function tourSkip(i) {
  if (!tour || tour.busy || tour.state[i] !== "todo") return;
  tour.state[i] = "skipped";
  tourText(i + 1, "Skipped.");
  drawTour();
  tourNext(i);
}

async function tourOpenAccount(i, overdraft, label) {
  const result = await call("/v1/accounts", {
    method: "POST",
    key: tour.keys[i],
    body: { currency: "GBP", overdraft_limit: { minor: overdraft, currency: "GBP" } },
  });
  if (result.status !== 201 && result.status !== 200) {
    fail(`tour-${i + 1}-error`, result);
    return null;
  }
  const id = result.body?.account_id;
  if (typeof id !== "string") {
    showError(`tour-${i + 1}-error`, "The cell opened an account but did not say which. Try again.");
    return null;
  }
  tourText(i + 1, `Done. Opened ${id}, a GBP account ${label}.`);
  return id;
}

async function tourSend(i) {
  const result = await call("/v1/transfers", {
    method: "POST",
    key: tour.keys[2],
    body: {
      payer_account_id: tour.first,
      payee_account_id: tour.second,
      amount: { minor: "2500", currency: "GBP" },
    },
  });
  if (result.status !== 201 && result.status !== 200) {
    fail(`tour-${i + 1}-error`, result);
    return null;
  }
  const body = result.body;
  if (
    typeof body?.journal_id !== "string" ||
    typeof body?.replayed !== "boolean" ||
    formatMoney(body?.amount) === null
  ) {
    showError(`tour-${i + 1}-error`, "The cell's answer could not be shown exactly. Check the accounts before you try again.");
    return null;
  }
  return body;
}

async function tourDo(i) {
  if (!tour || tour.busy || !canDo(i)) return;
  const mine = tour;
  mine.busy = true;
  showError(`tour-${i + 1}-error`, "");
  drawTour();
  let done = false;
  if (i === 0) {
    mine.first = await tourOpenAccount(0, "100000", "that may go 1,000.00 GBP below zero");
    done = mine.first !== null;
  } else if (i === 1) {
    mine.second = await tourOpenAccount(1, "0", "with no overdraft");
    done = mine.second !== null;
  } else if (i === 2) {
    const body = await tourSend(2);
    if (body !== null) {
      mine.transfer = body.journal_id;
      tourText(
        3,
        `Done. ${body.replayed ? "The cell said this was a repeat. " : ""}Journal ${body.journal_id} moved ${describeMoney(body.amount)} from ${mine.first} to ${mine.second}.`,
      );
      done = true;
    }
  } else {
    const body = await tourSend(3);
    if (body !== null) {
      if (body.replayed) sentAgain.set(body.journal_id, (sentAgain.get(body.journal_id) ?? 0) + 1);
      const read = await call(`/v1/accounts/${encodeURIComponent(mine.second)}/balances`);
      const held = read.status === 200 ? describeMoney(read.body?.posted) : null;
      const same = body.journal_id === mine.transfer;
      tourText(
        4,
        `Done. ${body.replayed ? "The cell said this was a repeat" : "The cell did not call this a repeat"}${same ? " of the same journal" : ""}, so nothing new was written.${
          held !== null ? ` The second account holds ${held}.` : ""
        }`,
      );
      done = body.replayed && same;
      if (!done) showError("tour-4-error", "The cell did not treat that as a repeat. Check the Activity screen.");
    }
  }
  if (tour !== mine) return;
  mine.busy = false;
  if (done) mine.state[i] = "done";
  drawTour();
  if (done) tourNext(i);
}

// ---- Open an account ----

async function openAccount(event) {
  event.preventDefault();
  showError("open-error", "");
  $("opened").hidden = true;
  const currency = $("currency").value.trim().toUpperCase();
  const overdraft = $("overdraft").value.trim();
  $("currency").removeAttribute("aria-invalid");
  $("overdraft").removeAttribute("aria-invalid");
  if (!/^[A-Z]{3}$/.test(currency)) {
    $("currency").setAttribute("aria-invalid", "true");
    showError("open-error", "A currency is three letters, such as GBP.");
    $("currency").focus();
    return;
  }
  if (!/^[0-9]{1,15}$/.test(overdraft)) {
    $("overdraft").setAttribute("aria-invalid", "true");
    showError("open-error", "An overdraft limit is a whole number of minor units, such as 0 or 50000.");
    $("overdraft").focus();
    return;
  }
  const form = `${currency} ${overdraft}`;
  if (pending === null || pending.form !== form) {
    pending = { form, key: crypto.randomUUID() };
  }
  const button = $("open-button");
  button.disabled = true;
  const result = await call("/v1/accounts", {
    method: "POST",
    key: pending.key,
    body: { currency, overdraft_limit: { minor: overdraft, currency } },
  });
  button.disabled = false;
  if (result.status !== 201 && result.status !== 200) {
    fail("open-error", result);
    return;
  }
  pending = null;
  const id = result.body?.account_id;
  if (typeof id !== "string") {
    showError("open-error", "The cell opened an account but did not say which. Try again.");
    return;
  }
  $("account").value = id;
  loadAccounts(false);
  $("opened").textContent = `Account opened. Its number is ${id}, and it is in the box below.`;
  $("opened").hidden = false;
}

// ---- Read an account ----

async function readAccount(event) {
  event.preventDefault();
  showError("read-error", "");
  $("account-view").hidden = true;
  $("account").removeAttribute("aria-invalid");
  const id = $("account").value.trim();
  if (!/^acc_[A-Za-z0-9]{1,64}$/.test(id)) {
    $("account").setAttribute("aria-invalid", "true");
    showError("read-error", "An account number starts with acc_ and has no spaces.");
    $("account").focus();
    return;
  }
  const button = $("read-button");
  button.disabled = true;
  const path = `/v1/accounts/${encodeURIComponent(id)}`;
  const [account, balances] = await Promise.all([call(path), call(`${path}/balances`)]);
  button.disabled = false;
  for (const result of [account, balances]) {
    if (result.status !== 200) {
      fail("read-error", result);
      return;
    }
  }
  const shown = [
    balances.body?.posted,
    balances.body?.held,
    balances.body?.available,
    balances.body?.arranged_overdraft,
  ];
  if (shown.some((amount) => formatMoney(amount) === null) || typeof account.body?.currency !== "string") {
    showError("read-error", "The cell's answer could not be shown exactly. Try again.");
    return;
  }
  $("v-currency").textContent = account.body.currency;
  $("v-status").textContent = account.body.status;
  $("v-cell").textContent = account.body.home?.cell ?? "";
  renderMoney($("b-posted"), shown[0]);
  renderMoney($("b-held"), shown[1]);
  renderMoney($("b-available"), shown[2]);
  renderMoney($("b-overdraft"), shown[3]);
  $("account-view").hidden = false;
  $("account-heading").focus();
}

// ---- Move money ----

// Three steps: details, review, receipt. Each change moves focus to the step's heading.
const STEPS = [
  { id: "step-details", heading: "move-heading", mark: "step-1" },
  { id: "review", heading: "review-heading", mark: "step-2" },
  { id: "moved", heading: "moved-heading", mark: "step-3" },
];

function showStep(index, focus) {
  STEPS.forEach((step, i) => {
    $(step.id).hidden = i !== index;
    if (i === index) $(step.mark).setAttribute("aria-current", "step");
    else $(step.mark).removeAttribute("aria-current");
  });
  if (focus) $(STEPS[index].heading).focus();
}

function clearTransfer() {
  moving = null;
  $("amount").value = "";
  $("move-currency").value = "GBP";
  $("key").textContent = "";
  for (const id of ["r-payer", "r-payee", "r-amount"]) $(id).replaceChildren();
  $("moved-repeat").textContent = "";
  for (const id of ["m-status", "m-journal", "m-payer", "m-payee", "m-key"]) $(id).textContent = "";
  $("m-amount").replaceChildren();
  $("m-watermarks").replaceChildren();
  for (const id of ["move-error", "send-error", "moved-error"]) showError(id, "");
  for (const id of ["payer", "payee", "amount", "move-currency"]) $(id).removeAttribute("aria-invalid");
  showStep(0, false);
}

function watermarkRows(list) {
  const rows = [];
  for (const item of list) {
    if (typeof item?.cell !== "string" || !Number.isSafeInteger(item?.watermark)) return null;
    const row = document.createElement("tr");
    const cell = document.createElement("th");
    cell.scope = "row";
    cell.textContent = item.cell;
    const mark = document.createElement("td");
    mark.textContent = String(item.watermark);
    row.append(cell, mark);
    rows.push(row);
  }
  return rows;
}

const AMOUNT_MESSAGES = {
  shape: "An amount is digits with an optional decimal point, such as 25.50. No commas or symbols.",
  decimals: "That has more decimal places than this currency has.",
  zero: "An amount must be more than 0.",
  large: "That amount is too large for this page. Use a smaller one.",
};

// Step 1 to step 2: check what was typed, make the request key, and show it all for review.
function reviewTransfer(event) {
  event.preventDefault();
  showError("move-error", "");
  for (const id of ["payer", "payee", "amount", "move-currency"]) $(id).removeAttribute("aria-invalid");
  const payer = $("payer").value.trim();
  const payee = $("payee").value.trim();
  const currency = $("move-currency").value.trim().toUpperCase();
  const mistake = (id, text) => {
    $(id).setAttribute("aria-invalid", "true");
    showError("move-error", text);
    $(id).focus();
  };
  if (!/^acc_[A-Za-z0-9]{1,64}$/.test(payer)) return mistake("payer", "The account to pay from starts with acc_ and has no spaces.");
  if (!/^acc_[A-Za-z0-9]{1,64}$/.test(payee)) return mistake("payee", "The account to pay to starts with acc_ and has no spaces.");
  if (payer === payee) return mistake("payee", "Choose two different accounts.");
  if (!/^[A-Z]{3}$/.test(currency)) return mistake("move-currency", "A currency is three letters, such as GBP.");
  const parsed = parseAmount($("amount").value.trim(), currency);
  if (!parsed.ok) return mistake("amount", AMOUNT_MESSAGES[parsed.reason]);

  // The same details keep the same key, even after going back, so sending again is a repeat. A
  // changed detail makes a new key.
  const form = `${payer} ${payee} ${parsed.digits} ${currency}`;
  if (moving === null || moving.form !== form) {
    moving = { form, key: crypto.randomUUID(), payer, payee, digits: parsed.digits, currency };
  }
  $("r-payer").textContent = payer;
  $("r-payee").textContent = payee;
  renderMoney($("r-amount"), { minor: parsed.digits, currency });
  $("key").textContent = moving.key;
  showError("send-error", "");
  showStep(1, true);
}

// Step 2 (or the receipt's repeat button): send the request with the key the page made.
async function sendTransfer(errorId, button) {
  if (moving === null) return;
  showError(errorId, "");
  button.disabled = true;
  const result = await call("/v1/transfers", {
    method: "POST",
    key: moving.key,
    body: {
      payer_account_id: moving.payer,
      payee_account_id: moving.payee,
      amount: { minor: moving.digits, currency: moving.currency },
    },
  });
  button.disabled = false;
  if (moving === null) return;
  if (result.status !== 201 && result.status !== 200) {
    fail(errorId, result);
    return;
  }
  const body = result.body;
  const shown = formatMoney(body?.amount);
  const rows = Array.isArray(body?.watermarks) ? watermarkRows(body.watermarks) : null;
  if (
    shown === null ||
    rows === null ||
    typeof body?.journal_id !== "string" ||
    typeof body?.status !== "string" ||
    typeof body?.replayed !== "boolean" ||
    typeof body?.payer_account_id !== "string" ||
    typeof body?.payee_account_id !== "string"
  ) {
    showError(errorId, "The cell's answer could not be shown exactly. Check the accounts before you try again.");
    return;
  }
  $("moved-repeat").textContent = body.replayed
    ? "This was a repeat of an earlier request with the same key. The cell wrote nothing new."
    : "The transfer was posted. Sending the same details again uses the same key, so it is a repeat and writes nothing new.";
  $("m-status").textContent = body.status;
  $("m-journal").textContent = body.journal_id;
  renderMoney($("m-amount"), body.amount);
  $("m-payer").textContent = body.payer_account_id;
  $("m-payee").textContent = body.payee_account_id;
  $("m-key").textContent = moving.key;
  if (body.replayed) sentAgain.set(body.journal_id, (sentAgain.get(body.journal_id) ?? 0) + 1);
  $("m-watermarks").replaceChildren(...rows);
  showError("moved-error", "");
  showStep(2, true);
}

function newTransfer() {
  clearTransfer();
  $("payer").value = "";
  $("payee").value = "";
  showStep(0, true);
}

// ---- Pay another bank ----

// Three steps, as for Move money. The payment network on a cell is a simulator, and the page says so
// at the top of the screen and on the form, the review and the receipt.
//
// The sort code and account number are held in `paying` for one payment and nowhere else. They are
// not written to storage, the address, the log or a request that is not the payment. Once the cell
// has answered, the page wipes them from its variables and its fields. If the send fails, they stay,
// so the same key can be sent again, and leaving the screen before sending wipes them too.
const PAY_STEPS = [
  { id: "pay-details", heading: "pay-heading", mark: "pay-step-1" },
  { id: "pay-review", heading: "pay-review-heading", mark: "pay-step-2" },
  { id: "pay-receipt", heading: "pay-receipt-heading", mark: "pay-step-3" },
];

const PAY_STATE_WORDS = {
  held: "Held: your money is set aside, and the payment has not been given to the simulated network yet.",
  sent: "Sent: the simulated network has the payment. It has not settled yet.",
  settled: "Settled: the simulated network says the payee's bank has the money.",
  returned: "Returned: the payment came back, and the money went back to the paying account.",
};

let paying = null;
// The payment on the receipt, so its state can be read and, in simulator mode, moved.
let payment = null;
// Whether this cell runs the payment simulator: null until asked, then true or false.
let simulatorOn = null;
// A payment reference that no cell has, to ask a cell whether it runs the simulator.
const PROBE_PAYMENT = "pay_probe";

function showPayStep(index, focus) {
  PAY_STEPS.forEach((step, i) => {
    $(step.id).hidden = i !== index;
    if (i === index) $(step.mark).setAttribute("aria-current", "step");
    else $(step.mark).removeAttribute("aria-current");
  });
  if (focus) $(PAY_STEPS[index].heading).focus();
}

function payRoute() {
  return $("pay-route-ledger").checked ? "ledger" : "bank";
}

function drawPayRoute() {
  const ledger = payRoute() === "ledger";
  $("pay-bank-fields").hidden = ledger;
  $("pay-ledger-fields").hidden = !ledger;
}

// Takes the bank details out of the page: the variables and the fields.
function wipeBankDetails() {
  if (paying !== null) {
    paying.sort = null;
    paying.number = null;
  }
  $("pay-sort").value = "";
  $("pay-number").value = "";
  $("pr-payee").textContent = "";
}

function clearPayment() {
  wipeBankDetails();
  paying = null;
  payment = null;
  for (const id of ["pay-payer", "pay-payee", "pay-amount"]) $(id).value = "";
  $("pay-currency").value = "GBP";
  $("pay-route-bank").checked = true;
  drawPayRoute();
  $("pay-key").textContent = "";
  for (const id of ["pr-payer", "pr-amount", "pm-amount"]) $(id).replaceChildren();
  for (const id of ["pay-state", "pm-ref", "pm-state", "pm-payer", "pm-payee", "pm-return", "pm-key", "pm-read"]) {
    $(id).textContent = "";
  }
  $("pay-sim").hidden = true;
  for (const id of ["pay-error", "pay-send-error", "pay-receipt-error"]) showError(id, "");
  for (const id of ["pay-payer", "pay-sort", "pay-number", "pay-payee", "pay-amount", "pay-currency"]) {
    $(id).removeAttribute("aria-invalid");
  }
  showPayStep(0, false);
}

// Leaving the screen takes unsent bank details with it. A receipt has none, so it stays.
function leavePay() {
  if (!$("pay-receipt").hidden) return;
  if (paying !== null || $("pay-sort").value !== "" || $("pay-number").value !== "") clearPayment();
}

// A cell that runs the simulator answers an unknown payment with 404. Any other cell refuses the
// controls with 403 before it looks. The request changes nothing either way.
async function probeSimulator() {
  if (simulatorOn !== null || session.token === null) return;
  const result = await call(`/v1/payments/${PROBE_PAYMENT}/simulate`, {
    method: "POST",
    key: crypto.randomUUID(),
    body: { outcome: "settle" },
  });
  if (result.status === 401) return;
  simulatorOn = result.status === 404;
}

function payFail(errorId, result) {
  if (result.status === 400) {
    showError(errorId, "The cell did not accept that. Check the sort code, the account number and the amount.");
    return;
  }
  fail(errorId, result);
}

const PAY_PAYER = /^acc_[A-Za-z0-9]{1,64}$/;

// Step 1 to step 2: check what was typed, make the request key, and show it all for review.
function reviewPayment(event) {
  event.preventDefault();
  showError("pay-error", "");
  const fields = ["pay-payer", "pay-sort", "pay-number", "pay-payee", "pay-amount", "pay-currency"];
  for (const id of fields) $(id).removeAttribute("aria-invalid");
  const route = payRoute();
  const payer = $("pay-payer").value.trim();
  const payee = $("pay-payee").value.trim();
  const sort = $("pay-sort").value.trim();
  const number = $("pay-number").value.trim();
  const currency = $("pay-currency").value.trim().toUpperCase();
  const mistake = (id, text) => {
    $(id).setAttribute("aria-invalid", "true");
    showError("pay-error", text);
    $(id).focus();
  };
  if (!PAY_PAYER.test(payer)) return mistake("pay-payer", "The account to pay from starts with acc_ and has no spaces.");
  if (route === "bank") {
    if (!/^([0-9]{6}|[0-9]{2}-[0-9]{2}-[0-9]{2})$/.test(sort)) {
      return mistake("pay-sort", "A sort code is six digits, such as 12-34-56 or 123456.");
    }
    if (!/^[0-9]{8}$/.test(number)) return mistake("pay-number", "An account number is eight digits.");
  } else {
    if (!PAY_PAYER.test(payee)) return mistake("pay-payee", "The account to pay to starts with acc_ and has no spaces.");
    if (payer === payee) return mistake("pay-payee", "Choose two different accounts.");
  }
  if (!/^[A-Z]{3}$/.test(currency)) return mistake("pay-currency", "A currency is three letters, such as GBP.");
  const parsed = parseAmount($("pay-amount").value.trim(), currency);
  if (!parsed.ok) return mistake("pay-amount", AMOUNT_MESSAGES[parsed.reason]);
  const over = overLimit(currency, parsed.digits);
  if (over !== null) return mistake("pay-amount", over);

  const form = [route, payer, payee, sort, number, parsed.digits, currency].join(" ");
  if (paying === null || paying.form !== form) {
    paying = { form, key: crypto.randomUUID(), route, payer, payee, sort, number, digits: parsed.digits, currency };
  }
  $("pr-payer").textContent = payer;
  $("pr-payee").textContent =
    route === "bank" ? `Another bank: sort code ${sort}, account number ${number}` : `An account inside this ledger: ${payee}`;
  renderMoney($("pr-amount"), { minor: parsed.digits, currency });
  $("pay-key").textContent = paying.key;
  showError("pay-send-error", "");
  showPayStep(1, true);
}

function drawPaymentState(state) {
  $("pay-state").textContent = PAY_STATE_WORDS[state];
  $("pm-state").textContent = state;
}

// Whether a reply is a payment this page can show exactly.
function paymentFits(body) {
  return (
    typeof body?.payment_id === "string" &&
    typeof body?.state === "string" &&
    Object.hasOwn(PAY_STATE_WORDS, body.state) &&
    typeof body?.payer_account_id === "string" &&
    typeof body?.journal_id === "string" &&
    formatMoney(body?.amount) !== null
  );
}

async function sendPayment() {
  if (paying === null || paying.digits === undefined) return;
  const button = $("pay-send");
  showError("pay-send-error", "");
  button.disabled = true;
  const sending = paying;
  const bank = sending.route === "bank";
  const result = bank
    ? await call("/v1/payments", {
        method: "POST",
        key: sending.key,
        body: {
          payer_account_id: sending.payer,
          amount: { minor: sending.digits, currency: sending.currency },
          payee: { sort_code: sending.sort, account_number: sending.number },
        },
      })
    : await call("/v1/transfers", {
        method: "POST",
        key: sending.key,
        body: {
          payer_account_id: sending.payer,
          payee_account_id: sending.payee,
          amount: { minor: sending.digits, currency: sending.currency },
        },
      });
  button.disabled = false;
  if (paying !== sending) return;
  if (result.status !== 201 && result.status !== 200) {
    payFail("pay-send-error", result);
    return;
  }
  const body = result.body;
  if (bank ? !paymentFits(body) : typeof body?.journal_id !== "string" || formatMoney(body?.amount) === null) {
    showError("pay-send-error", "The cell's answer could not be shown exactly. Check the accounts before you try again.");
    return;
  }
  // The cell has the payment. The page no longer needs the bank details, so they go now.
  wipeBankDetails();
  recordSent(sending.currency, sending.digits, sending.key);
  await probeSimulator();
  if (paying !== sending) return;
  const key = sending.key;
  const payer = sending.payer;
  if (bank) {
    payment = { id: body.payment_id };
    $("pm-ref").textContent = body.payment_id;
    drawPaymentState(body.state);
    $("pm-payee").textContent = "Another bank (the details are not kept)";
    $("pm-return").textContent = typeof body.return_journal_id === "string" ? body.return_journal_id : "Not returned";
    $("pay-sim").hidden = simulatorOn !== true;
    $("pay-refresh").hidden = false;
  } else {
    payment = null;
    $("pm-ref").textContent = body.journal_id;
    $("pay-state").textContent = "Posted: the money moved between two accounts in this ledger. This was a transfer, not a payment to a bank.";
    $("pm-state").textContent = "posted";
    $("pm-payee").textContent = sending.payee;
    $("pm-return").textContent = "Not applicable";
    $("pay-sim").hidden = true;
    $("pay-refresh").hidden = true;
  }
  renderMoney($("pm-amount"), body.amount);
  $("pm-payer").textContent = payer;
  $("pm-key").textContent = key;
  $("pm-read").textContent = "Not read again yet";
  showError("pay-receipt-error", "");
  showPayStep(2, true);
}

// Reads the payment again, or says what the simulated network did next, and shows the answer.
async function updatePayment(result) {
  if (result.status !== 200 || !paymentFits(result.body) || payment === null || result.body.payment_id !== payment.id) {
    if (result.status === 403) {
      simulatorOn = false;
      $("pay-sim").hidden = true;
      showError("pay-receipt-error", "This cell is not running the payment simulator, so the payment cannot be moved from here.");
    } else if (result.status === 409) {
      showError("pay-receipt-error", "That cannot happen now. A settled payment cannot come back, and a returned one cannot settle.");
    } else if (result.status === 200) {
      showError("pay-receipt-error", "The cell's answer could not be shown exactly. Check the payment again.");
    } else {
      fail("pay-receipt-error", result);
    }
    return;
  }
  showError("pay-receipt-error", "");
  const body = result.body;
  drawPaymentState(body.state);
  $("pm-return").textContent = typeof body.return_journal_id === "string" ? body.return_journal_id : "Not returned";
  $("pm-read").textContent = typeof result.asOf === "string" ? `As of ${whenText(result.asOf)}` : "The cell did not say when";
}

async function refreshPayment() {
  if (payment === null) return;
  const button = $("pay-refresh");
  button.disabled = true;
  const result = await call(`/v1/payments/${payment.id}`);
  button.disabled = false;
  await updatePayment(result);
}

async function simulatePayment(outcome, button) {
  if (payment === null) return;
  button.disabled = true;
  const result = await call(`/v1/payments/${payment.id}/simulate`, {
    method: "POST",
    key: crypto.randomUUID(),
    body: { outcome },
  });
  button.disabled = false;
  await updatePayment(result);
}

function newPayment() {
  clearPayment();
  showPayStep(0, true);
}

// ---- Payees and limits ----

// Saved payees and limits live in these variables and nowhere else: not in storage, not in the
// address, and in no request except the payment that uses them. Reloading or signing out empties them.
// A limit is a guard rail in this page. The kernel does not enforce it.
const payees = [];
let nextPayee = 1;
let limits = { currency: "GBP", payment: null, day: null };
// What this page has sent, by day and currency, as digits, and the keys already counted so that a
// repeat is not counted twice.
const sentToday = new Map();
const counted = new Set();

function dayNow() {
  return new Date().toISOString().slice(0, 10);
}

function maskSort(sort) {
  return `••-••-${sort.slice(4)}`;
}

function maskAccount(number) {
  return `••••${number.slice(4)}`;
}

function drawPayees() {
  $("payees-empty").hidden = payees.length > 0;
  const items = payees.map((payee) => {
    const item = document.createElement("li");
    item.className = "account-card";
    const name = document.createElement("h4");
    name.textContent = payee.name;
    const masked = document.createElement("p");
    masked.textContent = `Sort code ${maskSort(payee.sort)}, account number ${maskAccount(payee.number)}`;
    const pay = document.createElement("button");
    pay.setAttribute("type", "button");
    pay.textContent = "Pay";
    pay.setAttribute("aria-label", `Pay ${payee.name}`);
    pay.addEventListener("click", () => payPayee(payee.id));
    const remove = document.createElement("button");
    remove.setAttribute("type", "button");
    remove.className = "quiet";
    remove.textContent = "Remove";
    remove.setAttribute("aria-label", `Remove ${payee.name}`);
    remove.addEventListener("click", () => removePayee(payee.id));
    item.append(name, masked, pay, " ", remove);
    return item;
  });
  $("payee-list").replaceChildren(...items);
}

function addPayee(event) {
  event.preventDefault();
  showError("payee-error", "");
  for (const id of ["payee-name", "payee-sort", "payee-number"]) $(id).removeAttribute("aria-invalid");
  const name = $("payee-name").value.trim();
  const sort = $("payee-sort").value.trim();
  const number = $("payee-number").value.trim();
  const mistake = (id, text) => {
    $(id).setAttribute("aria-invalid", "true");
    showError("payee-error", text);
    $(id).focus();
  };
  if (name === "" || name.length > 40) return mistake("payee-name", "A name is 1 to 40 characters.");
  if (!/^([0-9]{6}|[0-9]{2}-[0-9]{2}-[0-9]{2})$/.test(sort)) {
    return mistake("payee-sort", "A sort code is six digits, such as 12-34-56 or 123456.");
  }
  if (!/^[0-9]{8}$/.test(number)) return mistake("payee-number", "An account number is eight digits.");
  payees.push({ id: nextPayee, name, sort: sort.replaceAll("-", ""), number });
  nextPayee += 1;
  // The form does not keep the details once they are saved.
  for (const id of ["payee-name", "payee-sort", "payee-number"]) $(id).value = "";
  drawPayees();
  $("payee-status").textContent = `Saved ${name}, in this page only.`;
  $("payee-name").focus();
}

function removePayee(id) {
  const at = payees.findIndex((p) => p.id === id);
  if (at < 0) return;
  const [gone] = payees.splice(at, 1);
  drawPayees();
  $("payee-status").textContent = `Removed ${gone.name}.`;
  $("payees-heading").focus();
}

// Takes the saved details to the payment form, which asks for the paying account and the amount.
function payPayee(id) {
  const payee = payees.find((p) => p.id === id);
  if (payee === undefined) return;
  clearPayment();
  $("pay-route-bank").checked = true;
  drawPayRoute();
  $("pay-sort").value = payee.sort;
  $("pay-number").value = payee.number;
  showScreen("pay", false);
  $("pay-payer").focus();
}

function drawLimits() {
  const say = (digits) => describeMoney({ minor: digits, currency: limits.currency });
  const parts = [];
  if (limits.payment !== null) parts.push(`One payment: ${say(limits.payment)}.`);
  if (limits.day !== null) parts.push(`For the day: ${say(limits.day)}.`);
  $("limit-status").textContent =
    parts.length === 0
      ? "No limits are set."
      : `${parts.join(" ")} They apply to payments in ${limits.currency}. They are a guard rail in this page, and the kernel does not enforce them.`;
}

function saveLimits(event) {
  event.preventDefault();
  showError("limit-error", "");
  for (const id of ["limit-currency", "limit-payment", "limit-day"]) $(id).removeAttribute("aria-invalid");
  const currency = $("limit-currency").value.trim().toUpperCase();
  const mistake = (id, text) => {
    $(id).setAttribute("aria-invalid", "true");
    showError("limit-error", text);
    $(id).focus();
  };
  if (!/^[A-Z]{3}$/.test(currency)) return mistake("limit-currency", "A currency is three letters, such as GBP.");
  const read = (id) => {
    const typed = $(id).value.trim();
    return typed === "" ? { ok: true, digits: null } : parseAmount(typed, currency);
  };
  const payment = read("limit-payment");
  if (!payment.ok) return mistake("limit-payment", AMOUNT_MESSAGES[payment.reason]);
  const day = read("limit-day");
  if (!day.ok) return mistake("limit-day", AMOUNT_MESSAGES[day.reason]);
  limits = { currency, payment: payment.digits, day: day.digits };
  drawLimits();
}

function clearLimits() {
  limits = { currency: "GBP", payment: null, day: null };
  for (const id of ["limit-payment", "limit-day"]) $(id).value = "";
  $("limit-currency").value = "GBP";
  showError("limit-error", "");
  drawLimits();
}

const GUARD_RAIL = "The limit is a guard rail kept in this page. The kernel does not enforce it. You can change it on Payees and limits.";

// Says in words why a payment is over a limit, or null when it is not. Only payments in the
// limits' currency are checked.
function overLimit(currency, digits) {
  if (currency !== limits.currency) return null;
  const say = (value) => describeMoney({ minor: value, currency });
  if (limits.payment !== null && compareDigits(digits, limits.payment) > 0) {
    return `That is over your limit for one payment, ${say(limits.payment)}. ${GUARD_RAIL}`;
  }
  if (limits.day !== null) {
    const total = addDigits(sentToday.get(`${dayNow()} ${currency}`) ?? "0", digits);
    if (compareDigits(total, limits.day) > 0) {
      return `That would take today's payments to ${say(total)}, over your limit for the day, ${say(limits.day)}. ${GUARD_RAIL}`;
    }
  }
  return null;
}

// Counts a payment the cell accepted, once for each request key.
function recordSent(currency, digits, key) {
  if (counted.has(key)) return;
  counted.add(key);
  const slot = `${dayNow()} ${currency}`;
  sentToday.set(slot, addDigits(sentToday.get(slot) ?? "0", digits));
}

function forgetPayees() {
  payees.length = 0;
  nextPayee = 1;
  sentToday.clear();
  counted.clear();
  for (const id of ["payee-name", "payee-sort", "payee-number"]) $(id).value = "";
  showError("payee-error", "");
  $("payee-status").textContent = "";
  clearLimits();
  drawPayees();
}

// ---- Products ----

// The kinds of account are written in the page, from the design, because the kernel has no route
// that lists them. Each Open button carries the values the form starts with, and a test opens an
// account with those values to show the cell accepts them.
function chooseProduct(button) {
  const currency = button.getAttribute("data-currency");
  const overdraft = button.getAttribute("data-overdraft");
  const name = button.getAttribute("data-name");
  if (currency === null || overdraft === null || name === null) return;
  $("currency").value = currency;
  $("overdraft").value = overdraft;
  for (const id of ["currency", "overdraft"]) $(id).removeAttribute("aria-invalid");
  showError("open-error", "");
  $("opened").hidden = true;
  $("open-chosen").textContent = `Chosen: ${name}. Change the currency or the limit if you want, then open it.`;
  showScreen("accounts", false);
  $("currency").focus();
}

function forgetChoice() {
  $("open-chosen").textContent = "";
}

for (const screen of SCREENS) $(`nav-${screen}`).addEventListener("click", () => showScreen(screen, true));
$("theme").addEventListener("click", switchTheme);
for (let i = 0; i < 4; i += 1) {
  $(`tour-${i + 1}-do`).addEventListener("click", () => tourDo(i));
  $(`tour-${i + 1}-skip`).addEventListener("click", () => tourSkip(i));
}
$("tour-restart").addEventListener("click", () => {
  resetTour();
  $("tour-1-heading").focus();
});
$("ov-tour").addEventListener("click", () => showScreen("start", true));
$("list-tour").addEventListener("click", () => showScreen("start", true));
$("act-refresh").addEventListener("click", loadActivity);
$("act-more").addEventListener("click", () => {
  timelineShown = timelineShown + ACTIVITY_STEP < timeline.length ? timelineShown + ACTIVITY_STEP : timeline.length;
  drawTimeline();
});
$("act-move").addEventListener("click", () => showScreen("move", true));
$("ov-refresh").addEventListener("click", loadOverview);
$("ov-open").addEventListener("click", () => {
  showScreen("accounts", false);
  $("currency").focus();
});
$("ov-all-accounts").addEventListener("click", () => showScreen("accounts", true));
$("ov-all-moves").addEventListener("click", () => showScreen("activity", true));
$("list-refresh").addEventListener("click", () => loadAccounts(false));
$("list-more").addEventListener("click", () => loadAccounts(true));
$("list-open").addEventListener("click", () => $("currency").focus());
labelTheme();
resetTour();
showScreen("overview", false);
$("sign-in").addEventListener("submit", signIn);
$("sign-out").addEventListener("click", signOut);
$("check").addEventListener("click", checkCell);
$("open").addEventListener("submit", openAccount);
$("read").addEventListener("submit", readAccount);
$("move").addEventListener("submit", reviewTransfer);
$("send-button").addEventListener("click", () => sendTransfer("send-error", $("send-button")));
$("move-again").addEventListener("click", () => sendTransfer("moved-error", $("move-again")));
$("review-back").addEventListener("click", () => showStep(0, true));
$("move-new").addEventListener("click", newTransfer);
$("pay-form").addEventListener("submit", reviewPayment);
$("pay-route-bank").addEventListener("change", drawPayRoute);
$("pay-route-ledger").addEventListener("change", drawPayRoute);
$("pay-send").addEventListener("click", sendPayment);
$("pay-back").addEventListener("click", () => showPayStep(0, true));
$("pay-refresh").addEventListener("click", refreshPayment);
$("pay-settle").addEventListener("click", () => simulatePayment("settle", $("pay-settle")));
$("pay-return").addEventListener("click", () => simulatePayment("return", $("pay-return")));
$("pay-new").addEventListener("click", newPayment);
$("payee-form").addEventListener("submit", addPayee);
$("limit-form").addEventListener("submit", saveLimits);
$("limit-clear").addEventListener("click", clearLimits);
drawPayees();
drawLimits();
for (const button of document.querySelectorAll(".product-open")) button.addEventListener("click", () => chooseProduct(button));
$("currency").addEventListener("input", forgetChoice);
$("overdraft").addEventListener("input", forgetChoice);
checkCell();
