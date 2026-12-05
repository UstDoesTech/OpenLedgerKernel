//! K-10: the kernel with no banking terms in it. Two examples run on it, a general-ledger book and
//! a points programme, and each ends with the invariant checker finding nothing wrong.
//!
//! The examples use `Quantity` and `QuantityJournal` from `ledger-core` and post through
//! `LegWriter::post_quantity`, so a unit that is not a currency goes through the same single SQL
//! call, epoch fence and funds check as money does.
//!
//! The vocabulary test runs without a database. The examples need Postgres on port 5431: run them
//! with `make up`, then `cargo test -p conformance --test general_kernel -- --ignored`.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use ledger_check::{Options, check_cell};
use ledger_core::{
    AccountId, Asset, Currency, EntryId, JournalId, Quantity, QuantityJournal, QuantityPosting,
    TenantId,
};
use ledger_store::{Leg, LegError, LegWriter, Side, migrate};
use tokio_postgres::{Client, NoTls};

const TENANT: &str = "ten_acme";
const CELL: &str = "use1";

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

// ---- the vocabulary -------------------------------------------------------------------------

/// Words that belong to banking and not to a ledger. Built from parts so this file does not match
/// itself.
fn banking_words() -> Vec<String> {
    vec![
        ["pay", "er"].concat(),
        ["pay", "ee"].concat(),
        ["sort", " code"].concat(),
        ["sche", "me"].concat(),
        ["ban", "k"].concat(),
        ["ib", "an"].concat(),
        ["man", "date"].concat(),
    ]
}

fn rust_files(dir: &Path, out: &mut Vec<PathBuf>) {
    for e in fs::read_dir(dir).unwrap() {
        let p = e.unwrap().path();
        if p.is_dir() {
            rust_files(&p, out);
        } else if p.extension().is_some_and(|x| x == "rs") {
            out.push(p);
        }
    }
}

fn words_in(text: &str, words: &[String]) -> Vec<String> {
    let lower = text.to_lowercase();
    words
        .iter()
        .filter(|w| {
            lower.match_indices(w.as_str()).any(|(i, _)| {
                // "bank" must be a word of its own: "bankruptcy" is not what this looks for.
                let before = lower[..i].chars().next_back();
                !before.is_some_and(char::is_alphanumeric)
            })
        })
        .cloned()
        .collect()
}

#[test]
fn the_kernel_crates_name_no_banking_concept_except_the_documented_aliases() {
    let words = banking_words();
    // The aliases: the cross-cell transfer in `ledger-store` still calls its two accounts by the
    // names in `docs/kernel.md`, under "Aliases". Everything else is clear of every word.
    let aliased = [["pay", "er"].concat(), ["pay", "ee"].concat()];
    for krate in ["ledger-core", "ledger-repl", "ledger-check", "ledger-store"] {
        let mut files = Vec::new();
        rust_files(&root().join("crates").join(krate).join("src"), &mut files);
        for f in files {
            let found = words_in(&fs::read_to_string(&f).unwrap(), &words);
            for w in found {
                let ok = krate == "ledger-store" && aliased.contains(&w);
                assert!(ok, "{} names {w:?}", f.display());
            }
        }
    }
    // The shared test helpers and the examples in this file are clear of every word too.
    let me = fs::read_to_string(root().join("crates/conformance/tests/general_kernel.rs")).unwrap();
    let body = me
        .rsplit_once("// ---- the examples")
        .map(|(_, r)| r)
        .unwrap_or("");
    assert!(words_in(body, &words).is_empty());
}

#[test]
fn the_kernel_document_names_a_banking_word_only_in_its_aliases() {
    let doc = fs::read_to_string(root().join("docs/kernel.md")).unwrap();
    let (before, after) = doc.split_once("\n## Aliases").expect("an Aliases section");
    let rest = after.split_once("\n## ").map(|(_, r)| r).unwrap_or("");
    let words = banking_words();
    let found = words_in(&format!("{before}\n{rest}"), &words);
    assert!(
        found.is_empty(),
        "docs/kernel.md names {found:?} outside Aliases"
    );
}

#[test]
fn the_kernel_document_says_what_the_kernel_does_not_do() {
    let doc = fs::read_to_string(root().join("docs/kernel.md")).unwrap();
    for thing in [
        "chart of accounts",
        "dimensions",
        "period close",
        "revaluation",
        "multiple books",
    ] {
        assert!(
            doc.to_lowercase().contains(thing),
            "docs/kernel.md is silent on {thing}"
        );
    }
}

// ---- the examples ---------------------------------------------------------------------------

async fn connect() -> Client {
    let (client, conn) = tokio_postgres::Config::new()
        .host("127.0.0.1")
        .port(5431)
        .user("ledger")
        .dbname("postgres")
        .connect_timeout(Duration::from_secs(5))
        .connect(NoTls)
        .await
        .unwrap();
    tokio::spawn(conn);
    client
}

/// A fresh schema with the given accounts: `(id, unit code, may go below zero)`.
async fn book(schema: &str, accounts: &[(&str, &str, bool)]) -> Client {
    let mut c = connect().await;
    c.batch_execute(&format!("drop schema if exists {schema} cascade"))
        .await
        .unwrap();
    migrate(&mut c, schema).await.unwrap();
    for (id, unit, below_zero) in accounts {
        c.batch_execute(&format!(
            "insert into {schema}.account (tenant_id, id, kind, currency, normal_side, allow_negative, overdraft_limit)
               values ('{TENANT}', '{id}', 'internal', '{unit}', 'credit', {below_zero}, 0);
             insert into {schema}.epoch_fence (tenant_id, account_id, epoch, home) values ('{TENANT}', '{id}', 1, 'aws-lon-01')"
        ))
        .await
        .unwrap();
    }
    c
}

