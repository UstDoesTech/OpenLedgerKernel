//! Journals of quantities: balanced sets of postings in any unit.
//!
//! The same rule as [`crate::Journal`], for units that are not only currencies. The postings of
//! a journal net to zero in every unit, so a journal that does not balance is unrepresentable.
//! A positive posting is a debit and a negative posting is a credit.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::{AccountId, JournalId, Quantity, Unit, UnitError};

/// One leg of a journal: an account and a signed quantity.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct QuantityPosting {
    pub account: AccountId,
    pub quantity: Quantity,
}

impl QuantityPosting {
    pub fn new(account: AccountId, quantity: Quantity) -> Self {
        QuantityPosting { account, quantity }
    }
}

/// Why a journal of quantities was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum QuantityJournalError {
    #[error("a journal needs at least two postings")]
    TooFewPostings,
    #[error("a posting of zero moves nothing")]
    ZeroPosting,
    #[error("{unit} postings net to {net}, not zero")]
    Unbalanced { unit: Unit, net: i128 },
    #[error(transparent)]
    Unit(#[from] UnitError),
}

/// A set of postings that net to zero in every unit.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "RawQuantityJournal")]
pub struct QuantityJournal {
    id: JournalId,
    postings: Vec<QuantityPosting>,
}

#[derive(Deserialize)]
struct RawQuantityJournal {
    id: JournalId,
    postings: Vec<QuantityPosting>,
}

impl TryFrom<RawQuantityJournal> for QuantityJournal {
    type Error = QuantityJournalError;

    fn try_from(raw: RawQuantityJournal) -> Result<Self, Self::Error> {
        QuantityJournal::new(raw.id, raw.postings)
    }
}

impl QuantityJournal {
    /// Builds a journal, or says why the postings cannot form one.
    pub fn new(
        id: JournalId,
        postings: Vec<QuantityPosting>,
    ) -> Result<Self, QuantityJournalError> {
        if postings.len() < 2 {
            return Err(QuantityJournalError::TooFewPostings);
        }
        let mut net: BTreeMap<Unit, i128> = BTreeMap::new();
        for p in &postings {
            if p.quantity.is_zero() {
                return Err(QuantityJournalError::ZeroPosting);
            }
            let slot = net.entry(p.quantity.unit()).or_insert(0);
            *slot = slot
                .checked_add(i128::from(p.quantity.minor()))
                .ok_or(UnitError::Overflow)?;
        }
        if let Some((&unit, &net)) = net.iter().find(|(_, n)| **n != 0) {
            return Err(QuantityJournalError::Unbalanced { unit, net });
        }
        Ok(QuantityJournal { id, postings })
    }

    pub fn id(&self) -> &JournalId {
        &self.id
    }

    pub fn postings(&self) -> &[QuantityPosting] {
        &self.postings
    }

    /// The journal that undoes this one: same accounts, opposite signs. Corrections are new
    /// journals, never edits.
    pub fn reversal(&self, id: JournalId) -> Result<QuantityJournal, QuantityJournalError> {
        let postings = self
            .postings
            .iter()
            .map(|p| {
                Ok(QuantityPosting::new(
                    p.account.clone(),
                    p.quantity.checked_neg()?,
                ))
            })
            .collect::<Result<Vec<_>, UnitError>>()?;
        QuantityJournal::new(id, postings)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Asset, Currency};
    use proptest::prelude::*;

    fn acc(n: usize) -> AccountId {
        format!("acc_{n}").parse().unwrap()
    }

    fn jr(s: &str) -> JournalId {
        s.parse().unwrap()
    }

    fn p(n: usize, minor: i64, u: impl Into<Unit>) -> QuantityPosting {
        QuantityPosting::new(acc(n), Quantity::new(minor, u))
    }

    fn pts() -> Asset {
        Asset::new("PTS", 0).unwrap()
    }

    #[test]
    fn points_balance_like_money() {
        let j = QuantityJournal::new(jr("jr_1"), vec![p(1, 40, pts()), p(2, -40, pts())]).unwrap();
        assert_eq!(j.postings().len(), 2);
        let err =
            QuantityJournal::new(jr("jr_1"), vec![p(1, 40, pts()), p(2, -39, pts())]).unwrap_err();
        assert_eq!(
            err,
            QuantityJournalError::Unbalanced {
                unit: pts().into(),
                net: 1
            }
        );
    }

