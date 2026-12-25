//! Arithmetic kept to 28 significant digits, rounding halves to even after every step. Saved
//! scenarios were calculated this way and opening one repeats the calculation, so a result
//! that changed in its last digit would look like damaged evidence.

use std::{cmp::Ordering, fmt, str::FromStr};

use serde::{Deserialize, Deserializer, Serialize, Serializer, de::Error as _};

/// Significant digits of every result.
const DIGITS: u32 = 28;
const FULL: u128 = 10_u128.pow(DIGITS);
const HALF: u128 = 10_u128.pow(DIGITS / 2);
/// Digits that always fit in 128 bits, with room for one addition.
const WIDE: u32 = 38;

/// A number that is zero or more: `units` divided by ten to the `scale`. The units never end in
/// zero, so equal numbers are always written alike.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct Exact {
    units: u128,
    scale: i64,
}

fn digits(units: u128) -> u32 {
    units.checked_ilog10().map_or(0, |last| last + 1)
}

impl Exact {
    pub const ZERO: Self = Self { units: 0, scale: 0 };
    pub const ONE: Self = Self { units: 1, scale: 0 };
    pub const HUNDRED: Self = Self { units: 1, scale: -2 };

    fn new(mut units: u128, mut scale: i64) -> Self {
        if units == 0 {
            return Self::ZERO;
        }
        while units.is_multiple_of(10) {
            units /= 10;
            scale -= 1;
        }
        Self { units, scale }
    }

    /// Keeps the first 28 digits. `more` says that something smaller was already left out.
    fn rounded(units: u128, scale: i64, more: bool) -> Self {
        let extra = digits(units).saturating_sub(DIGITS);
        if extra == 0 {
            return Self::new(units, scale);
        }
        let step = 10_u128.pow(extra);
        let (kept, cut) = (units / step, units % step);
        let up = match cut.cmp(&(step / 2)) {
            Ordering::Greater => true,
            Ordering::Equal => more || kept % 2 == 1,
            Ordering::Less => false,
        };
        Self::new(kept + u128::from(up), scale - i64::from(extra))
    }

    pub fn is_zero(self) -> bool {
        self.units == 0
    }

    pub fn is_whole(self) -> bool {
        self.scale <= 0
    }

    /// Digits before and after the point.
    pub fn size(self) -> (i64, i64) {
        (i64::from(digits(self.units)) - self.scale, self.scale.max(0))
    }

    pub fn times(self, other: Self) -> Self {
        let halves = |units: u128| (units / HALF, units % HALF);
        let ((a, b), (c, d)) = (halves(self.units), halves(other.units));
        // The exact product is `high` followed by the 28 digits of `low`.
        let middle = a * d + b * c;
        let low = b * d + middle % HALF * HALF;
        let high = a * c + middle / HALF + low / FULL;
        let low = low % FULL;
        let scale = self.scale + other.scale;
        if high == 0 {
            return Self::new(low, scale);
        }
        let cut = digits(high) - 1;
        let step = 10_u128.pow(cut);
        let units = high * 10_u128.pow(DIGITS - cut) + low / step;
        Self::rounded(units, scale - i64::from(cut), !low.is_multiple_of(step))
    }

    /// `None` when dividing by zero.
    pub fn over(self, other: Self) -> Option<Self> {
        let mut units = self.units.checked_div(other.units)?;
        let mut rest = self.units % other.units;
        let mut scale = self.scale - other.scale;
        while rest != 0 && units < FULL {
            rest *= 10;
            units = units * 10 + rest / other.units;
            rest %= other.units;
            scale += 1;
        }
        Some(Self::rounded(units, scale, rest != 0))
    }

    pub fn plus(self, other: Self) -> Self {
        if self.is_zero() || other.is_zero() {
            return if self.is_zero() { other } else { self };
        }
        let (large, small, scale, more) = self.max(other).beside(self.min(other));
        Self::rounded(large + small, scale, more)
    }

