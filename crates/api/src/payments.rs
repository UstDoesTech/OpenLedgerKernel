//! `POST /v1/payments` (K-30, D-33): pays a person at another bank.
//!
//! The payer's money moves to this cell's settlement account in one journal, and a payment record
//! says where it is. Then the rail is asked to send it. The payee's sort code and account number
//! are held in memory for that one send. They are not stored, not logged and not in any error:
//! the request is never printed, and a body that does not parse is refused with a fixed message
//! rather than the parser's, which would repeat what it was given.
//!
//! A payment is never forwarded to another cell. A payer homed elsewhere gets a `421` naming the
//! home, so the details are only ever sent to the one cell that sends the payment.

use axum::Json;
use axum::body::Bytes;
use axum::extract::{Path, RawQuery, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use control_plane::ControlPlane;
use ledger_core::{AccountId, JournalId, Money, PaymentId, TenantId};
use ledger_store::accounts;
use ledger_store::payments::{self, NewPayment, Return, State as PayState};
use ledger_store::requests::{self, Claim, Kind, Request};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::app::{
    AppState, Caller, DEFAULT_PAGE, MAX_PAGE, as_of_now, derived_id, hex, idempotency_key,
    parse_list_query, payer_elsewhere, replayed, unhex,
};
use crate::auth::Principal;
use crate::error::ApiError;
use crate::rail::{BankDetails, RailError, RailPayment, RailState};

/// The payee, as the caller writes them. No `Debug`, so it cannot be printed by mistake.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Payee {
    sort_code: String,
    account_number: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewPaymentBody {
    payer_account_id: String,
    amount: Money,
    payee: Payee,
}

#[derive(Serialize)]
struct PaymentView {
    payment_id: String,
    state: &'static str,
    payer_account_id: String,
    amount: Money,
    journal_id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    return_journal_id: Option<String>,
    watermark: i64,
    replayed: bool,
}

fn state_name(s: PayState) -> &'static str {
    s.as_str()
}

fn bad_body() -> ApiError {
    // Fixed words. The parser's own message would repeat part of what it was given.
    ApiError::invalid(
        "the body must hold payer_account_id, amount and payee (sort_code and account_number), and nothing else",
    )
}

/// This cell's settlement account for a tenant and currency. The id depends only on those, so a
/// restart or a second service finds the same one.
fn settlement_account(
    tenant: &TenantId,
    cell: &str,
    currency: &str,
) -> Result<AccountId, ApiError> {
    derived_id("acc_", &["settlement", tenant.as_str(), cell, currency])
        .parse()
        .map_err(|_| ApiError::internal())
}

