//! CPython's built-in `sum()` over floats.
//!
//! From Python 3.12, `sum()` of floats uses Neumaier's compensated summation
//! (CPython `bltinmodule.c`, `builtin_sum_impl`). Python 3.11 adds naively. The
//! reference engine sums lot quantities and holdings with `sum()`, so the kernel has to
//! do the same thing to match it bit for bit.

/// Sum `values` the way `sum(values)` does in CPython; `compensated` is true from 3.12.
pub fn py_sum<I: IntoIterator<Item = f64>>(values: I, compensated: bool) -> f64 {
    let mut total = 0.0_f64;
    if !compensated {
        for x in values {
            total += x;
        }
        return total;
    }
    let mut c = 0.0_f64;
    for x in values {
        let t = total + x;
        if total.abs() >= x.abs() {
            c += (total - t) + x;
        } else {
            c += (x - t) + total;
        }
        total = t;
    }
    // CPython only applies a non-zero, finite compensation (keeps -0.0 and infinities).
    if c != 0.0 && c.is_finite() {
        total += c;
    }
    total
}

#[cfg(test)]
mod tests {
    use super::py_sum;

    #[test]
    fn naive_and_compensated_differ_where_python_versions_do() {
        let xs = [0.1, 0.2, 0.3];
        // Python 3.11: 0.6000000000000001; Python 3.12+: 0.6
        assert_eq!(py_sum(xs, false), 0.6000000000000001);
        assert_eq!(py_sum(xs, true), 0.6);
    }

    #[test]
    fn empty_sum_is_zero() {
        assert_eq!(py_sum(std::iter::empty(), true), 0.0);
        assert_eq!(py_sum(std::iter::empty(), false), 0.0);
    }

    #[test]
    fn compensation_recovers_lost_small_terms() {
        let xs = [1e16, 1.0, -1e16];
        assert_eq!(py_sum(xs, true), 1.0);
        assert_eq!(py_sum(xs, false), 0.0);
    }
}
