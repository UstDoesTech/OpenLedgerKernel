// Tests for how the page shows an amount (UI-04, D-32). Run with `node --test scripts/ui_a11y/money.test.mjs`.
// They need no browser: money.js has no page in it until it is asked to fill an element.

import assert from "node:assert/strict";
import { test } from "node:test";
import { addDigits, compareDigits, describeMoney, exponentOf, formatMoney, parseAmount } from "../../ui/money.js";

const gbp = (minor) => formatMoney({ minor, currency: "GBP" });

test("pounds and pence come from the integer, with the minor units beneath", () => {
  assert.deepEqual(gbp(125000), { main: "1,250.00", code: "GBP", minor: "125000 GBP" });
  assert.equal(gbp(1).main, "0.01");
  assert.equal(gbp(99).main, "0.99");
  assert.equal(gbp(100).main, "1.00");
  assert.equal(gbp(123456789).main, "1,234,567.89");
});

test("zero is shown, in each exponent", () => {
  assert.equal(gbp(0).main, "0.00");
  assert.equal(formatMoney({ minor: 0, currency: "JPY" }).main, "0");
  assert.equal(formatMoney({ minor: 0, currency: "KWD" }).main, "0.000");
});

test("a currency's own exponent is used: none, two, three and four digits", () => {
  assert.equal(exponentOf("JPY"), 0);
  assert.equal(exponentOf("GBP"), 2);
  assert.equal(exponentOf("KWD"), 3);
  assert.equal(exponentOf("CLF"), 4);
  assert.equal(formatMoney({ minor: 1234567, currency: "JPY" }).main, "1,234,567");
  assert.equal(formatMoney({ minor: 1234567, currency: "KWD" }).main, "1,234.567");
  assert.equal(formatMoney({ minor: 5, currency: "KWD" }).main, "0.005");
  assert.equal(formatMoney({ minor: 12345, currency: "CLF" }).main, "1.2345");
});

test("a negative balance keeps its sign on the main figure and the minor units", () => {
  assert.deepEqual(gbp(-2500), { main: "-25.00", code: "GBP", minor: "-2500 GBP" });
  assert.equal(gbp(-1).main, "-0.01");
  assert.equal(formatMoney({ minor: -1234567, currency: "JPY" }).main, "-1,234,567");
});

test("the largest amount the kernel holds is exact, with no float in the way", () => {
  const largest = formatMoney({ minor: 9223372036854775807n, currency: "GBP" });
  assert.equal(largest.main, "92,233,720,368,547,758.07");
  assert.equal(largest.minor, "9223372036854775807 GBP");
  const smallest = formatMoney({ minor: "-9223372036854775808", currency: "GBP" });
  assert.equal(smallest.main, "-92,233,720,368,547,758.08");
  // The largest whole number a JavaScript number holds exactly.
  assert.equal(gbp(Number.MAX_SAFE_INTEGER).main, "90,071,992,547,409.91");
});

test("a currency with no minor unit, or one not on the list, shows whole minor units only", () => {
  const gold = formatMoney({ minor: 5, currency: "XAU" });
  assert.deepEqual(gold, { main: null, code: "XAU", minor: "5 XAU" });
  assert.equal(exponentOf("XAU"), null);
  assert.equal(exponentOf("ZZZ"), null);
  assert.equal(formatMoney({ minor: 5, currency: "ZZZ" }).main, null);
  // Names on Object.prototype are not currencies.
  assert.equal(exponentOf("constructor"), null);
  assert.equal(exponentOf("__proto__"), null);
});

test("an amount that is not exactly an integer is refused, not shown wrong", () => {
  for (const minor of [1.5, NaN, Infinity, -Infinity, 2 ** 53, Number.MAX_SAFE_INTEGER + 2, "1.5", "12a", "", null, undefined, {}, [], true]) {
    assert.equal(formatMoney({ minor, currency: "GBP" }), null, String(minor));
  }
  for (const currency of ["gbp", "GB", "GBPP", "", null, undefined, 5]) {
    assert.equal(formatMoney({ minor: 1, currency }), null, String(currency));
  }
  for (const value of [null, undefined, 5, "5 GBP", []]) assert.equal(formatMoney(value), null);
});

