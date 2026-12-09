//! Reading entries and journals for the API. Reads only: nothing here writes.
//!
//! Entries are returned in (epoch, sequence) order, the order the home wrote them in. That order
//! does not change when an account fails over, because a new home writes at a higher epoch, so a
//! cursor of (epoch, sequence) never skips or repeats an entry that survives the failover. An entry
//! that a fence voided is left out, even before it has moved to quarantine.

use ledger_core::{AccountId, JournalId, TenantId};
use tokio_postgres::Client;

use crate::LegError;
use crate::leg::classify;
use crate::validate_schema_name;

/// The void rule of `entry_is_void` in the migration, written out with the schema in front of the
/// table, because that function finds `epoch_fence` through the session's search path and a pooled
/// API connection does not set one. `e` is the entry's alias. An entry is void when a fence for a
/// later epoch cut it off: its sequence is past the cutoff, or its epoch was skipped over.
fn not_void(schema: &str) -> String {
    format!(
        "not exists (select 1 from {schema}.epoch_fence f \
           where f.tenant_id = e.tenant_id and f.account_id = e.account_id \
             and ((f.prev_epoch = e.epoch and e.seq > f.prev_cutoff_seq) \
               or (f.prev_epoch < e.epoch and e.epoch < f.epoch)))"
    )
}

/// One entry of an account, as a caller sees it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EntryRow {
    pub entry: String,
    pub journal: String,
    pub account: String,
    pub epoch: i64,
    pub seq: i64,
    /// `debit` or `credit`.
    pub side: String,
    /// Always zero or more: the side says which way it moved.
    pub amount: i64,
    /// When the entry was written, as RFC 3339 in UTC with microseconds.
    pub posted_at: String,
    /// The value date, `YYYY-MM-DD`, when the entry has one.
    pub value_date: Option<String>,
}

/// Where the next page starts: after this (epoch, sequence).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EntryCursor {
    pub epoch: i64,
    pub seq: i64,
}

/// What a page asks for besides the account.
#[derive(Debug, Clone, Copy, Default)]
pub struct EntryFilter<'a> {
    /// Start after this position.
    pub after: Option<EntryCursor>,
    /// Written at or after this time, RFC 3339 in UTC, already checked by the caller.
    pub posted_from: Option<&'a str>,
    /// Written before this time, in the same form.
    pub posted_to: Option<&'a str>,
}

/// A page of an account's entries and the highest position the cell holds for it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EntryPage {
    pub rows: Vec<EntryRow>,
    /// The highest (epoch, sequence) of any entry the cell holds for the account, or `None`.
    pub high_water: Option<(i64, i64)>,
}

/// At most `limit` entries of the account after `after`, in (epoch, sequence) order, written
/// no earlier than `posted_from` and before `posted_to` when those are given. The two times are
/// RFC 3339 in UTC and the caller has checked them. An entry a fence voided is not returned.
pub async fn page(
    client: &Client,
    schema: &str,
    tenant: &TenantId,
    account: &AccountId,
    filter: EntryFilter<'_>,
    limit: i64,
) -> Result<EntryPage, LegError> {
    validate_schema_name(schema)?;
    let void = not_void(schema);
    let EntryFilter {
        after,
        posted_from,
        posted_to,
    } = filter;
    let (epoch, seq) = after.map_or((None, None), |c| (Some(c.epoch), Some(c.seq)));
    let rows = client
        .query(
            &format!(
                "select e.id::text, e.journal_id::text, e.account_id::text, e.epoch, e.seq, e.kind, \
                        abs(e.amount), \
                        to_char(e.created_at at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"'), \
                        to_char(e.value_date, 'YYYY-MM-DD') \
                 from {schema}.entry e \
                 where e.tenant_id = $1::text and e.account_id = $2::text \
                   and {void} \
                   and ($3::bigint is null or (e.epoch, e.seq) > ($3::bigint, $4::bigint)) \
                   and ($5::text is null or e.created_at >= $5::timestamptz) \
                   and ($6::text is null or e.created_at <  $6::timestamptz) \
                 order by e.epoch, e.seq \
                 limit $7"
            ),
            &[
                &tenant.as_str(),
                &account.as_str(),
                &epoch,
                &seq,
                &posted_from,
                &posted_to,
                &limit,
            ],
        )
        .await
        .map_err(classify)?;
    let high = client
        .query_opt(
            &format!(
                "select e.epoch, e.seq from {schema}.entry e \
                  where e.tenant_id = $1::text and e.account_id = $2::text \
                    and {void} \
                  order by e.epoch desc, e.seq desc limit 1"
            ),
            &[&tenant.as_str(), &account.as_str()],
        )
        .await
        .map_err(classify)?;
    Ok(EntryPage {
        rows: rows
            .into_iter()
            .map(|r| EntryRow {
                entry: r.get(0),
                journal: r.get(1),
                account: r.get(2),
                epoch: r.get(3),
                seq: r.get(4),
                side: r.get(5),
                amount: r.get(6),
                posted_at: r.get(7),
                value_date: r.get(8),
            })
            .collect(),
        high_water: high.map(|r| (r.get(0), r.get(1))),
    })
}

/// One leg of a journal.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct JournalLeg {
    pub account: String,
    pub side: String,
    pub amount: i64,
    pub currency: String,
}

/// A journal as this cell holds it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct JournalRecord {
    pub journal: String,
    pub kind: String,
    pub state: String,
    pub effective_date: String,
    pub command: Option<String>,
    pub posted_at: String,
    /// The legs this cell holds, in leg order. A journal across cells has its other legs there.
    pub legs: Vec<JournalLeg>,
}

/// The journal, or `None` when the tenant has none by that id. Another tenant's journal is
/// `None` too, so the two cannot be told apart.
pub async fn journal(
    client: &Client,
    schema: &str,
    tenant: &TenantId,
    id: &JournalId,
) -> Result<Option<JournalRecord>, LegError> {
    validate_schema_name(schema)?;
    let void = not_void(schema);
    let Some(j) = client
        .query_opt(
            &format!(
                "select id::text, type::text, state, to_char(effective_date, 'YYYY-MM-DD'), \
                        command_id::text, \
                        to_char(created_at at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"') \
                 from {schema}.journal where tenant_id = $1::text and id = $2::text"
            ),
            &[&tenant.as_str(), &id.as_str()],
        )
        .await
        .map_err(classify)?
    else {
        return Ok(None);
    };
    let legs = client
        .query(
            &format!(
                "select e.account_id::text, e.kind, abs(e.amount), a.currency::text \
                 from {schema}.entry e \
                 join {schema}.account a on a.tenant_id = e.tenant_id and a.id = e.account_id \
                 where e.tenant_id = $1::text and e.journal_id = $2::text \
                   and {void} \
                 order by e.leg, e.account_id::text collate \"C\""
            ),
            &[&tenant.as_str(), &id.as_str()],
        )
        .await
        .map_err(classify)?;
    Ok(Some(JournalRecord {
        journal: j.get(0),
        kind: j.get(1),
        state: j.get(2),
        effective_date: j.get(3),
        command: j.get(4),
        posted_at: j.get(5),
        legs: legs
            .into_iter()
            .map(|r| JournalLeg {
                account: r.get(0),
                side: r.get(1),
                amount: r.get(2),
                currency: r.get(3),
            })
            .collect(),
    }))
}
