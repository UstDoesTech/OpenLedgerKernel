# The basic page

A page the API serves at `/ui`, so a person can try a cell: see which cell it is and whether it is ready, sign in with a username and password, open an account in a currency with an overdraft limit, read an account and its posted, held and available balances, and move money between two accounts, at this cell or at another.

It is plain HTML, CSS and JavaScript. There is no framework, no build step and no request to any other site (D-20). The files are compiled into the API's binary by `crates/api/src/ui.rs`, so the page and the API share an origin.

## The screens

The page has a header (the cell's name and whether it is ready, the theme button and sign-out) and a side menu of eight screens. Each is below with what it needs from the API and what it deliberately leaves out. The screen is held in the page, not in the address, so no part of the page's state is ever in a URL.

### Overview
Shows the cell's state (and its name and leases, only if the cell sends them), the number of accounts, what is available in the first five, and the newest movements of the last seven days in those accounts, with links to all accounts and all activity.
- **Needs:** `GET /healthz` (the cell is checked without a token), `GET /v1/accounts`, then each account's balances and recent entries.
- **Leaves out:** anything the cell does not send. It says so when there are too many recent movements to list.

### Accounts
Lists the person's accounts as cards (number with a copy button, currency, status, posted, held, overdraft and available), twenty at a time. It keeps the forms to open an account and to look one up. Each card's balances are read separately, so one that fails says so on its own card.
- **Needs:** `GET /v1/accounts`, `POST /v1/accounts`, `GET /v1/accounts/{id}` and `GET /v1/accounts/{id}/balances`.
- **Leaves out:** closing, freezing or renaming an account, and any search.

### Move money
A transfer in three steps. *Details*: from, to, amount and currency, typed in the currency's usual units (25.50 for pounds, 1234 for yen) and turned into integer minor units by `money.js`. One with too many decimal places, zero, not a plain number or too large is refused before anything is sent. *Review*: from, to, the amount and the request key. Going back keeps what was typed. *Receipt*: the journal, whether it was new or a repeat, and where it was recorded. The key is kept while the details stay the same, so sending again is a repeat the cell recognises and writes nothing for. Changing a detail, or choosing *Start a new transfer*, makes a new key.
- **Needs:** `POST /v1/transfers` with an `Idempotency-Key`. A payee at another cell is reached through the cell's own forwarding.
- **Leaves out:** scheduled or repeating transfers, and any reversal. A correction is a new journal made by a person with the API.

### Activity
Lists the journals behind the person's recent entries (the last 90 days in the first ten accounts), newest first, twenty at a time. Opening a row reads the journal and shows its entries, the cell that holds them and when the read was made. A transfer sent again from this page is marked as a repeat, because a repeat writes nothing and only the page that sent it knows. An entry in an account kept at another cell says so.
- **Needs:** `GET /v1/accounts/{id}/entries` and `GET /v1/journals/{id}`.
- **Leaves out:** accounts beyond the first ten, entries older than 90 days, and export.

### Pay another bank
A payment in three steps, details, review and receipt, to another bank (a sort code and account number) or to an account inside this ledger (which is a transfer). It says at the top, on the form, on the review and on the receipt that the payment network is simulated and no real money moves. The receipt shows the payment's reference and a state line: held, sent, settled or returned. A cell started with `LEDGER_PAYMENT_SIMULATOR=on` also shows buttons to settle or return the payment; any other cell shows none, and the page asks each time the screen opens, with a request that changes nothing. The sort code and account number are kept in page variables for that one payment. They are wiped when the cell has answered, when the screen is left before sending and when signing out, and are never written to storage, the address or a log.
- **Needs:** `POST /v1/payments`, `GET /v1/payments/{id}`, and for the simulator `POST /v1/payments/{id}/simulate`.
- **Leaves out:** a real payment network (D-33 is open), payee names held by the cell, and any bank detail on the receipt.

### Products
Lists the kinds of account the cell can hold: a plain account, an account with an overdraft, an account in another currency and the settlement account the cell makes itself for payments to another bank. Each of the first three has an Open button that goes to the opening form with that kind chosen.
- **Needs:** nothing from the API to show the list, because the kernel has no route that lists account types. It is written in the page from the design. Opening uses `POST /v1/accounts`.
- **Leaves out:** interest, fees, cards and loans. A test on the page's text fails if one appears, so the add-on's products stay out of this repository. A second test opens an account of each kind through the API with the values the buttons carry.

### Payees and limits
Keeps saved payees (a name, a sort code and an account number) and two limits, one for a single payment and one for the day, in page variables only. Nothing is stored in the cell, in browser storage or in the address, and it is all gone when the person signs out or reloads; the screen says so. A payee is shown masked, and its Pay button takes the details to the payment form. The details leave the page in one place only: the payment request that uses them. A limit is a guard rail in this page. The page refuses a payment over it before sending and says in words that the kernel does not enforce it, so another page or a direct call to the cell is not stopped. The day is the day in UTC and counts what this page has sent since sign-in, once for each request key. Limits are compared as integers in minor units.
- **Needs:** no request of its own.
- **Leaves out:** keeping payees or limits anywhere that survives a reload, and enforcing a limit.

### Get started
A four-step walkthrough for a new cell: open an account that may overdraw, open a second, send 25.00 GBP between them and send the same transfer again to see the cell call it a repeat and write nothing. Each step shows what it did and can be skipped. Starting again makes new accounts and new keys and leaves every other account alone.
- **Needs:** only the requests the other screens make.
- **Leaves out:** funding. The first account may overdraw, so none is needed.

## How the page works
- **Themes.** Light and dark follow the system. The button in the header switches them for as long as the page is open. The choice is not stored.

- **The token** a sign-in returns is held in a variable and nowhere else: not in storage, a cookie, a URL or a log. Reloading the page signs you out.
- **Money** (D-32) is shown by `money.js` alone. The main figure is the amount in the currency's usual units, such as `123.45 GBP`, and the whole minor units sit beneath it (`12345 GBP in minor units`). It is made from the integer and the currency's exponent with integer arithmetic, so JPY has no decimals and KWD has three. Replies are read so that an amount stays text until `money.js` makes it an integer, which keeps the largest amounts exact. A currency with no exponent on the list is shown in minor units only. `currencies.js` is written from the kernel's own list by `scripts/gen_ui_currencies.py`, and a test compares it with the list the Rust code loads. Unit tests: `node --test scripts/ui_a11y/money.test.mjs`, also run by `pytest`.
- **Query strings** are made by one helper, `queryString` in `app.js`, which percent-encodes every value (the posting time, the cursor, the page size). The API decodes them (K-32). Unit tests: `node --test scripts/ui_a11y/query.test.mjs`, also run by `pytest`.
- **A transfer** has three steps. *Details*: from, to, amount and currency. The amount is typed in the currency's usual units (25.50 for pounds, 1234 for yen) and turned into integer minor units by `money.js` without floating point. One with too many decimal places, zero, not a plain number or too large is refused before anything is sent. *Review*: shows from, to, the amount and the request key the page made. Going back keeps what was typed. *Receipt*: the journal, whether it was new or a repeat, and where it was recorded. The key is kept while the details stay the same, so sending again (the receipt has a button for it) is a repeat the cell recognises and writes nothing for. Changing a detail, or choosing *Start a new transfer*, makes a new key. Focus moves to each step's heading.
- **Failures** are said in the page's own words, chosen from the status alone. Nothing the server sends in an error is shown, because it could quote an identifier.
- **Every response** carries a content security policy that allows only the page's own files, refuses framing, and says nothing is to be cached.
- **Accessibility** is checked in CI by `scripts/ui_a11y/check.mjs`, which runs axe-core in Chrome in every state (signed out, a failed sign-in, a locked-out one, each of the eight screens, the theme switched, signed out again; light and dark) and walks the page with the keyboard alone: through the header and the menu, and then every screen, where each visible control must take focus (a group of radio buttons is one stop). The browser journey in the integration job signs in, runs the walkthrough, makes a transfer and a payment, settles it, and visits every screen. To run it yourself: `cd scripts/ui_a11y && npm ci && node check.mjs`.
- **A real browser against a real API** is `crates/api/tests/ui_browser.rs`, run in the integration job. It serves the API over Postgres, drives the page through `scripts/ui_a11y/e2e.mjs`, and counts the journals in the database to prove a repeat wrote nothing.

This is a way to try the kernel. It is not the commercial console.