pub(crate) async fn post_payment<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    headers: HeaderMap,
    body: Bytes,
) -> Result<Response, ApiError> {
    let key = idempotency_key(&headers)?;
    let request: NewPaymentBody = serde_json::from_slice(&body).map_err(|_| bad_body())?;
    let payer: AccountId = request
        .payer_account_id
        .parse()
        .map_err(|_| ApiError::not_found())?;
    if request.amount.minor() <= 0 {
        return Err(ApiError::invalid("the amount must be positive"));
    }
    let details = BankDetails::new(&request.payee.sort_code, &request.payee.account_number)
        .map_err(|e| ApiError::invalid(e.to_string()))?;
    let _ticket = s
        .inner
        .admission
        .enter()
        .map_err(|_| ApiError::home_unavailable("this cell is draining"))?;

    let i = &s.inner;
    let payment_id = derived_id(
        "pay_",
        &["payment", caller.tenant.as_str(), &caller.name, &key],
    );
    let payment: PaymentId = payment_id.parse().map_err(|_| ApiError::internal())?;
    let journal: JournalId = derived_id("jr_", &["payment", &payment_id])
        .parse()
        .map_err(|_| ApiError::internal())?;
    // The hash leaves the payee out: it is kept in a table, and a hash of a sort code and account
    // number can be guessed back. The rail refuses the same reference with other details, which
    // is how a key reused for another payee is caught.
    let hash = hex(&Sha256::digest(
        format!(
            "payment|{payer}|{}|{}",
            request.amount.minor(),
            request.amount.currency()
        )
        .as_bytes(),
    ));
    let claim_request = Request {
        tenant: &caller.tenant,
        principal: &caller.name,
        key: &key,
        kind: Kind::SendPayment,
        hash: &hash,
        resource: &payment_id,
    };
    let claim = requests::claim(&i.db.get(), &i.schema, &claim_request).await?;
    if claim == Claim::Conflict {
        return Err(ApiError::idempotency_conflict());
    }

    let posted = match post_held(&s, &caller, &payment, &journal, &payer, request.amount).await {
        Ok(p) => p,
        Err(e) => {
            // Posting is one call that writes everything or nothing, so a failure gives the key back.
            let _ = requests::release(&i.db.get(), &i.schema, &claim_request).await;
            return Err(e);
        }
    };

    let record = payments::get(&i.db.get(), &i.schema, &caller.tenant, &payment)
        .await?
        .ok_or_else(ApiError::internal)?;
    // Held and sent payments go to the rail. A repeat is a no-op there, and other details under the
    // same reference are a conflict. A payment that has settled or come back is not sent again.
    if matches!(record.state, PayState::Held | PayState::Sent) {
        let to_send = RailPayment {
            reference: payment.clone(),
            amount: request.amount,
            payee: details,
        };
        match i.rail.send(&to_send).await {
            Ok(()) => {
                payments::advance(
                    &i.db.get(),
                    &i.schema,
                    &caller.tenant,
                    &payment,
                    PayState::Sent,
                )
                .await?;
            }
            Err(RailError::Conflict) => return Err(ApiError::idempotency_conflict()),
            Err(RailError::Rejected) => {
                // Nothing was sent, so the value goes back by a second journal.
                give_back(&s, &caller.tenant, &caller.name, &record).await?;
            }
            Err(RailError::Unavailable | RailError::Unknown) => {
                return Err(ApiError::home_unavailable(
                    "the payment network did not answer; try again with the same key",
                ));
            }
        }
    }
    let record = payments::get(&i.db.get(), &i.schema, &caller.tenant, &payment)
        .await?
        .ok_or_else(ApiError::internal)?;
    let repeat = matches!(claim, Claim::Repeat { .. }) || posted.replayed;
    let view = PaymentView {
        payment_id,
        state: state_name(record.state),
        payer_account_id: payer.to_string(),
        amount: request.amount,
        journal_id: journal.to_string(),
        return_journal_id: record.return_journal.map(|j| j.to_string()),
        watermark: posted.watermark,
        replayed: repeat,
    };
    Ok(replayed(
        (StatusCode::CREATED, Json(view)).into_response(),
        repeat,
    ))
}

/// Gives a payment's value back to the payer with a reversing journal. The journal's id depends
/// only on the payment, so a repeat finds the same one.
async fn give_back<C: ControlPlane + 'static>(
    s: &AppState<C>,
    tenant: &TenantId,
    actor: &str,
    record: &payments::Payment,
) -> Result<(), ApiError> {
    let i = &s.inner;
    let journal: JournalId = derived_id("jr_", &["payment-return", record.id.as_str()])
        .parse()
        .map_err(|_| ApiError::internal())?;
    let payer_epoch = i.guard.check(&*i.cp, &record.payer).await?;
    payments::return_payment(
        &i.db.get(),
        &i.schema,
        &Return {
            tenant: tenant.clone(),
            payment: record.id.clone(),
            journal,
            actor: actor.to_owned(),
            cell: i.node.to_string(),
            payer_epoch: payer_epoch.0 as i64,
            settlement_epoch: 1,
        },
    )
    .await?;
    Ok(())
}

async fn post_held<C: ControlPlane + 'static>(
    s: &AppState<C>,
    caller: &Principal,
    payment: &PaymentId,
    journal: &JournalId,
    payer: &AccountId,
    amount: Money,
) -> Result<payments::Posted, ApiError> {
    let i = &s.inner;
    let currency = amount.currency().to_string();
    let Some(payer_record) = accounts::get(&i.db.get(), &i.schema, &caller.tenant, payer).await?
    else {
        return Err(payer_elsewhere(s, &caller.tenant, payer).await);
    };
    if payer_record.currency != currency {
        return Err(ApiError::invalid(
            "the amount is not in the payer's currency",
        ));
    }
    let payer_epoch = i.guard.check(&*i.cp, payer).await?;
    let settlement = settlement_account(&caller.tenant, i.node.as_str(), &currency)?;
    Ok(payments::post(
        &i.db.get(),
        &i.schema,
        &NewPayment {
            tenant: caller.tenant.clone(),
            payment: payment.clone(),
            journal: journal.clone(),
            actor: caller.name.clone(),
            payer: payer.clone(),
            settlement,
            amount,
            cell: i.node.to_string(),
            payer_epoch: payer_epoch.0 as i64,
            settlement_epoch: 1,
        },
    )
    .await?)
}