fn acc(id: &str) -> AccountId {
    id.parse().unwrap()
}

/// Posts every posting of a journal as one leg, a positive posting as a debit and a negative one
/// as a credit. The journal could not have been built unless it balanced.
async fn post(c: &Client, schema: &str, j: &QuantityJournal) -> Result<(), LegError> {
    let w = LegWriter::prepare(c, schema).await.unwrap();
    for (i, p) in j.postings().iter().enumerate() {
        let minor = p.quantity.minor();
        w.post_quantity(&Leg {
            tenant: TENANT.parse::<TenantId>().unwrap(),
            journal: j.id().clone(),
            account: p.account.clone(),
            leg: i as i16 + 1,
            side: if minor > 0 { Side::Debit } else { Side::Credit },
            amount: Quantity::new(minor.abs(), p.quantity.unit()),
            counterparty: None,
            origin: "aws-lon-01".to_owned(),
            epoch: 1,
            entry: format!("ent_{}{i}", j.id().as_str().trim_start_matches("jr_"))
                .parse::<EntryId>()
                .unwrap(),
        })
        .await?;
    }
    Ok(())
}

fn journal(id: &str, legs: &[(&str, i64, Quantity)]) -> QuantityJournal {
    let postings = legs
        .iter()
        .map(|(a, sign, q)| {
            let q = Quantity::new(sign * q.minor(), q.unit());
            QuantityPosting::new(acc(a), q)
        })
        .collect();
    QuantityJournal::new(id.parse::<JournalId>().unwrap(), postings).unwrap()
}

async fn balance(c: &Client, schema: &str, account: &str) -> i64 {
    c.query_one(
        &format!("select balance from {schema}.account where tenant_id = $1 and id = $2"),
        &[&TENANT, &account],
    )
    .await
    .unwrap()
    .get(0)
}

async fn healthy(c: &Client, schema: &str) {
    let found = check_cell(c, schema, CELL, &Options::default())
        .await
        .unwrap();
    assert_eq!(
        found,
        [],
        "the invariant checker found a violation in {schema}"
    );
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn a_general_ledger_book_passes_the_invariants() {
    let s = "k10_book";
    let c = book(
        s,
        &[
            ("acc_cash", "GBP", true),
            ("acc_revenue", "GBP", true),
            ("acc_tax", "GBP", true),
            ("acc_supplies", "GBP", true),
        ],
    )
    .await;
    let gbp = |m| Quantity::new(m, Currency::GBP);
    // A sale of 1,000 with 200 of tax, then a purchase of 300, then the sale undone.
    let sale = journal(
        "jr_sale",
        &[
            ("acc_cash", 1, gbp(1200)),
            ("acc_revenue", -1, gbp(1000)),
            ("acc_tax", -1, gbp(200)),
        ],
    );
    post(&c, s, &sale).await.unwrap();
    post(
        &c,
        s,
        &journal(
            "jr_buy",
            &[("acc_supplies", 1, gbp(300)), ("acc_cash", -1, gbp(300))],
        ),
    )
    .await
    .unwrap();
    post(&c, s, &sale.reversal("jr_undo".parse().unwrap()).unwrap())
        .await
        .unwrap();
    // Debits take from a credit-normal account, so the book nets to zero across every account.
    let mut sum = 0;
    for a in ["acc_cash", "acc_revenue", "acc_tax", "acc_supplies"] {
        sum += balance(&c, s, a).await;
    }
    assert_eq!(sum, 0);
    assert_eq!(balance(&c, s, "acc_supplies").await, -300);
    healthy(&c, s).await;
    c.batch_execute(&format!("drop schema {s} cascade"))
        .await
        .unwrap();
}

#[tokio::test]
#[ignore = "needs Postgres on port 5431"]
async fn a_points_programme_passes_the_invariants() {
    let s = "k10_points";
    let pts = Asset::new("PTS", 0).unwrap();
    // The issuer may go below zero. A member may not.
    let c = book(
        s,
        &[
            ("acc_issuer", "PTS", true),
            ("acc_ada", "PTS", false),
            ("acc_bo", "PTS", false),
        ],
    )
    .await;
    let p = |m| Quantity::new(m, pts);
    post(
        &c,
        s,
        &journal(
            "jr_earn",
            &[("acc_issuer", 1, p(40)), ("acc_ada", -1, p(40))],
        ),
    )
    .await
    .unwrap();
    post(
        &c,
        s,
        &journal("jr_give", &[("acc_ada", 1, p(15)), ("acc_bo", -1, p(15))]),
    )
    .await
    .unwrap();
    // A member cannot spend points they do not have, and the refusal writes nothing.
    let too_much = journal(
        "jr_over",
        &[("acc_bo", 1, p(100)), ("acc_issuer", -1, p(100))],
    );
    assert!(matches!(
        post(&c, s, &too_much).await,
        Err(LegError::InsufficientFunds(_))
    ));
    assert_eq!(
        (
            balance(&c, s, "acc_issuer").await,
            balance(&c, s, "acc_ada").await,
            balance(&c, s, "acc_bo").await
        ),
        (-40, 25, 15)
    );
    // A count of points is not pounds: the account is in points, so a leg in pounds is refused.
    let pounds = journal(
        "jr_pounds",
        &[
            ("acc_ada", 1, Quantity::new(1, Currency::GBP)),
            ("acc_issuer", -1, Quantity::new(1, Currency::GBP)),
        ],
    );
    assert!(matches!(
        post(&c, s, &pounds).await,
        Err(LegError::CurrencyMismatch(_))
    ));
    healthy(&c, s).await;
    c.batch_execute(&format!("drop schema {s} cascade"))
        .await
        .unwrap();
}
