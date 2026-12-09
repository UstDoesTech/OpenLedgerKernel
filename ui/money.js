// How the page shows an amount of money (D-32).
//
// The server sends an amount as a whole number of minor units and a currency. The main figure is
// that number in the currency's usual units, such as 1,250.00 for 125000 GBP, made from the integer
// and the currency's exponent with integer arithmetic only. The whole minor units sit beneath it, so
// what the cell holds is always visible. No floating point is used to read, add, compare or show an
// amount. A currency with no listed exponent is shown as whole minor units only.
//
// This is the one place that turns an amount into text. A different answer to D-32 changes this file.

import { EXPONENTS } from "./currencies.js";

// The minor units as an integer, or null when they are not exactly an integer. A number past 2^53
// has already lost digits by the time it is parsed, so it is refused rather than shown wrong.
function exactMinor(minor) {
  if (typeof minor === "bigint") return minor;
  if (typeof minor === "number") return Number.isSafeInteger(minor) ? BigInt(minor) : null;
  if (typeof minor === "string" && /^-?[0-9]{1,19}$/.test(minor)) return BigInt(minor);
  return null;
}

// Digits with a comma before every group of three from the right.
function grouped(digits) {
  let out = "";
  for (let i = 0; i < digits.length; i += 1) {
    if (i > 0 && (digits.length - i) % 3 === 0) out += ",";
    out += digits[i];
  }
  return out;
}

// The digits after the decimal point for a currency, or null when it has none listed.
export function exponentOf(currency) {
  if (typeof currency !== "string" || !Object.hasOwn(EXPONENTS, currency)) return null;
  return EXPONENTS[currency];
}

// { main, code, minor } for { minor, currency }, or null when the amount cannot be shown exactly.
// `main` is the figure in usual units, or null for a currency with no listed exponent. `minor` is
// the whole minor units and the code, such as "125000 GBP".
export function formatMoney(value) {
  if (value === null || typeof value !== "object") return null;
  const minor = exactMinor(value.minor);
  const code = value.currency;
  if (minor === null || typeof code !== "string" || !/^[A-Z]{3}$/.test(code)) return null;
  const negative = minor < 0n;
  const digits = (negative ? -minor : minor).toString();
  const exponent = exponentOf(code);
  let main = null;
  if (exponent !== null) {
    const padded = digits.padStart(exponent + 1, "0");
    const whole = padded.slice(0, padded.length - exponent);
    const fraction = padded.slice(padded.length - exponent);
    main = `${negative ? "-" : ""}${grouped(whole)}${exponent > 0 ? `.${fraction}` : ""}`;
  }
  return { main, code, minor: `${minor.toString()} ${code}` };
}

// The amount as one line of text, such as "25.00 GBP", or "5 XAU" for a currency with no exponent.
// Null when it cannot be shown exactly.
export function describeMoney(value) {
  const shown = formatMoney(value);
  if (shown === null) return null;
  return shown.main === null ? shown.minor : `${shown.main} ${shown.code}`;
}

// Puts an amount into an element as text: the main figure and code, then the whole minor units.
// Returns false, and leaves the element empty, when the amount cannot be shown exactly.
export function renderMoney(element, value) {
  element.replaceChildren();
  const shown = formatMoney(value);
  if (shown === null) return false;
  if (shown.main !== null) {
    const main = document.createElement("span");
    main.className = "money-main";
    main.textContent = `${shown.main} ${shown.code}`;
    const minor = document.createElement("span");
    minor.className = "money-minor";
    minor.textContent = `${shown.minor} in minor units`;
    // The space keeps the two parts apart when the element is read as plain text.
    element.append(main, " ", minor);
  } else {
    const only = document.createElement("span");
    only.className = "money-main";
    only.textContent = shown.minor;
    element.append(only);
  }
  return true;
}

// What a person typed as an amount, in the currency's usual units, as whole minor units: { ok: true,
// digits } with the minor units as digits, or { ok: false, reason } where the reason is "shape" (not
// a plain number), "decimals" (more places than the currency has), "zero" or "large" (more than 15
// digits). It is text and BigInt-free integer string work only, so 25.50 is "2550" and never a float.
// A currency with no listed exponent takes whole minor units.
export function parseAmount(text, currency) {
  const exponent = exponentOf(currency) ?? 0;
  const found = /^([0-9]{1,16})(?:\.([0-9]+))?$/.exec(typeof text === "string" ? text : "");
  if (found === null) return { ok: false, reason: "shape" };
  const fraction = found[2] ?? "";
  if (fraction.length > exponent) return { ok: false, reason: "decimals" };
  const digits = `${found[1]}${fraction.padEnd(exponent, "0")}`.replace(/^0+(?=[0-9])/, "");
  if (digits === "0") return { ok: false, reason: "zero" };
  if (digits.length > 15) return { ok: false, reason: "large" };
  return { ok: true, digits };
}

// Whole minor units as digits, compared and added as integers, never as floats. Both arguments are
// digits (what parseAmount returns). compareDigits is -1, 0 or 1, and addDigits gives digits.
export function compareDigits(a, b) {
  const x = BigInt(a);
  const y = BigInt(b);
  if (x < y) return -1;
  return x > y ? 1 : 0;
}

export function addDigits(a, b) {
  return (BigInt(a) + BigInt(b)).toString();
}
