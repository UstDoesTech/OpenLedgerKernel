//! Units of account that are not currencies: points, kilowatt hours, shares.
//!
//! A [`Quantity`] is a signed integer count of the smallest part of a [`Unit`]. A unit is a
//! [`Currency`] or an [`Asset`]. An asset has a three-letter code and a declared scale, the number
//! of decimal places one whole unit is divided into (0 for points, 3 for watt hours counted in
//! kWh, 2 for shares sold in hundredths). There is no floating point anywhere: the scale says how
//! to show a count, and never takes part in arithmetic.
//!
//! [`Money`] is unchanged. It stays integer minor units plus an ISO 4217 code, and a `Money`
//! converts into a `Quantity` of its currency.

use std::fmt;
use std::str::FromStr;

use serde::{Deserialize, Serialize};

use crate::{Currency, Money};

/// The most decimal places an asset may declare. An `i64` holds up to 19 digits, so a scale of 18
/// still leaves room for a whole unit.
pub const MAX_SCALE: u8 = 18;

/// Why an asset or a quantity was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum UnitError {
    #[error("an asset code is exactly three upper-case letters, got {0:?}")]
    BadCode(String),
    #[error("{0} is an ISO 4217 currency code, so it cannot name an asset")]
    IsACurrency(String),
    #[error("a scale of {0} is more than {MAX_SCALE}")]
    ScaleTooLarge(u8),
    #[error("cannot combine {left} with {right}")]
    UnitMismatch { left: Unit, right: Unit },
    #[error("amount out of range")]
    Overflow,
}

/// A unit of account that is not an ISO 4217 currency, with a declared scale.
///
/// Two assets are the same only if both the code and the scale match, so a count in one scale is
/// never added to a count in another.
#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(try_from = "RawAsset", into = "RawAsset")]
pub struct Asset {
    code: [u8; 3],
    scale: u8,
}

#[derive(Serialize, Deserialize)]
struct RawAsset {
    code: String,
    scale: u8,
}

impl TryFrom<RawAsset> for Asset {
    type Error = UnitError;

    fn try_from(raw: RawAsset) -> Result<Self, Self::Error> {
        Asset::new(&raw.code, raw.scale)
    }
}

impl From<Asset> for RawAsset {
    fn from(a: Asset) -> Self {
        RawAsset {
            code: a.code().to_owned(),
            scale: a.scale,
        }
    }
}

impl Asset {
    /// An asset with a three-letter upper-case code that is not a currency code, and a scale.
    pub fn new(code: &str, scale: u8) -> Result<Self, UnitError> {
        let bytes = code.as_bytes();
        if bytes.len() != 3 || !bytes.iter().all(u8::is_ascii_uppercase) {
            return Err(UnitError::BadCode(code.to_owned()));
        }
        if code.parse::<Currency>().is_ok() {
            return Err(UnitError::IsACurrency(code.to_owned()));
        }
        if scale > MAX_SCALE {
            return Err(UnitError::ScaleTooLarge(scale));
        }
        Ok(Asset {
            code: [bytes[0], bytes[1], bytes[2]],
            scale,
        })
    }

    pub fn code(&self) -> &str {
        // The constructor only accepts ASCII upper-case letters.
        std::str::from_utf8(&self.code).unwrap_or("???")
    }

    /// Decimal places in one whole unit.
    pub const fn scale(&self) -> u8 {
        self.scale
    }
}

impl fmt::Display for Asset {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.code())
    }
}

impl fmt::Debug for Asset {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Asset({}, scale {})", self.code(), self.scale)
    }
}

/// What a quantity counts: a currency or an asset.
///
/// Serialises as `{"currency":"GBP"}` or `{"asset":{"code":"PTS","scale":0}}`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Unit {
    Currency(Currency),
    Asset(Asset),
}

impl Unit {
    /// The code the store keeps for the unit: `GBP`, `PTS`.
    pub fn code(&self) -> String {
        match self {
            Unit::Currency(c) => c.to_string(),
            Unit::Asset(a) => a.code().to_owned(),
        }
    }
}

impl fmt::Display for Unit {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.code())
    }
}

impl From<Currency> for Unit {
    fn from(c: Currency) -> Self {
        Unit::Currency(c)
    }
}

