//! K-28: a caller paging an account's entries never skips or repeats an entry across a failover.
//! The cursor is an (epoch, sequence) position, and a new home writes at a higher epoch, so the
//! order of the surviving entries does not change. Real Postgres on ports 5431 to 5433.
//!
//! `scripts/local_nodes.sh start`, then
//! `cargo test -p conformance --test entry_pages -- --ignored --test-threads=1`.

use std::time::Duration;

use ledger_core::{AccountId, Currency, EntryId, JournalId, Money, TenantId};
use ledger_repl::{Fence, install_fence, pull_all};
use ledger_store::entries::{self, EntryCursor, EntryFilter};
use ledger_store::{Leg, LegWriter, Side, migrate};
use tokio_postgres::{Client, NoTls};

const TENANT: &str = "ten_acme";
const SCHEMA: &str = "k28_failover";
const OLD: &str = "aws-lon-01";
const NEW: &str = "azure-lon-01";

async fn connect(port: u16) -> Client {
    let (client, conn) = tokio_postgres::Config::new()
        .host("127.0.0.1")
        .port(port)
        .user("ledger")
        .dbname("postgres")
        .connect_timeout(Duration::from_secs(5))
        .connect(NoTls)
        .await
        .unwrap();
    tokio::spawn(conn);
    client
}

/// A cell with accounts a and b at epoch 1, homed at the old home.
async fn cell(port: u16) -> Client {
    let mut c = connect(port).await;
    c.batch_execute(&format!("drop schema if exists {SCHEMA} cascade"))
        .await
        .unwrap();
    migrate(&mut c, SCHEMA).await.unwrap();
    c.batch_execute(&format!(
        "insert into {SCHEMA}.account (tenant_id, id, kind, currency, normal_side, allow_negative) values
           ('{TENANT}', 'acc_a', 'customer', 'GBP', 'credit', true),
           ('{TENANT}', 'acc_b', 'customer', 'GBP', 'credit', true);
         insert into {SCHEMA}.epoch_fence (tenant_id, account_id, epoch, home) values
           ('{TENANT}', 'acc_a', 1, '{OLD}'), ('{TENANT}', 'acc_b', 1, '{OLD}')"
    ))
    .await
    .unwrap();
    c
}

/// Journal `n` moves `n` from acc_a to acc_b, written at `epoch`.
async fn journal(c: &Client, n: i64, epoch: i64, origin: &str) {
    let w = LegWriter::prepare(c, SCHEMA).await.unwrap();
    for (i, (acc, side)) in [("acc_a", Side::Debit), ("acc_b", Side::Credit)]
        .into_iter()
        .enumerate()
    {
        w.post(&Leg {
            tenant: TENANT.parse::<TenantId>().unwrap(),
            journal: format!("jr_e{epoch}n{n}").parse::<JournalId>().unwrap(),
            account: acc.parse::<AccountId>().unwrap(),
            leg: i as i16 + 1,
            side,
            amount: Money::new(n, "GBP".parse::<Currency>().unwrap()),
            counterparty: None,
            origin: origin.to_owned(),
            epoch,
            entry: format!("ent_e{epoch}n{n}x{i}").parse::<EntryId>().unwrap(),
        })
        .await
        .unwrap();
    }
}

async fn fence_both(c: &Client, epoch: i64, prev_epoch: i64, cutoff: i64) {
    for account in ["acc_a", "acc_b"] {
        install_fence(
            c,
            SCHEMA,
            &Fence {
                tenant: TENANT.to_owned(),
                account: account.to_owned(),
                epoch,
                home: NEW.to_owned(),
                prev_epoch,
                prev_cutoff_seq: cutoff,
            },
        )
        .await
        .unwrap();
    }
}

