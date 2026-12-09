//! Paying out (K-30, D-33): the settlement account, the payment record and the journals
//! that move a payment's value in and, if it comes back, out again.
//!
//! Nothing here sees the payee's details. The record holds the payer, the settlement account, the amount
//! and the state, and the journals hold entries. See `docs/design.md#payments`.

use ledger_core::{AccountId, JournalId, Money, PaymentId, TenantId};
use tokio_postgres::Client;

use crate::LegError;
use crate::cross_cell::entry_id;
use crate::leg::classify;
use crate::validate_schema_name;

/// Where a payment is.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    /// The payer's money is in the settlement account and the rail has not been given the payment.
    Held,
    /// The rail has it.
    Sent,
    /// The payee has the money.
    Settled,
    /// The money went back to the payer, by a second journal.
    Returned,
}

impl State {
    pub fn as_str(self) -> &'static str {
        match self {
            State::Held => "held",
            State::Sent => "sent",
            State::Settled => "settled",
            State::Returned => "returned",
        }
    }

    fn parse(s: &str) -> Option<State> {
        Some(match s {
            "held" => State::Held,
            "sent" => State::Sent,
            "settled" => State::Settled,
            "returned" => State::Returned,
            _ => return None,
        })
    }
}

/// A payment as the cell holds it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Payment {
    pub id: PaymentId,
    pub state: State,
    pub payer: AccountId,
    pub settlement: AccountId,
    pub amount: Money,
    pub journal: JournalId,
    pub return_journal: Option<JournalId>,
}

/// What posting a payment or its return did.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Posted {
    pub watermark: i64,
    /// True when it had been done before and nothing was written.
    pub replayed: bool,
}

/// A payment to post: the value moves from the payer to the settlement account.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NewPayment {
    pub tenant: TenantId,
    pub payment: PaymentId,
    pub journal: JournalId,
    /// Who asked, such as `usr_ada`.
    pub actor: String,
    pub payer: AccountId,
    pub settlement: AccountId,
    pub amount: Money,
    pub cell: String,
    pub payer_epoch: i64,
    pub settlement_epoch: i64,
}

/// Makes the settlement account if it is not there, moves the payment's value into it and records
/// the payment as held, in one call. Insufficient funds fails the call and writes nothing, not even
/// the account.
pub async fn post(client: &Client, schema: &str, p: &NewPayment) -> Result<Posted, LegError> {
    validate_schema_name(schema)?;
    if p.amount.minor() <= 0 {
        return Err(LegError::NotPositive);
    }
    let row = client
        .query_one(
            &format!(
                "select * from {schema}.post_payment($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)"
            ),
            &[
                &p.tenant.as_str(),
                &p.payment.as_str(),
                &p.journal.as_str(),
                &p.actor,
                &p.payer.as_str(),
                &p.settlement.as_str(),
                &p.amount.minor(),
                &p.amount.currency().to_string(),
                &p.cell,
                &p.payer_epoch,
                &p.settlement_epoch,
                &entry_id(&p.journal, 1),
                &entry_id(&p.journal, 2),
            ],
        )
        .await
        .map_err(classify)?;
    Ok(Posted {
        watermark: row.get("watermark"),
        replayed: row.get("replayed"),
    })
}

/// Moves a payment from held to sent, or from sent to settled. Asking for the state it is in
/// changes nothing. Any other move is refused.
pub async fn advance(
    client: &Client,
    schema: &str,
    tenant: &TenantId,
    payment: &PaymentId,
    to: State,
) -> Result<State, LegError> {
    validate_schema_name(schema)?;
    let row = client
        .query_one(
            &format!("select {schema}.advance_payment($1,$2,$3)"),
            &[&tenant.as_str(), &payment.as_str(), &to.as_str()],
        )
        .await
        .map_err(classify)?;
    let state: String = row.get(0);
    State::parse(&state).ok_or(LegError::BadId(state))
}

/// What returning a payment needs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Return {
    pub tenant: TenantId,
    pub payment: PaymentId,
    /// The reversing journal. A new journal: the payment's own is left as it was.
    pub journal: JournalId,
    pub actor: String,
    pub cell: String,
    pub payer_epoch: i64,
    pub settlement_epoch: i64,
}

