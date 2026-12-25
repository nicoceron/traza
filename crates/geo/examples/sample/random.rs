//! Numbers that look random and are the same on every run.

pub struct Random(pub u64);

impl Random {
    /// From 0 up to 1.
    pub fn part(&mut self) -> f64 {
        self.0 = self.0.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let mut mixed = self.0;
        mixed = (mixed ^ (mixed >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        mixed = (mixed ^ (mixed >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        ((mixed ^ (mixed >> 31)) >> 11) as f64 / (1_u64 << 53) as f64
    }

    pub fn between(&mut self, low: f64, high: f64) -> f64 {
        low + (high - low) * self.part()
    }

    /// A whole number, both ends included.
    pub fn whole(&mut self, low: i64, high: i64) -> i64 {
        low + (self.part() * (high - low + 1) as f64) as i64
    }

    pub fn chance(&mut self, part: f64) -> bool {
        self.part() < part
    }

    /// One of several options, each as likely as its weight.
    pub fn pick<T: Copy>(&mut self, options: &[(T, f64)]) -> T {
        let mut left = self.part() * options.iter().map(|(_, weight)| weight).sum::<f64>();
        for (option, weight) in options {
            left -= weight;
            if left < 0.0 {
                return *option;
            }
        }
        options[options.len() - 1].0
    }

    /// Whole parts that add up to the total, near the given weights.
    pub fn split(&mut self, total: i64, weights: &[f64]) -> Vec<i64> {
        let uneven: Vec<f64> =
            weights.iter().map(|weight| weight * self.between(0.8, 1.2)).collect();
        let all: f64 = uneven.iter().sum();
        let (mut before, mut reached) = (0, 0.0);
        uneven
            .iter()
            .map(|weight| {
                reached += weight;
                let until = (total as f64 * reached / all).round() as i64;
                let part = until - before;
                before = until;
                part
            })
            .collect()
    }
}