/// One page of acc_a after `after`, as positions.
async fn positions(c: &Client, after: Option<(i64, i64)>, limit: i64) -> Vec<(i64, i64)> {
    entries::page(
        c,
        SCHEMA,
        &TENANT.parse::<TenantId>().unwrap(),
        &"acc_a".parse::<AccountId>().unwrap(),
        EntryFilter {
            after: after.map(|(epoch, seq)| EntryCursor { epoch, seq }),
            ..EntryFilter::default()
        },
        limit,
    )
    .await
    .unwrap()
    .rows
    .iter()
    .map(|r| (r.epoch, r.seq))
    .collect()
}

/// Every page of acc_a, two at a time, joined.
async fn walk(c: &Client) -> Vec<(i64, i64)> {
    let mut all: Vec<(i64, i64)> = Vec::new();
    loop {
        let page = positions(c, all.last().copied(), 2).await;
        if page.is_empty() {
            return all;
        }
        all.extend(page);
    }
}

async fn drop_all() {
    for p in [5431, 5432, 5433] {
        connect(p)
            .await
            .batch_execute(&format!("drop schema if exists {SCHEMA} cascade"))
            .await
            .unwrap();
    }
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn a_page_never_skips_or_repeats_an_entry_across_a_failover() {
    let (old, new, third) = (cell(5431).await, cell(5432).await, cell(5433).await);
    for n in 1..=3 {
        journal(&old, n, 1, OLD).await;
    }
    for dest in [&new, &third] {
        pull_all(&old, dest, SCHEMA, TENANT, OLD, 50).await.unwrap();
    }
    // The old home writes a tail that nobody else has yet.
    for n in 4..=5 {
        journal(&old, n, 1, OLD).await;
    }

    // A caller reads from the old home and stops part-way, in one case inside the tail.
    let log = |v: &[(i64, i64)]| v.to_vec();
    assert_eq!(
        walk(&old).await,
        log(&[(1, 1), (1, 2), (1, 3), (1, 4), (1, 5)])
    );
    let stopped_early = positions(&old, None, 2).await;
    assert_eq!(stopped_early, [(1, 1), (1, 2)]);
    let stopped_in_tail = positions(&old, None, 4).await;
    assert_eq!(stopped_in_tail.last(), Some(&(1, 4)));

    // The standby is promoted at what it had, and writes at the next epoch.
    fence_both(&new, 2, 1, 3).await;
    for n in 6..=7 {
        journal(&new, n, 2, NEW).await;
    }
    let survivors = log(&[(1, 1), (1, 2), (1, 3), (2, 1), (2, 2)]);

    // The caller carries on at the new home from each place it stopped.
    assert_eq!(
        positions(&new, Some((1, 2)), 10).await,
        [(1, 3), (2, 1), (2, 2)],
        "from the early stop: nothing repeated, nothing skipped"
    );
    assert_eq!(
        positions(&new, Some((1, 4)), 10).await,
        [(2, 1), (2, 2)],
        "from inside the voided tail: the new epoch is all there is after it"
    );
    assert_eq!(walk(&new).await, survivors);

    // A third cell that follows the new home gives the same answer.
    fence_both(&third, 2, 1, 3).await;
    pull_all(&new, &third, SCHEMA, TENANT, NEW, 50)
        .await
        .unwrap();
    assert_eq!(walk(&third).await, survivors);

    // The old home, before it hears of the fence, still shows its tail. Once it does, its tail is
    // gone from the pages, and after it takes the new epoch it agrees with everyone.
    assert_eq!(walk(&old).await.len(), 5);
    fence_both(&old, 2, 1, 3).await;
    assert_eq!(walk(&old).await, log(&[(1, 1), (1, 2), (1, 3)]));
    pull_all(&new, &old, SCHEMA, TENANT, NEW, 50).await.unwrap();
    assert_eq!(walk(&old).await, survivors);

    // The highest position the cell holds, which `Ledger-Watermark` reports.
    let page = entries::page(
        &new,
        SCHEMA,
        &TENANT.parse::<TenantId>().unwrap(),
        &"acc_a".parse::<AccountId>().unwrap(),
        EntryFilter::default(),
        1,
    )
    .await
    .unwrap();
    assert_eq!(page.high_water, Some((2, 2)));
    drop_all().await;
}
