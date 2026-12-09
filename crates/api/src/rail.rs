//! Paying another bank (K-30, D-33): the rail the kernel sends a payment through, and the
//! simulator of it that the kernel ships.
//!
//! The kernel moves the value to a settlement account and keeps a payment record. It never holds
//! the payee's bank details. They go to the rail for that one payment and nowhere else: not the
//! ledger, not the payment record, not a log, not an error. [`BankDetails`] and [`RailPayment`]
//! therefore print as `<redacted>` in `Debug` and are not `Display`.
//!
//! A real rail (a scheme, a bank's API) belongs to the private add-on and implements
//! [`PaymentRail`]. This crate has only [`Simulator`], which keeps everything in memory.

use std::collections::HashMap;
use std::fmt;
use std::future::Future;
use std::pin::Pin;
use std::sync::Mutex;

use ledger_core::{Money, PaymentId};

/// The future a rail call returns. Boxed so a rail can sit behind `Arc<dyn PaymentRail>`.
pub type RailFuture<'a, T> = Pin<Box<dyn Future<Output = Result<T, RailError>> + Send + 'a>>;

/// Why a bank detail was refused. The message never repeats what was given.
#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
pub enum BankDetailsError {
    #[error("a sort code is six digits, with or without dashes")]
    SortCode,
    #[error("an account number is eight digits")]
    AccountNumber,
}

/// A UK payee's sort code and account number. Held in memory for as long as one send takes.
#[derive(Clone, PartialEq, Eq)]
pub struct BankDetails {
    sort_code: String,
    account_number: String,
}

impl BankDetails {
    /// Checks and keeps the details. A sort code may be written `12-34-56` or `123456`.
    pub fn new(sort_code: &str, account_number: &str) -> Result<Self, BankDetailsError> {
        let code: String = sort_code.chars().filter(|c| *c != '-').collect();
        let dashes_ok = sort_code.chars().filter(|c| *c == '-').count() == 0
            || (sort_code.len() == 8
                && sort_code.as_bytes()[2] == b'-'
                && sort_code.as_bytes()[5] == b'-');
        if code.len() != 6 || !code.bytes().all(|b| b.is_ascii_digit()) || !dashes_ok {
            return Err(BankDetailsError::SortCode);
        }
        if account_number.len() != 8 || !account_number.bytes().all(|b| b.is_ascii_digit()) {
            return Err(BankDetailsError::AccountNumber);
        }
        Ok(BankDetails {
            sort_code: code,
            account_number: account_number.to_owned(),
        })
    }

    /// Six digits, no dashes. For the rail only.
    pub fn sort_code(&self) -> &str {
        &self.sort_code
    }

    /// Eight digits. For the rail only.
    pub fn account_number(&self) -> &str {
        &self.account_number
    }
}

impl fmt::Debug for BankDetails {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("BankDetails(<redacted>)")
    }
}

/// What the rail is asked to send: the payment's reference, the amount and where it goes.
#[derive(Clone, PartialEq, Eq)]
pub struct RailPayment {
    pub reference: PaymentId,
    pub amount: Money,
    pub payee: BankDetails,
}

impl fmt::Debug for RailPayment {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("RailPayment")
            .field("reference", &self.reference)
            .field("amount", &self.amount)
            .field("payee", &"<redacted>")
            .finish()
    }
}

/// Where the rail says a payment is.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RailState {
    /// Accepted by the rail and on its way.
    Sent,
    /// The payee's bank has the money.
    Settled,
    /// The money came back.
    Returned,
}

/// Why the rail could not do what was asked. No message holds a bank detail.
#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
pub enum RailError {
    /// The rail refused the payment. Nothing was sent.
    #[error("the rail refused the payment")]
    Rejected,
    /// This reference was sent before with different details or another amount.
    #[error("the rail already has a different payment with that reference")]
    Conflict,
    /// The rail did not answer. The payment may or may not have been sent.
    #[error("the rail did not answer")]
    Unavailable,
    /// The rail has no payment with that reference.
    #[error("the rail has no such payment")]
    Unknown,
}

