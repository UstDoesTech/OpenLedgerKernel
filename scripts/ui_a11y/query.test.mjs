// Tests for how the page builds a query string (UI-14, K-32). Run with `node --test scripts/ui_a11y/query.test.mjs`.
// app.js has a page in it, so the helper is read out of the file between its two marker comments.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const source = readFileSync(new URL("../../ui/app.js", import.meta.url), "utf8");
const found = source.match(/\/\/ query-helper:start\n([\s\S]*?)\/\/ query-helper:end/);
assert.ok(found, "ui/app.js has lost its query-helper markers");
const queryString = new Function(`${found[1]}\nreturn queryString;`)();

test("a time goes out with its colons and plus sign encoded", () => {
  assert.equal(
    queryString({ limit: 200, posted_from: "2026-12-09T14:30:00Z" }),
    "limit=200&posted_from=2026-12-09T14%3A30%3A00Z",
  );
  assert.equal(queryString({ posted_from: "2026-12-09T14:30:00+01:00" }), "posted_from=2026-12-09T14%3A30%3A00%2B01%3A00");
});

test("a cursor and every other value is encoded the same way", () => {
  assert.equal(queryString({ cursor: "ab 1&x=y%" }), "cursor=ab%201%26x%3Dy%25");
  assert.equal(queryString({ limit: 20, cursor: "6161" }), "limit=20&cursor=6161");
});

test("a null or missing value is left out, and no parameters give an empty string", () => {
  assert.equal(queryString({ limit: 20, cursor: null, posted_from: undefined }), "limit=20");
  assert.equal(queryString({}), "");
});

test("no query in the page is built by hand", () => {
  const outside = source.replace(found[0], "");
  assert.ok(!/[?&]posted_from=\$\{/.test(outside), "posted_from is interpolated unencoded");
  assert.ok(!/[?&]cursor=\$\{/.test(outside), "cursor is interpolated by hand");
  assert.ok(!/\?limit=/.test(outside), "a limit is written into a path by hand");
  assert.equal((outside.match(/queryString\(/g) ?? []).length, 5);
});