test("no step uses floating point: every figure is exact against bigint arithmetic", () => {
  for (const exponent of [0, 2, 3]) {
    const code = { 0: "JPY", 2: "GBP", 3: "KWD" }[exponent];
    for (let n = -1500n; n <= 1500n; n += 7n) {
      const shown = formatMoney({ minor: n, currency: code });
      const abs = n < 0n ? -n : n;
      const scale = 10n ** BigInt(exponent);
      const whole = (abs / scale).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
      const fraction = exponent === 0 ? "" : `.${(abs % scale).toString().padStart(exponent, "0")}`;
      assert.equal(shown.main, `${n < 0n ? "-" : ""}${whole}${fraction}`, `${n} ${code}`);
    }
  }
});

test("a typed amount becomes integer minor units, by the currency's exponent", () => {
  const minor = (text, currency) => parseAmount(text, currency).digits;
  assert.equal(minor("25.50", "GBP"), "2550");
  assert.equal(minor("25.5", "GBP"), "2550");
  assert.equal(minor("25", "GBP"), "2500");
  assert.equal(minor("0.01", "GBP"), "1");
  assert.equal(minor("007.10", "GBP"), "710");
  assert.equal(minor("1234", "JPY"), "1234");
  assert.equal(minor("1.234", "KWD"), "1234");
  assert.equal(minor("1.2345", "CLF"), "12345");
  // 0.1 + 0.2 style values stay exact because nothing is a float.
  assert.equal(minor("0.30", "GBP"), "30");
  assert.equal(minor("9007199254740.99", "GBP"), "900719925474099");
  // A currency with no listed exponent takes whole minor units.
  assert.equal(minor("500", "XAU"), "500");
});

test("a typed amount that does not fit the currency is refused with a reason", () => {
  const why = (text, currency = "GBP") => {
    const r = parseAmount(text, currency);
    assert.equal(r.ok, false, text);
    return r.reason;
  };
  assert.equal(why("25.555"), "decimals");
  assert.equal(why("1.5", "JPY"), "decimals");
  assert.equal(why("1.2345", "KWD"), "decimals");
  assert.equal(why("5.5", "XAU"), "decimals");
  assert.equal(why("0"), "zero");
  assert.equal(why("0.00"), "zero");
  assert.equal(why("0", "JPY"), "zero");
  assert.equal(why("9007199254740.991"), "decimals");
  assert.equal(why("10000000000000.00"), "large");
  assert.equal(why("1000000000000000", "JPY"), "large");
  for (const text of ["", " ", "abc", "1,000", "1e3", "-5", "+5", ".5", "5.", "1.2.3", "0x10", "£5", "5 ", " 5", "1_000", "١٢٣", "17976931348623157", null, undefined, 5]) {
    assert.equal(why(text), text === "17976931348623157" ? "shape" : "shape", String(text));
  }
});

test("an amount can be said as one line of text", () => {
  assert.equal(describeMoney({ minor: 2500, currency: "GBP" }), "25.00 GBP");
  assert.equal(describeMoney({ minor: -2500, currency: "GBP" }), "-25.00 GBP");
  assert.equal(describeMoney({ minor: 5, currency: "XAU" }), "5 XAU");
  assert.equal(describeMoney({ minor: 1.5, currency: "GBP" }), null);
  assert.equal(describeMoney(null), null);
});

test("digits are compared and added as integers, past the size of a float", () => {
  assert.equal(compareDigits("9", "10"), -1);
  assert.equal(compareDigits("10", "10"), 0);
  assert.equal(compareDigits("11", "10"), 1);
  assert.equal(compareDigits("999999999999999", "999999999999998"), 1);
  assert.equal(addDigits("250", "1000"), "1250");
  assert.equal(addDigits("999999999999999", "999999999999999"), "1999999999999998");
});