impl From<Asset> for Unit {
    fn from(a: Asset) -> Self {
        Unit::Asset(a)
    }
}

/// A signed count of the smallest part of one unit.
///
/// Serialises as `{"minor": 40, "unit": {"asset": {"code": "PTS", "scale": 0}}}`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct Quantity {
    minor: i64,
    unit: Unit,
}

impl Quantity {
    pub fn new(minor: i64, unit: impl Into<Unit>) -> Self {
        Quantity {
            minor,
            unit: unit.into(),
        }
    }

    pub const fn minor(&self) -> i64 {
        self.minor
    }

    pub const fn unit(&self) -> Unit {
        self.unit
    }

    pub const fn is_zero(&self) -> bool {
        self.minor == 0
    }

    fn same_unit(&self, other: &Quantity) -> Result<(), UnitError> {
        if self.unit == other.unit {
            Ok(())
        } else {
            Err(UnitError::UnitMismatch {
                left: self.unit,
                right: other.unit,
            })
        }
    }

    pub fn checked_add(self, other: Quantity) -> Result<Quantity, UnitError> {
        self.same_unit(&other)?;
        let minor = self
            .minor
            .checked_add(other.minor)
            .ok_or(UnitError::Overflow)?;
        Ok(Quantity::new(minor, self.unit))
    }

    pub fn checked_sub(self, other: Quantity) -> Result<Quantity, UnitError> {
        self.same_unit(&other)?;
        let minor = self
            .minor
            .checked_sub(other.minor)
            .ok_or(UnitError::Overflow)?;
        Ok(Quantity::new(minor, self.unit))
    }

    /// The same count with the opposite sign. `i64::MIN` has no opposite, so it errors.
    pub fn checked_neg(self) -> Result<Quantity, UnitError> {
        let minor = self.minor.checked_neg().ok_or(UnitError::Overflow)?;
        Ok(Quantity::new(minor, self.unit))
    }

    /// The count shown in whole units and parts, with no floating point: `Asset("KWH", 3)` and
    /// 1_250 give `1.250`. A currency is shown with its own minor units, or as a bare count if it
    /// has none.
    pub fn display_whole(&self, currency_scale: impl Fn(Currency) -> Option<u8>) -> String {
        let scale = match self.unit {
            Unit::Asset(a) => Some(a.scale()),
            Unit::Currency(c) => currency_scale(c),
        };
        let Some(scale) = scale.filter(|s| *s > 0) else {
            return self.minor.to_string();
        };
        let sign = if self.minor < 0 { "-" } else { "" };
        let digits = self.minor.unsigned_abs().to_string();
        let scale = usize::from(scale);
        let padded = format!("{digits:0>width$}", width = scale + 1);
        let (whole, part) = padded.split_at(padded.len() - scale);
        format!("{sign}{whole}.{part}")
    }
}

impl From<Money> for Quantity {
    fn from(m: Money) -> Self {
        Quantity::new(m.minor(), m.currency())
    }
}

impl FromStr for Unit {
    type Err = UnitError;