/// Brings a payment up to date with the rail. Settled on the rail means settled here. Returned on
/// the rail means the value goes back to the payer with a new journal.
/// Safe to call again. Returns the state the payment is in afterwards.
pub async fn sync_payment<C: ControlPlane + 'static>(
    s: &AppState<C>,
    tenant: &TenantId,
    actor: &str,
    payment: &PaymentId,
) -> Result<&'static str, ApiError> {
    let i = &s.inner;
    let record = payments::get(&i.db.get(), &i.schema, tenant, payment)
        .await?
        .ok_or_else(|| ApiError::not_found_of("payment"))?;
    let wanted = match i.rail.state(payment).await {
        Ok(RailState::Settled) => PayState::Settled,
        Ok(RailState::Returned) => PayState::Returned,
        Ok(RailState::Sent) => PayState::Sent,
        // The rail has no record of it. The request that made it may still be about to send it, so
        // it stays as it is: only the request itself returns a payment the rail refused.
        Err(RailError::Unknown) => record.state,
        Err(_) => {
            return Err(ApiError::home_unavailable(
                "the payment network did not answer; try again",
            ));
        }
    };
    match (record.state, wanted) {
        (PayState::Returned, _) | (PayState::Settled, _) => {}
        (PayState::Held, PayState::Sent) | (PayState::Sent, PayState::Sent) => {
            payments::advance(&i.db.get(), &i.schema, tenant, payment, PayState::Sent).await?;
        }
        (_, PayState::Settled) => {
            payments::advance(&i.db.get(), &i.schema, tenant, payment, PayState::Sent).await?;
            payments::advance(&i.db.get(), &i.schema, tenant, payment, PayState::Settled).await?;
        }
        (_, PayState::Returned) => give_back(s, tenant, actor, &record).await?,
        (PayState::Held, PayState::Held) | (PayState::Sent, PayState::Held) => {}
    }
    let after = payments::get(&i.db.get(), &i.schema, tenant, payment)
        .await?
        .ok_or_else(ApiError::internal)?;
    Ok(state_name(after.state))
}

/// A payment as a read shows it. It has the reference, the amount, the state and the journals, and
/// never the payee's details, which the cell does not hold.
#[derive(Serialize)]
struct PaymentRecordView {
    payment_id: String,
    state: &'static str,
    payer_account_id: String,
    amount: Money,
    journal_id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    return_journal_id: Option<String>,
}

fn record_view(p: &payments::Payment) -> PaymentRecordView {
    PaymentRecordView {
        payment_id: p.id.to_string(),
        state: state_name(p.state),
        payer_account_id: p.payer.to_string(),
        amount: p.amount,
        journal_id: p.journal.to_string(),
        return_journal_id: p.return_journal.as_ref().map(ToString::to_string),
    }
}

fn freshness(response: &mut Response, watermark: Option<String>) {
    let h = response.headers_mut();
    if let Some(w) = watermark
        && let Ok(v) = axum::http::HeaderValue::from_str(&w)
    {
        h.insert("ledger-watermark", v);
    }
    if let Ok(v) = axum::http::HeaderValue::from_str(&as_of_now()) {
        h.insert("ledger-as-of", v);
    }
}

/// `GET /v1/payments/{paymentId}`: one payment, as this cell holds it now. The watermark says how
/// far this cell's copy of the payer's account has got.
pub(crate) async fn get_payment<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    Path(raw): Path<String>,
) -> Result<Response, ApiError> {
    let id: PaymentId = raw.parse().map_err(|_| ApiError::not_found_of("payment"))?;
    let i = &s.inner;
    let record = payments::get(&i.db.get(), &i.schema, &caller.tenant, &id)
        .await?
        .ok_or_else(|| ApiError::not_found_of("payment"))?;
    let position =
        payments::position(&i.db.get(), &i.schema, &caller.tenant, &record.payer).await?;
    let mut response = Json(record_view(&record)).into_response();
    let (epoch, seq) = position.unwrap_or((1, 0));
    freshness(&mut response, Some(format!("{};{epoch};{seq}", i.node)));
    Ok(response)
}

#[derive(Serialize)]
struct PaymentList {
    payments: Vec<PaymentRecordView>,
    #[serde(skip_serializing_if = "Option::is_none")]
    next_cursor: Option<String>,
}