/// A way to send a payment to another bank. A send is idempotent by reference: sending the same
/// reference with the same details again changes nothing, and with different details is
/// [`RailError::Conflict`].
pub trait PaymentRail: Send + Sync {
    /// Sends the payment, or finds it already sent.
    fn send<'a>(&'a self, payment: &'a RailPayment) -> RailFuture<'a, ()>;

    /// Where the rail says a payment is.
    fn state<'a>(&'a self, reference: &'a PaymentId) -> RailFuture<'a, RailState>;
}

struct Sent {
    payment: RailPayment,
    state: RailState,
}

/// A rail that keeps everything in memory, and settles or returns a payment when asked. It is
/// the only rail this repository ships.
#[derive(Default)]
pub struct Simulator {
    sent: Mutex<HashMap<String, Sent>>,
    refuse: Mutex<bool>,
}

impl Simulator {
    pub fn new() -> Self {
        Self::default()
    }

    /// Makes every later send be refused, or accepted again.
    pub fn refuse_sends(&self, refuse: bool) {
        *self.refuse.lock().unwrap() = refuse;
    }

    /// Says the payee's bank has the money. Only a sent payment can settle.
    pub fn settle(&self, reference: &PaymentId) -> Result<(), RailError> {
        self.move_to(reference, RailState::Settled)
    }

    /// Says the money came back. A payment that settled cannot return.
    pub fn return_payment(&self, reference: &PaymentId) -> Result<(), RailError> {
        self.move_to(reference, RailState::Returned)
    }

    fn move_to(&self, reference: &PaymentId, to: RailState) -> Result<(), RailError> {
        let mut sent = self.sent.lock().unwrap();
        let entry = sent.get_mut(reference.as_str()).ok_or(RailError::Unknown)?;
        match (entry.state, to) {
            (RailState::Sent, _) => {
                entry.state = to;
                Ok(())
            }
            (now, wanted) if now == wanted => Ok(()),
            _ => Err(RailError::Conflict),
        }
    }

    /// What this rail was sent, so a test can see that the details arrived.
    pub fn received(&self, reference: &PaymentId) -> Option<RailPayment> {
        self.sent
            .lock()
            .unwrap()
            .get(reference.as_str())
            .map(|s| s.payment.clone())
    }
}

impl PaymentRail for Simulator {
    fn send<'a>(&'a self, payment: &'a RailPayment) -> RailFuture<'a, ()> {
        Box::pin(async move {
            if *self.refuse.lock().unwrap() {
                return Err(RailError::Rejected);
            }
            let mut sent = self.sent.lock().unwrap();
            match sent.get(payment.reference.as_str()) {
                Some(found) if found.payment == *payment => Ok(()),
                Some(_) => Err(RailError::Conflict),
                None => {
                    sent.insert(
                        payment.reference.as_str().to_owned(),
                        Sent {
                            payment: payment.clone(),
                            state: RailState::Sent,
                        },
                    );
                    Ok(())
                }
            }
        })
    }