    /// How far apart two numbers are, without sign.
    pub fn distance(self, other: Self) -> Self {
        let (large, small) = (self.max(other), self.min(other));
        if small.is_zero() {
            return large;
        }
        let (large, small, scale, more) = large.beside(small);
        Self::rounded(large - small - u128::from(more), scale, more)
    }

    /// Written with 38 digits.
    fn wide(self) -> (u128, i64) {
        let extra = WIDE - digits(self.units);
        (self.units * 10_u128.pow(extra), self.scale + i64::from(extra))
    }

    /// This number and a smaller one on the same scale, and whether the smaller one lost digits.
    fn beside(self, smaller: Self) -> (u128, u128, i64, bool) {
        let ((large, scale), (small, finer)) = (self.wide(), smaller.wide());
        let step = u32::try_from(finer - scale).ok().and_then(|gap| 10_u128.checked_pow(gap));
        let (small, lost) = step.map_or((0, small), |step| (small / step, small % step));
        (large, small, scale, lost != 0)
    }
}

impl Ord for Exact {
    fn cmp(&self, other: &Self) -> Ordering {
        if self.is_zero() || other.is_zero() {
            return self.units.cmp(&other.units);
        }
        let ((left, left_scale), (right, right_scale)) = (self.wide(), other.wide());
        right_scale.cmp(&left_scale).then(left.cmp(&right))
    }
}

impl PartialOrd for Exact {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

/// Plain digits with a point and no zeros left over: `1200`, `0.35`.
impl fmt::Display for Exact {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let units = self.units.to_string();
        let Some(decimals) = usize::try_from(self.scale).ok().filter(|scale| *scale > 0) else {
            f.write_str(&units)?;
            return (self.scale..0).try_for_each(|_| f.write_str("0"));
        };
        let units = format!("{units:0>width$}", width = decimals + 1);
        let (whole, rest) = units.split_at(units.len() - decimals);
        write!(f, "{whole}.{rest}")
    }
}

impl FromStr for Exact {
    type Err = &'static str;

    fn from_str(text: &str) -> Result<Self, Self::Err> {
        const INVALID: &str = "SCENARIO_DECIMAL_INVALID";
        let (whole, rest) = text.split_once('.').unwrap_or((text, ""));
        let written = format!("{whole}{rest}");
        let plain = !written.is_empty() && written.bytes().all(|byte| byte.is_ascii_digit());
        let units = written.trim_start_matches('0');
        if !plain || units.len() > WIDE as usize || rest.len() > WIDE as usize {
            return Err(INVALID);
        }
        let units = if units.is_empty() { 0 } else { units.parse().map_err(|_| INVALID)? };
        Ok(Self::new(units, rest.len() as i64))
    }
}

/// An amount a person gives: up to 16 digits and 8 decimals. It travels as text, because a
/// number in JSON would lose digits, and a blank one is an error, never a zero.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Amount(Exact);

impl Amount {
    pub fn new(text: &str) -> Result<Self, &'static str> {
        let text = text.trim();
        if text.is_empty() {
            return Err("SCENARIO_DECIMAL_STRING_REQUIRED");
        }
        let value: Exact = text.parse()?;
        let (whole, decimals) = value.size();
        if whole > 16 || decimals > 8 {
            return Err("SCENARIO_DECIMAL_TOO_LONG");
        }
        Ok(Self(value))
    }

    pub fn get(self) -> Exact {
        self.0
    }
}

impl fmt::Display for Amount {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.0.fmt(f)
    }
}

impl Serialize for Amount {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(self)
    }
}

impl<'de> Deserialize<'de> for Amount {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let Ok(text) = String::deserialize(deserializer) else {
            return Err(D::Error::custom("SCENARIO_DECIMAL_STRING_REQUIRED"));
        };
        Self::new(&text).map_err(D::Error::custom)
    }
}
