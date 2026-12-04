//! K-09: a cross-cell journal is finished at the payee's current home, even when the payee failed
//! over after the send. Real Postgres on ports 5431 to 5433.
//! `cargo test -p conformance --test recovery_homes -- --ignored --test-threads=1`.

mod common;

use std::collections::BTreeMap;
use std::sync::Arc;
use std::time::Duration;

use common::*;
use control_plane::{
    ControlPlane, InMemoryControlPlane, NodeId, Orchestrator, PgCell, SystemClock,
};
use ledger_core::TenantId;
use ledger_store::cross_cell::{self, CellRef};

const PAYER: &str = "acc_wpayer";
const PAYEE: &str = "acc_wpayee";

async fn lab(schema: &str) -> (Lab, Vec<tokio_postgres::Client>) {
    let spec = [
        ("acc_treasury", 0, true),
        (PAYER, 0, false),
        (PAYEE, 1, false),
    ];
    let lab = Lab::new(schema, &spec).await;
    let cells = lab.cells().await;
    lab.fund(PAYER, 1_000).await;
    lab.settle().await;
    (lab, cells)
}

/// Fails the payee over from cell 1 to cell `to` and returns the new epoch.
async fn fail_payee_over(lab: &Lab, to: usize) -> i64 {
    let node = |i: usize| -> NodeId { NAMES[i].parse().unwrap() };
    let control =
        InMemoryControlPlane::new(Duration::from_secs(3600), Arc::new(SystemClock::new()));
    control
        .register(&PAYEE.parse().unwrap(), &node(1))
        .await
        .unwrap();
    let mut cells = BTreeMap::new();
    for (i, port) in PORTS.iter().enumerate() {
        cells.insert(
            node(i),
            PgCell::new(Arc::new(connect(*port).await), &lab.schema, TENANT),
        );
    }
    let orchestrator = Orchestrator::new(control, cells, Duration::from_secs(5));
    let done = orchestrator
        .promote(&PAYEE.parse().unwrap(), &node(to))
        .await
        .unwrap();
    assert!(done.not_installed.is_empty());
    done.fence.epoch.0 as i64
}

fn refs<'a>(cells: &'a [tokio_postgres::Client]) -> Vec<CellRef<'a>> {
    NAMES
        .iter()
        .zip(cells)
        .map(|(name, client)| CellRef { name, client })
        .collect()
}

/// The value between legs: every pair's sending account at its payer's cell and its receiving
/// account at its payee's cell. It is zero once everything is received.
async fn in_transit_total(lab: &Lab, cells: &[tokio_postgres::Client]) -> i64 {
    let mut total = 0;
    for (from, to) in pairs() {
        let (sending, receiving) = transit(from, to);
        total += lab.balance(&cells[from], &sending).await;
        total += lab.balance(&cells[to], &receiving).await;
    }
    total
}

async fn run(schema: &str, to: usize) {
    let (lab, cells) = lab(schema).await;
    let tenant: TenantId = TENANT.parse().unwrap();
    // Sent while the payee is homed at cell 1; the journal names cell 1 as the payee's cell.
    let t = lab.cross("jr_moved", PAYER, PAYEE, 300, &one);
    assert_eq!(t.payee_cell, NAMES[1]);
    cross_cell::send(&cells[0], schema, &t).await.unwrap();
    lab.settle().await;

    // The payee then fails over to cell `to`, which is the payer's own cell when `to` is 0.
    let epoch = fail_payee_over(&lab, to).await;
    assert!(epoch >= 2);
    lab.settle().await;
    let moved = lab_with_home(&lab, PAYEE, to);

    // A pass for a cell that did not send it finds and settles nothing.
    let home_of = |a: &str| (a == PAYEE).then(|| NAMES[to].to_owned());
    let other = if to == 2 { 1 } else { 2 };
    let none = cross_cell::recover_at_homes(
        refs(&cells)[other],
        &refs(&cells),
        schema,
        &tenant,
        &home_of,
    )
    .await
    .unwrap();
    assert_eq!(
        (none.found, none.settled.len()),
        (0, 0),
        "only the payer's own cell may settle"
    );
    assert_eq!(
        in_transit_total(&lab, &cells).await,
        300,
        "still between legs"
    );

    // The payer's cell finishes it at the payee's current home.
    let done =
        cross_cell::recover_at_homes(refs(&cells)[0], &refs(&cells), schema, &tenant, &home_of)
            .await
            .unwrap();
    assert_eq!(done.settled, ["jr_moved"]);
    lab.settle().await;
    assert_eq!(
        moved.balance(&cells[to], PAYEE).await,
        300,
        "paid at the current home"
    );
    assert_eq!(moved.balance(&cells[0], PAYER).await, 700);
    for c in &cells {
        assert_eq!(
            moved.balance(c, PAYEE).await,
            300,
            "every cell sees it once"
        );
    }
    assert_eq!(
        in_transit_total(&lab, &cells).await,
        0,
        "the in-transit accounts net to zero"
    );

    // Nothing is left, and a repeat changes nothing.
    let again =
        cross_cell::recover_at_homes(refs(&cells)[0], &refs(&cells), schema, &tenant, &home_of)
            .await
            .unwrap();
    assert_eq!((again.found, again.settled.len()), (0, 0));
    lab.assert_healthy(false).await;
    lab.drop_all().await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn a_payee_that_failed_over_to_a_third_cell_is_paid_there() {
    run("k09_third", 2).await;
}

#[tokio::test]
#[ignore = "needs Postgres on ports 5431-5433"]
async fn a_payee_that_failed_over_to_the_payers_own_cell_is_paid_without_leaving_it() {
    run("k09_payer", 0).await;
}
