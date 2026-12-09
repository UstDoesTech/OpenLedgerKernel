//! Opening and reading accounts at their home cell, for the API service.
//!
//! The account row and its first epoch are written in one SQL call. Which cell is home, and at
//! which epoch, is the control plane's to say, so the caller passes both in. See
//! `docs/design.md#cells-homes-and-epochs`.

use ledger_core::{AccountId, Currency, TenantId};
use tokio_postgres::Client;

use crate::LegError;
use crate::leg::classify;
use crate::validate_schema_name;

/// An account to open.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NewAccount {
    pub tenant: TenantId,
    pub account: AccountId,
    pub currency: Currency,
    /// How far below zero the account may go, in minor units. Zero for none.
    pub overdraft_limit: i64,
    /// The cell that is home for the account.
    pub home: String,
    /// The epoch the control plane gave it.
    pub epoch: i64,
}

/// What a cell holds for an account.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AccountRecord {
    pub account: String,
    pub currency: String,
    pub balance: i64,
    pub overdraft_limit: i64,
}

/// Opens the account and its first epoch. True when this call made the account, false when it
/// was already there and nothing was written.
pub async fn open(client: &Client, schema: &str, a: &NewAccount) -> Result<bool, LegError> {
    validate_schema_name(schema)?;
    if a.overdraft_limit < 0 {
        return Err(LegError::NotPositive);
    }
    let row = client
        .query_one(
            &format!("select {schema}.open_account($1,$2,$3,$4,$5,$6)"),
            &[
                &a.tenant.as_str(),
                &a.account.as_str(),
                &a.currency.to_string(),
                &a.overdraft_limit,
                &a.home,
                &a.epoch,
            ],
        )
        .await
        .map_err(classify)?;
    Ok(row.get(0))
}

/// The account as this cell holds it, or none when the tenant has no such account here. Another
/// tenant's account is none too, so its existence does not show.
pub async fn get(
    client: &Client,
    schema: &str,
    tenant: &TenantId,
    account: &AccountId,
) -> Result<Option<AccountRecord>, LegError> {
    validate_schema_name(schema)?;
    let row = client
        .query_opt(
            &format!(
                "select id::text, currency::text, balance, overdraft_limit \
                 from {schema}.account where tenant_id = $1::text and id = $2::text and kind = 'customer'"
            ),
            &[&tenant.as_str(), &account.as_str()],
        )
        .await
        .map_err(classify)?;
    Ok(row.map(|r| AccountRecord {
        account: r.get(0),
        currency: r.get(1),
        balance: r.get(2),
        overdraft_limit: r.get(3),
    }))
}

/// One account in a list. Only what a list shows: no balance and no personal data.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AccountSummary {
    pub account: String,
    pub currency: String,
    /// When the account was made at this cell, in microseconds since 1970. Part of the cursor.
    pub created_micros: i64,
    /// The highest (epoch, sequence) this cell holds an entry for on the account, which says how
    /// far this cell's copy has got. `None` when it holds no entry yet.
    pub position: Option<(i64, i64)>,
}

/// Where the next page starts: after this account, in (creation time, id) order.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AccountCursor {
    pub created_micros: i64,
    pub account: String,
}

/// The tenant's accounts held at this cell, oldest first and by id within the same instant, at most
/// `limit` of them, starting after `after`. An account made while a caller pages through arrives
/// after the last one made before it, so a page never skips or repeats an account that was there
/// when the first page was read. Another tenant's accounts, and the cell's own internal accounts,
/// are never in the list.
pub async fn list(
    client: &Client,
    schema: &str,
    tenant: &TenantId,
    after: Option<&AccountCursor>,
    limit: i64,
) -> Result<Vec<AccountSummary>, LegError> {
    validate_schema_name(schema)?;
    let (micros, id) = after.map_or((None, None), |c| {
        (Some(c.created_micros), Some(c.account.as_str()))
    });
    let rows = client
        .query(
            &format!(
                "select a.id::text, a.currency::text, \
                        floor(extract(epoch from a.created_at) * 1000000)::bigint as micros, \
                        e.epoch, e.seq \
                 from {schema}.account a \
                 left join lateral ( \
                     select epoch, seq from {schema}.entry \
                      where tenant_id = a.tenant_id and account_id = a.id \
                      order by epoch desc, seq desc limit 1) e on true \
                 where a.tenant_id = $1::text and a.kind = 'customer' \
                   and ($2::bigint is null or \
                        (floor(extract(epoch from a.created_at) * 1000000)::bigint, a.id::text collate \"C\") \
                          > ($2::bigint, $3::text collate \"C\")) \
                 order by micros, a.id::text collate \"C\" \
                 limit $4"
            ),
            &[&tenant.as_str(), &micros, &id, &limit],
        )
        .await
        .map_err(classify)?;
    Ok(rows
        .into_iter()
        .map(|r| AccountSummary {
            account: r.get(0),
            currency: r.get(1),
            created_micros: r.get(2),
            position: r.get::<_, Option<i64>>(3).zip(r.get::<_, Option<i64>>(4)),
        })
        .collect())
}
