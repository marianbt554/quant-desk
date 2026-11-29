//! Path statistics for the stationary block bootstrap (`lab/bootstrap.py`).
//!
//! The random draws stay in Python, made by the same NumPy generator calls in the same
//! order as the reference, so both sides resample *identical* index paths. Only the
//! per-path work moves here: building the index path, compounding the returns, and the
//! CAGR, Sharpe, drawdown and worst-month statistics. Paths are independent, so they run
//! in parallel with rayon; each path's result does not depend on the thread count.

use rayon::prelude::*;

use crate::npsum::{mean, quantile_linear, std_ddof1};

/// The random draws for one bootstrap path, as the reference makes them.
pub struct Draws<'a> {
    pub first: i64,         // rng.integers(n)
    pub starts: &'a [bool], // rng.random(n) < 1 / mean_block
    pub jumps: &'a [i64],   // rng.integers(n, size=n)
}

/// `stationary_bootstrap_indices`, given the draws.
pub fn indices(d: &Draws<'_>, out: &mut Vec<usize>) {
    let n = d.starts.len();
    out.clear();
    out.push(d.first as usize);
    for t in 1..n {
        let next = if d.starts[t] {
            d.jumps[t] as usize
        } else {
            (out[t - 1] + 1) % n
        };
        out.push(next);
    }
}

struct Scratch {
    idx: Vec<usize>,
    r: Vec<f64>,
    eq: Vec<f64>,
    tmp: Vec<f64>,
}

impl Scratch {
    fn new() -> Self {
        Self {
            idx: Vec::new(),
            r: Vec::new(),
            eq: Vec::new(),
            tmp: Vec::new(),
        }
    }
}

/// `_path_stats(r, ppy)`: (CAGR, Sharpe, max drawdown, 5% quantile of 30-day returns).
pub fn path_stats(r: &[f64], ppy: i64) -> [f64; 4] {
    let mut s = Scratch::new();
    path_stats_with(r, ppy, &mut s)
}

fn path_stats_with(r: &[f64], ppy: i64, s: &mut Scratch) -> [f64; 4] {
    let n = r.len();
    s.eq.clear();
    let mut acc = 1.0;
    for (i, &x) in r.iter().enumerate() {
        let g = 1.0 + x;
        acc = if i == 0 { g } else { acc * g };
        s.eq.push(acc);
    }
    let years = n as f64 / ppy as f64;
    let cagr = s.eq[n - 1].powf(1.0 / years) - 1.0;
    let sd = std_ddof1(r, &mut s.tmp);
    let sr = if sd == 0.0 {
        0.0
    } else {
        mean(r) / sd * (ppy as f64).sqrt()
    };
    let mut peak = f64::NEG_INFINITY;
    let mut worst = f64::INFINITY;
    for &e in &s.eq {
        // np.maximum.accumulate, then the minimum of eq / peak - 1
        peak = if e > peak || peak.is_nan() { e } else { peak };
        let dd = e / peak - 1.0;
        if dd < worst || dd.is_nan() {
            worst = dd;
        }
    }
    let mdd = -worst;
    s.tmp.clear();
    if n > 30 {
        s.tmp.extend((30..n).map(|i| s.eq[i] / s.eq[i - 30] - 1.0));
    } else {
        s.tmp.push(s.eq[n - 1] - 1.0);
    }
    let worst_month = quantile_linear(&mut s.tmp, 0.05);
    [cagr, sr, mdd, worst_month]
}

/// Statistics for every path: strategy `[cagr, sharpe, mdd, worst_month]` and
/// benchmark `[cagr, sharpe]`, resampled with the same indices.
pub fn run(
    strategy: &[f64],
    benchmark: &[f64],
    draws: &[Draws<'_>],
    ppy: i64,
) -> Vec<([f64; 4], [f64; 2])> {
    draws
        .par_iter()
        .map_init(Scratch::new, |s, d| {
            indices(d, &mut s.idx);
            let idx = std::mem::take(&mut s.idx);
            s.r.clear();
            s.r.extend(idx.iter().map(|&i| strategy[i]));
            let r = std::mem::take(&mut s.r);
            let a = path_stats_with(&r, ppy, s);
            let mut r = r;
            r.clear();
            r.extend(idx.iter().map(|&i| benchmark[i]));
            let b = path_stats_with(&r, ppy, s);
            s.r = r;
            s.idx = idx;
            (a, [b[0], b[1]])
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn index_path_wraps_and_restarts_on_a_block_start() {
        let starts = [false, false, true, false];
        let jumps = [0, 0, 1, 0];
        let d = Draws {
            first: 3,
            starts: &starts,
            jumps: &jumps,
        };
        let mut out = Vec::new();
        indices(&d, &mut out);
        assert_eq!(out, vec![3, 0, 1, 2]);
    }

    #[test]
    fn constant_returns_have_known_statistics() {
        let r = vec![0.001; 365];
        let [cagr, sr, mdd, wm] = path_stats(&r, 365);
        assert!((cagr - (1.001f64.powi(365) - 1.0)).abs() < 1e-12);
        assert!(sr.is_finite());
        assert_eq!(mdd, 0.0);
        assert!((wm - (1.001f64.powi(30) - 1.0)).abs() < 1e-12);
    }
}