fn encode_cursor(c: &payments::PaymentCursor) -> String {
    hex(format!("{}:{}", c.created_micros, c.payment).as_bytes())
}

fn decode_cursor(text: &str) -> Option<payments::PaymentCursor> {
    let decoded = unhex(text)?;
    let (micros, payment) = decoded.split_once(':')?;
    let payment: PaymentId = payment.parse().ok()?;
    Some(payments::PaymentCursor {
        created_micros: micros.parse().ok()?,
        payment: payment.to_string(),
    })
}

/// `GET /v1/payments`: the caller's payments held at this cell, oldest first, in pages.
pub(crate) async fn list_payments<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    RawQuery(raw): RawQuery,
) -> Result<Response, ApiError> {
    let query = parse_list_query(raw.as_deref())?;
    let limit = match query.limit {
        None => DEFAULT_PAGE,
        Some(n) if (1..=MAX_PAGE).contains(&n) => n,
        Some(_) => {
            return Err(ApiError::invalid(format!(
                "limit must be from 1 to {MAX_PAGE}"
            )));
        }
    };
    let after = match query.cursor.as_deref() {
        None => None,
        Some(text) => {
            Some(decode_cursor(text).ok_or_else(|| ApiError::invalid("the cursor is not valid"))?)
        }
    };
    let i = &s.inner;
    let mut rows = payments::list(
        &i.db.get(),
        &i.schema,
        &caller.tenant,
        after.as_ref(),
        limit + 1,
    )
    .await?;
    let more = rows.len() as i64 > limit;
    rows.truncate(limit as usize);
    let next_cursor = if more {
        rows.last().map(|r| {
            encode_cursor(&payments::PaymentCursor {
                created_micros: r.created_micros,
                payment: r.payment.id.to_string(),
            })
        })
    } else {
        None
    };
    let mut response = Json(PaymentList {
        payments: rows.iter().map(|r| record_view(&r.payment)).collect(),
        next_cursor,
    })
    .into_response();
    freshness(&mut response, None);
    Ok(response)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Simulate {
    outcome: String,
}

/// `POST /v1/payments/{paymentId}/simulate`: in simulator mode, says the payment settled or came
/// back (`{"outcome": "settle"}` or `{"outcome": "return"}`), then brings the payment up to date.
/// A cell not in simulator mode refuses. A settled payment cannot return, and a returned one
/// cannot settle.
pub(crate) async fn simulate_payment<C: ControlPlane + 'static>(
    State(s): State<AppState<C>>,
    Caller(caller): Caller,
    Path(raw): Path<String>,
    headers: HeaderMap,
    body: Bytes,
) -> Result<Response, ApiError> {
    let Some(simulator) = s.inner.simulator.clone() else {
        return Err(ApiError::simulator_off());
    };
    // Like every write it carries a key. It is checked and not stored: settling a payment that has
    // settled changes nothing, so a repeat needs no record.
    idempotency_key(&headers)?;
    let request: Simulate = serde_json::from_slice(&body).map_err(|_| {
        ApiError::invalid("the body must be {\"outcome\": \"settle\"} or {\"outcome\": \"return\"}")
    })?;
    let id: PaymentId = raw.parse().map_err(|_| ApiError::not_found_of("payment"))?;
    let i = &s.inner;
    payments::get(&i.db.get(), &i.schema, &caller.tenant, &id)
        .await?
        .ok_or_else(|| ApiError::not_found_of("payment"))?;
    let moved = match request.outcome.as_str() {
        "settle" => simulator.settle(&id),
        "return" => simulator.return_payment(&id),
        _ => {
            return Err(ApiError::invalid("the outcome is settle or return"));
        }
    };
    match moved {
        Ok(()) => {}
        Err(RailError::Unknown) => {
            return Err(ApiError::payment_state(
                "the payment has not been sent, so it cannot settle or come back yet",
            ));
        }
        Err(_) => {
            return Err(ApiError::payment_state(
                "the payment has already settled or come back, and cannot move again",
            ));
        }
    }
    sync_payment(&s, &caller.tenant, &caller.name, &id).await?;
    let record = payments::get(&i.db.get(), &i.schema, &caller.tenant, &id)
        .await?
        .ok_or_else(ApiError::internal)?;
    let mut response = Json(record_view(&record)).into_response();
    freshness(&mut response, None);
    Ok(response)
}