    #[test]
    fn each_unit_must_net_to_zero_on_its_own() {
        // Points and pounds cancel only if you wrongly add them together.
        let err = QuantityJournal::new(
            jr("jr_1"),
            vec![p(1, 100, pts()), p(2, -100, Currency::GBP)],
        )
        .unwrap_err();
        assert!(matches!(err, QuantityJournalError::Unbalanced { .. }));
        // Spending points on a reward balances in both units.
        assert!(
            QuantityJournal::new(
                jr("jr_2"),
                vec![
                    p(1, 100, pts()),
                    p(2, -100, pts()),
                    p(3, 5, Currency::GBP),
                    p(4, -5, Currency::GBP),
                ],
            )
            .is_ok()
        );
    }

    #[test]
    fn too_few_or_zero_postings_are_refused() {
        assert_eq!(
            QuantityJournal::new(jr("jr_1"), vec![]),
            Err(QuantityJournalError::TooFewPostings)
        );
        assert_eq!(
            QuantityJournal::new(jr("jr_1"), vec![p(1, 0, pts()), p(2, 0, pts())]),
            Err(QuantityJournalError::ZeroPosting)
        );
    }

    #[test]
    fn extreme_amounts_cannot_wrap_around_to_balance() {
        let err = QuantityJournal::new(
            jr("jr_1"),
            vec![p(1, i64::MAX, pts()), p(2, i64::MAX, pts()), p(3, 2, pts())],
        )
        .unwrap_err();
        assert!(matches!(err, QuantityJournalError::Unbalanced { .. }));
    }

    #[test]
    fn deserialising_checks_the_balance() {
        let bad = r#"{"id":"jr_1","postings":[
            {"account":"acc_1","quantity":{"minor":5,"unit":{"asset":{"code":"PTS","scale":0}}}},
            {"account":"acc_2","quantity":{"minor":-4,"unit":{"asset":{"code":"PTS","scale":0}}}}]}"#;
        assert!(serde_json::from_str::<QuantityJournal>(bad).is_err());
        assert!(serde_json::from_str::<QuantityJournal>(&bad.replace("-4", "-5")).is_ok());
    }

    fn unit() -> impl Strategy<Value = Unit> {
        prop_oneof![
            Just(Unit::Currency(Currency::GBP)),
            Just(Unit::Asset(pts())),
            Just(Unit::Asset(Asset::new("KWH", 3).unwrap())),
        ]
    }

    proptest! {
        /// Accepted exactly when every unit nets to zero.
        #[test]
        fn accepted_exactly_when_every_unit_nets_to_zero(
            legs in prop::collection::vec((0usize..6, -1_000_000i64..1_000_000, unit()), 0..12)
        ) {
            let postings: Vec<QuantityPosting> = legs.iter().map(|(a, m, u)| p(*a, *m, *u)).collect();
            let mut net: BTreeMap<Unit, i128> = BTreeMap::new();
            for (_, m, u) in &legs { *net.entry(*u).or_insert(0) += i128::from(*m); }
            let balanced = net.values().all(|n| *n == 0);
            let shape_ok = legs.len() >= 2 && legs.iter().all(|(_, m, _)| *m != 0);
            prop_assert_eq!(QuantityJournal::new(jr("jr_p"), postings).is_ok(), balanced && shape_ok);
        }

        /// A reversal of any valid journal is itself valid and cancels the original.
        #[test]
        fn reversals_cancel(
            legs in prop::collection::vec((0usize..6, 1i64..1_000_000, unit()), 1..8)
        ) {
            let mut postings: Vec<QuantityPosting> = legs.iter().map(|(a, m, u)| p(*a, *m, *u)).collect();
            let mut net: BTreeMap<Unit, i64> = BTreeMap::new();
            for (_, m, u) in &legs { *net.entry(*u).or_insert(0) += *m; }
            for (u, n) in net { postings.push(p(9, -n, u)); }
            let j = QuantityJournal::new(jr("jr_a"), postings).unwrap();
            let r = j.reversal(jr("jr_b")).unwrap();
            for (a, b) in j.postings().iter().zip(r.postings()) {
                prop_assert_eq!(a.quantity.checked_add(b.quantity).unwrap().minor(), 0);
            }
        }
    }
}