    fn state<'a>(&'a self, reference: &'a PaymentId) -> RailFuture<'a, RailState> {
        Box::pin(async move {
            self.sent
                .lock()
                .unwrap()
                .get(reference.as_str())
                .map(|s| s.state)
                .ok_or(RailError::Unknown)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::task::{Context, Poll, Waker};

    // The simulator never waits, so one poll finishes it. This keeps the crate free of a runtime.
    fn run<T>(f: RailFuture<'_, T>) -> Result<T, RailError> {
        let mut f = f;
        match f.as_mut().poll(&mut Context::from_waker(Waker::noop())) {
            Poll::Ready(r) => r,
            Poll::Pending => panic!("the simulator waited"),
        }
    }

    fn payment(reference: &str, minor: i64, account: &str) -> RailPayment {
        RailPayment {
            reference: reference.parse().unwrap(),
            amount: Money::new(minor, "GBP".parse().unwrap()),
            payee: BankDetails::new("12-34-56", account).unwrap(),
        }
    }

    #[test]
    fn bank_details_are_checked_and_the_message_repeats_nothing() {
        let d = BankDetails::new("12-34-56", "87654321").unwrap();
        assert_eq!(d.sort_code(), "123456");
        assert_eq!(d.account_number(), "87654321");
        assert!(BankDetails::new("123456", "87654321").is_ok());
        for bad in [
            "", "12345", "1234567", "12-3456", "1-23-456", "ab-cd-ef", "12 34 56",
        ] {
            let err = BankDetails::new(bad, "87654321").unwrap_err();
            assert_eq!(err, BankDetailsError::SortCode, "{bad}");
            assert!(!err.to_string().contains(bad) || bad.is_empty());
        }
        for bad in ["", "1234567", "123456789", "1234567a", "-1234567"] {
            assert_eq!(
                BankDetails::new("123456", bad).unwrap_err(),
                BankDetailsError::AccountNumber,
                "{bad}"
            );
        }
    }

    #[test]
    fn nothing_prints_a_bank_detail() {
        let p = payment("pay_abc1", 2500, "87654321");
        for text in [
            format!("{p:?}"),
            format!("{:?}", p.payee),
            format!("{p:#?}"),
        ] {
            assert!(!text.contains("87654321"), "{text}");
            assert!(!text.contains("123456"), "{text}");
            assert!(!text.contains("12-34-56"), "{text}");
        }
        for e in [
            RailError::Rejected,
            RailError::Conflict,
            RailError::Unavailable,
            RailError::Unknown,
        ] {
            assert!(!e.to_string().chars().any(|c| c.is_ascii_digit()));
        }
    }

    #[test]
    fn a_send_is_idempotent_by_reference_and_a_different_one_is_a_conflict() {
        let rail = Simulator::new();
        let p = payment("pay_abc1", 2500, "87654321");
        assert_eq!(run(rail.send(&p)), Ok(()));
        assert_eq!(run(rail.send(&p)), Ok(()));
        assert_eq!(rail.received(&p.reference), Some(p.clone()));
        let other_account = payment("pay_abc1", 2500, "11112222");
        assert_eq!(run(rail.send(&other_account)), Err(RailError::Conflict));
        let other_amount = payment("pay_abc1", 2600, "87654321");
        assert_eq!(run(rail.send(&other_amount)), Err(RailError::Conflict));
    }

    #[test]
    fn a_payment_settles_or_returns_on_request_and_not_both() {
        let rail = Simulator::new();
        let a = payment("pay_aaa1", 100, "87654321");
        let b = payment("pay_bbb1", 100, "87654321");
        run(rail.send(&a)).unwrap();
        run(rail.send(&b)).unwrap();
        assert_eq!(run(rail.state(&a.reference)), Ok(RailState::Sent));
        rail.settle(&a.reference).unwrap();
        assert_eq!(run(rail.state(&a.reference)), Ok(RailState::Settled));
        assert_eq!(rail.return_payment(&a.reference), Err(RailError::Conflict));
        rail.return_payment(&b.reference).unwrap();
        assert_eq!(run(rail.state(&b.reference)), Ok(RailState::Returned));
        assert_eq!(rail.settle(&b.reference), Err(RailError::Conflict));
        // Asking again for where it already is changes nothing.
        assert_eq!(rail.settle(&a.reference), Ok(()));
        let unknown: PaymentId = "pay_nope1".parse().unwrap();
        assert_eq!(rail.settle(&unknown), Err(RailError::Unknown));
        assert_eq!(run(rail.state(&unknown)), Err(RailError::Unknown));
    }

    #[test]
    fn the_simulator_can_be_told_to_refuse() {
        let rail = Simulator::new();
        let p = payment("pay_abc1", 100, "87654321");
        rail.refuse_sends(true);
        assert_eq!(run(rail.send(&p)), Err(RailError::Rejected));
        assert_eq!(rail.received(&p.reference), None);
        rail.refuse_sends(false);
        assert_eq!(run(rail.send(&p)), Ok(()));
    }
}