/// Gives the value back to the payer with a reversing journal and marks the payment returned. The
/// payment's first journal and its entries are not touched. A settled payment is refused.
pub async fn return_payment(client: &Client, schema: &str, r: &Return) -> Result<Posted, LegError> {
    validate_schema_name(schema)?;
    let row = client
        .query_one(
            &format!("select * from {schema}.return_payment($1,$2,$3,$4,$5,$6,$7,$8,$9)"),
            &[
                &r.tenant.as_str(),
                &r.payment.as_str(),
                &r.journal.as_str(),
                &r.actor,
                &r.cell,
                &r.payer_epoch,
                &r.settlement_epoch,
                &entry_id(&r.journal, 1),
                &entry_id(&r.journal, 2),
            ],
        )
        .await
        .map_err(classify)?;
    Ok(Posted {
        watermark: row.get("watermark"),
        replayed: row.get("replayed"),
    })
}

/// One payment, or none when this cell has none for the tenant.
pub async fn get(
    client: &Client,
    schema: &str,
    tenant: &TenantId,
    payment: &PaymentId,
) -> Result<Option<Payment>, LegError> {
    validate_schema_name(schema)?;
    let row = client
        .query_opt(
            &format!(
                "select state, payer_account_id::text, settlement_account::text, amount, currency::text, \
                 journal_id::text, return_journal_id::text \
                 from {schema}.payment where tenant_id = $1::text and id = $2::text"
            ),
            &[&tenant.as_str(), &payment.as_str()],
        )
        .await
        .map_err(classify)?;
    let Some(r) = row else { return Ok(None) };
    let bad = |what: String| LegError::BadId(what);
    let state: String = r.get(0);
    let payer: String = r.get(1);
    let settlement: String = r.get(2);
    let minor: i64 = r.get(3);
    let currency: String = r.get(4);
    let journal: String = r.get(5);
    let return_journal: Option<String> = r.get(6);
    Ok(Some(Payment {
        id: payment.clone(),
        state: State::parse(&state).ok_or_else(|| bad(state))?,
        payer: payer.parse().map_err(|_| bad(payer))?,
        settlement: settlement.parse().map_err(|_| bad(settlement))?,
        amount: Money::new(minor, currency.parse().map_err(|_| bad(currency))?),
        journal: journal.parse().map_err(|_| bad(journal))?,
        return_journal: match return_journal {
            Some(j) => Some(j.parse().map_err(|_| bad(j))?),
            None => None,
        },
    }))
}

/// Where a page of payments starts: after this payment, in (creation time, id) order.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PaymentCursor {
    pub created_micros: i64,
    pub payment: String,
}

/// A payment and when it was made, in microseconds since 1970. The time is part of the cursor.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Listed {
    pub payment: Payment,
    pub created_micros: i64,
}

/// The tenant's payments held at this cell, oldest first, from after the cursor. Asks for `limit`
/// rows, so a caller that wants a page asks for one more to learn whether there is another.
pub async fn list(
    client: &Client,
    schema: &str,
    tenant: &TenantId,
    after: Option<&PaymentCursor>,
    limit: i64,
) -> Result<Vec<Listed>, LegError> {
    validate_schema_name(schema)?;
    let (micros, id) = after.map_or((None, None), |c| {
        (Some(c.created_micros), Some(c.payment.as_str()))
    });
    let rows = client
        .query(
            &format!(
                "select id::text, floor(extract(epoch from created_at) * 1000000)::bigint as micros \
                 from {schema}.payment \
                 where tenant_id = $1::text \
                   and ($2::bigint is null or \
                        (floor(extract(epoch from created_at) * 1000000)::bigint, id::text collate \"C\") \
                          > ($2::bigint, $3::text collate \"C\")) \
                 order by micros, id::text collate \"C\" \
                 limit $4"
            ),
            &[&tenant.as_str(), &micros, &id, &limit],
        )
        .await
        .map_err(classify)?;
    let mut out = Vec::with_capacity(rows.len());
    for r in rows {
        let id: String = r.get(0);
        let created_micros: i64 = r.get(1);
        let pay: PaymentId = id.parse().map_err(|_| LegError::BadId(id.clone()))?;
        if let Some(payment) = get(client, schema, tenant, &pay).await? {
            out.push(Listed {
                payment,
                created_micros,
            });
        }
    }
    Ok(out)
}

/// The highest (epoch, sequence) this cell holds an entry for on the account, which says how far
/// this cell's copy has got. `None` when it holds no entry.
pub async fn position(
    client: &Client,
    schema: &str,
    tenant: &TenantId,
    account: &AccountId,
) -> Result<Option<(i64, i64)>, LegError> {
    validate_schema_name(schema)?;
    let row = client
        .query_opt(
            &format!(
                "select epoch, seq from {schema}.entry where tenant_id = $1::text and account_id = $2::text \
                 order by epoch desc, seq desc limit 1"
            ),
            &[&tenant.as_str(), &account.as_str()],
        )
        .await
        .map_err(classify)?;
    Ok(row.map(|r| (r.get(0), r.get(1))))
}
