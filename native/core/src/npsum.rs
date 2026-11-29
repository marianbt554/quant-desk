//! NumPy's pairwise summation for contiguous float64 arrays.
//!
//! `np.add.reduce` (behind `mean`, `std` and `sum`) does not add left to right: blocks of
//! up to 128 values are summed with eight interleaved accumulators, and longer arrays are
//! split in two recursively (NumPy `loops_utils.h.src`, `pairwise_sum`). Copying that
//! order is what makes the bootstrap statistics match NumPy bit for bit, not just
//! approximately.

const BLOCK: usize = 128;

/// `np.sum(a)` for a contiguous float64 slice.
pub fn pairwise_sum(a: &[f64]) -> f64 {
    0.0 + pairwise(a)
}

fn pairwise(a: &[f64]) -> f64 {
    let n = a.len();
    if n < 8 {
        let mut res = 0.0;
        for &x in a {
            res += x;
        }
        res
    } else if n <= BLOCK {
        let mut r = [a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]];
        let mut i = 8;
        while i < n - (n % 8) {
            for j in 0..8 {
                r[j] += a[i + j];
            }
            i += 8;
        }
        let mut res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        while i < n {
            res += a[i];
            i += 1;
        }
        res
    } else {
        let mut n2 = n / 2;
        n2 -= n2 % 8;
        pairwise(&a[..n2]) + pairwise(&a[n2..])
    }
}

/// `a.mean()`.
pub fn mean(a: &[f64]) -> f64 {
    pairwise_sum(a) / a.len() as f64
}

/// `a.std(ddof=1)`: mean, squared deviations, pairwise sum, divide, square root.
pub fn std_ddof1(a: &[f64], scratch: &mut Vec<f64>) -> f64 {
    let m = mean(a);
    scratch.clear();
    scratch.extend(a.iter().map(|&x| {
        let d = x - m;
        d * d
    }));
    let n = a.len();
    let denom = if n > 1 { (n - 1) as f64 } else { 0.0 };
    (pairwise_sum(scratch) / denom).sqrt()
}

/// `np.quantile(a, q)` with the default "linear" method. `a` is reordered in place.
///
/// NumPy returns NaN when any element is NaN, so this does too (sorting with
/// `total_cmp` would otherwise put a negative NaN first and `f64::min` would skip it).
pub fn quantile_linear(a: &mut [f64], q: f64) -> f64 {
    let n = a.len();
    if a.iter().any(|x| x.is_nan()) {
        return f64::NAN;
    }
    // NumPy's "linear" method (Hyndman and Fan type 7): virtual index (n - 1) * q
    let vi = (n - 1) as f64 * q;
    if vi >= (n - 1) as f64 {
        return select(a, n - 1);
    }
    if vi < 0.0 {
        return select(a, 0);
    }
    let prev = vi.floor();
    let lo = prev as usize;
    let gamma = vi - prev;
    let below = select(a, lo);
    // the next order statistic is the smallest value above position `lo`
    let above = a[lo + 1..].iter().copied().fold(f64::INFINITY, f64::min);
    lerp(below, above, gamma)
}

fn select(a: &mut [f64], k: usize) -> f64 {
    let (_, v, _) = a.select_nth_unstable_by(k, |x, y| x.total_cmp(y));
    *v
}

/// NumPy's `_lerp`: switches formula at t = 0.5 so the result is monotonic in t.
fn lerp(a: f64, b: f64, t: f64) -> f64 {
    let diff = b - a;
    if t >= 0.5 {
        b - diff * (1.0 - t)
    } else {
        a + diff * t
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn short_and_long_sums_are_exact_on_integers() {
        let v: Vec<f64> = (1..=1000).map(f64::from).collect();
        assert_eq!(pairwise_sum(&v), 500_500.0);
        assert_eq!(pairwise_sum(&v[..5]), 15.0);
    }

    #[test]
    fn quantile_matches_hand_computed_linear_interpolation() {
        let mut v = vec![5.0, 1.0, 4.0, 2.0, 3.0];
        // virtual index (n - 1) * q = 0.2, between 1 and 2
        assert!((quantile_linear(&mut v, 0.05) - 1.2).abs() < 1e-15);
        let mut v = vec![5.0, 1.0, 4.0, 2.0, 3.0];
        assert_eq!(quantile_linear(&mut v, 0.5), 3.0);
        let mut v = vec![2.0];
        assert_eq!(quantile_linear(&mut v, 0.05), 2.0);
    }

    #[test]
    fn quantile_virtual_index_is_n_minus_one_times_q() {
        // sqrt(2..11), q = 0.05: np.quantile gives 1.541348460451408. The earlier index
        // formula, n * q + (1 - q) - 1, differs from (n - 1) * q in the last bit here
        // and returned 1.5413484604514078.
        let mut v: Vec<f64> = (0..9).map(|i| (f64::from(i) + 2.0).sqrt()).collect();
        assert_eq!(quantile_linear(&mut v, 0.05), 1.541348460451408);
    }

    #[test]
    fn quantile_of_data_with_nan_is_nan() {
        // a NaN with the sign bit set, as x86 produces for 0 / 0: total_cmp sorts it first
        let mut v = vec![1.0, -f64::NAN, 3.0, -1.0];
        assert!(quantile_linear(&mut v, 0.05).is_nan());
    }

    #[test]
    fn std_of_constant_is_zero() {
        let mut s = Vec::new();
        assert_eq!(std_ddof1(&[3.0; 10], &mut s), 0.0);
    }
}