    /// A currency code on the list, or a three-letter asset code taken at scale 0. Use
    /// [`Asset::new`] for any other scale.
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        match s.parse::<Currency>() {
            Ok(c) => Ok(Unit::Currency(c)),
            Err(_) => Ok(Unit::Asset(Asset::new(s, 0)?)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;

    fn pts() -> Asset {
        Asset::new("PTS", 0).unwrap()
    }

    fn kwh() -> Asset {
        Asset::new("KWH", 3).unwrap()
    }

    #[test]
    fn an_asset_needs_a_plain_code_that_is_not_a_currency() {
        for bad in ["", "PT", "PTSS", "pts", "P1S", "PT "] {
            assert!(
                matches!(Asset::new(bad, 0), Err(UnitError::BadCode(_))),
                "{bad:?}"
            );
        }
        assert_eq!(
            Asset::new("GBP", 2),
            Err(UnitError::IsACurrency("GBP".to_owned()))
        );
        assert_eq!(Asset::new("PTS", 19), Err(UnitError::ScaleTooLarge(19)));
        assert!(Asset::new("PTS", MAX_SCALE).is_ok());
    }

    #[test]
    fn the_same_code_at_another_scale_is_another_asset() {
        let a = Quantity::new(5, Asset::new("SHR", 0).unwrap());
        let b = Quantity::new(5, Asset::new("SHR", 2).unwrap());
        assert!(matches!(
            a.checked_add(b),
            Err(UnitError::UnitMismatch { .. })
        ));
    }

    #[test]
    fn a_currency_and_an_asset_never_mix() {
        let a = Quantity::new(5, Currency::GBP);
        let b = Quantity::new(5, pts());
        assert!(a.checked_add(b).is_err());
        assert!(b.checked_sub(a).is_err());
    }

    #[test]
    fn money_converts_without_change() {
        let m = Money::new(6150, Currency::GBP);
        let q = Quantity::from(m);
        assert_eq!((q.minor(), q.unit()), (6150, Unit::Currency(Currency::GBP)));
    }

    #[test]
    fn overflow_is_an_error_not_a_wrap() {
        let max = Quantity::new(i64::MAX, pts());
        assert_eq!(
            max.checked_add(Quantity::new(1, pts())),
            Err(UnitError::Overflow)
        );
        assert_eq!(
            Quantity::new(i64::MIN, pts()).checked_neg(),
            Err(UnitError::Overflow)
        );
    }

    #[test]
    fn json_shape_is_stable_and_checked() {
        let q = Quantity::new(40, pts());
        let text = serde_json::to_string(&q).unwrap();
        assert_eq!(
            text,
            r#"{"minor":40,"unit":{"asset":{"code":"PTS","scale":0}}}"#
        );
        assert_eq!(serde_json::from_str::<Quantity>(&text).unwrap(), q);
        let gbp = serde_json::to_string(&Quantity::new(1, Currency::GBP)).unwrap();
        assert_eq!(gbp, r#"{"minor":1,"unit":{"currency":"GBP"}}"#);
        for bad in [
            r#"{"minor":1.5,"unit":{"asset":{"code":"PTS","scale":0}}}"#,
            r#"{"minor":1,"unit":{"asset":{"code":"GBP","scale":2}}}"#,
            r#"{"minor":1,"unit":{"asset":{"code":"PTS","scale":40}}}"#,
            r#"{"minor":1,"unit":{"asset":{"code":"pts","scale":0}}}"#,
        ] {
            assert!(serde_json::from_str::<Quantity>(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn counts_show_in_whole_units_without_floating_point() {
        let none = |_: Currency| None;
        assert_eq!(Quantity::new(1250, kwh()).display_whole(none), "1.250");
        assert_eq!(Quantity::new(5, kwh()).display_whole(none), "0.005");
        assert_eq!(Quantity::new(-5, kwh()).display_whole(none), "-0.005");
        assert_eq!(Quantity::new(40, pts()).display_whole(none), "40");
        assert_eq!(
            Quantity::new(i64::MIN, kwh()).display_whole(none),
            "-9223372036854775.808"
        );
        let two = |_: Currency| Some(2);
        assert_eq!(
            Quantity::new(6150, Currency::GBP).display_whole(two),
            "61.50"
        );
    }

    #[test]
    fn a_unit_reads_from_its_code() {
        assert_eq!(
            "GBP".parse::<Unit>().unwrap(),
            Unit::Currency(Currency::GBP)
        );
        assert_eq!("PTS".parse::<Unit>().unwrap(), Unit::Asset(pts()));
        assert!("pts".parse::<Unit>().is_err());
    }

    proptest! {
        #[test]
        fn add_then_subtract_returns_the_start(a in -1_000_000_000_000i64..1_000_000_000_000, b in -1_000_000_000_000i64..1_000_000_000_000) {
            let (a, b) = (Quantity::new(a, kwh()), Quantity::new(b, kwh()));
            prop_assert_eq!(a.checked_add(b).unwrap().checked_sub(b).unwrap(), a);
        }

        #[test]
        fn whole_units_read_back_to_the_same_count(minor in any::<i64>(), scale in 0u8..=MAX_SCALE) {
            let q = Quantity::new(minor, Asset::new("XYZ", scale).unwrap());
            let shown = q.display_whole(|_| None);
            let digits: String = shown.chars().filter(|c| c.is_ascii_digit()).collect();
            let back: i128 = digits.parse().unwrap();
            let back = if shown.starts_with('-') { -back } else { back };
            prop_assert_eq!(back, i128::from(minor));
        }
    }
}
