# The ledger kernel

The kernel is the part of this repository that keeps a ledger: accounts, balanced journals, the
append-only entry log, the epoch fence and the invariants. It knows nothing about who the
customers are or what they are doing. A current-account product, a general-ledger book and a points programme all run
on it.

Read this page with [the design](design.md#data-model). The crates are `ledger-core` (types, no
I/O), `ledger-store` (the Postgres write path), `ledger-repl` (replication), `ledger-check` (the
invariant checker) and `conformance` (the tests that prove them).

## What the kernel holds

| Thing | What it is |
| --- | --- |
| Unit | What is counted: an ISO 4217 currency, or an asset with a three-letter code and a declared scale (points, kWh, shares). An asset's code cannot be a currency's. |
| Quantity | A signed integer count of the smallest part of one unit. |
| Money | A quantity of a currency: integer minor units plus an ISO 4217 code. It is unchanged, and it converts into a quantity. |
| Account | A balance in one unit, with a side it normally sits on, whether it may go below zero, and an epoch that fences its writers. |
| Journal | A set of postings that net to zero in every unit. A journal that does not balance cannot be built. |
| Entry | One leg of a journal on one account. Entries are never updated or deleted. A correction is a new journal. |

Nothing in the kernel uses floating point. A scale says how to show a count (1,250 at scale 3 is
`1.250`), and never takes part in arithmetic. The database keeps a unit's code, and the kernel
checks that a leg is in its account's unit. The scale belongs to the caller and to whatever layer
shows counts: the database cannot tell two scales of one code apart.

## Examples with no payments in them

`crates/conformance/tests/general_kernel.rs` runs two on the kernel and ends each with the
invariant checker:

- **A general-ledger book.** A sale with tax, a purchase, and the sale undone by a reversing
  journal. The book nets to zero across its accounts.
- **A points programme.** An issuer earns members points, a member gives some to another, and a
  member who spends points they do not have is declined and writes nothing. A leg in pounds on a
  points account is refused.

Run them with `make up`, then `cargo test -p conformance --test general_kernel -- --ignored`.

## What the kernel does not do

These belong in a layer above the kernel. The kernel gives such a layer accounts, journals and a
place to hang its own identifiers, and nothing more.

| Not done | Where it belongs |
| --- | --- |
| A chart of accounts: the tree, the names, which accounts are assets or liabilities | The layer that owns the book. It maps its chart onto account ids. |
| Dimensions: cost centre, project, product, counterparty analysis | The same layer. It keeps them beside the entries, keyed by the entry or journal id. |
| Period close: locking a month, carrying balances forward | A closing job in that layer that reads entries up to a watermark and posts closing journals. |
| Revaluation: restating a balance in another unit at a new rate | That layer works out the difference and posts it as a journal. The kernel never holds a rate. |
| Multiple books (statutory, management, tax) | One tenant or one set of accounts for each book, with journals posted to each by that layer. |
| Rounding, fees, interest, limits and approvals | The layer that owns the product. It decides amounts and the kernel records them. |

## Aliases

The kernel names the two ends of a transfer by where the money goes. Two names from banking
survive in `ledger-store`'s cross-cell transfer and in its SQL functions, because the tests, the
migrations that are already applied and the Python reference use them:

| Name in the code | What it means in the kernel |
| --- | --- |
| `payer` | The source account of a transfer: the account debited. |
| `payee` | The destination account of a transfer: the account credited. |

A test fails if any other banking word appears in a kernel crate, or in this page outside this
section.
