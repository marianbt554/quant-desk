//! The hourly part of `quantdesk.backtest.engine.Backtester.run`, ported 1:1.
//!
//! The Python driver (`backtest/native_engine.py`) keeps everything that involves a
//! judgement or a rule: the strategy's daily `decide()`, the tax model, the 31 December
//! settlement and the final liquidation. This struct only does the mechanical work that
//! runs every hour: filling yesterday's orders at the open, checking stops and the
//! take-profit level against the bar's low and high, and keeping cash, fees and FIFO
//! lots. Comments name the reference line each step mirrors.
//!
//! Python's `min(a, b)` and `max(a, b)` return the *first* argument on ties, which
//! `f64::min`/`max` do not promise, so [`py_min`] and [`py_max`] spell it out.

use crate::lots::{LotBook, LotError, Realisation};
use crate::pysum::py_sum;

/// Hourly bars for every symbol on one master clock, symbol-major (`s * n_hours + h`).
/// `present` is false where a symbol has no bar in that hour.
pub struct Market {
    pub n_sym: usize,
    pub n_hours: usize,
    pub open: Vec<f64>,
    pub high: Vec<f64>,
    pub low: Vec<f64>,
    pub close: Vec<f64>,
    pub present: Vec<bool>,
    pub hour_ns: Vec<i64>,
}

impl Market {
    fn at(&self, s: usize, h: usize) -> usize {
        s * self.n_hours + h
    }
}

#[derive(Clone, Copy, Debug)]
pub struct Params {
    pub initial_capital: f64,
    pub fee_rate: f64,
    pub slip: f64, // CostModel.slip, a fraction
    pub stop_first: bool,
    pub take_profit_half_at_double: bool,
    pub rebalance_band: f64,
    pub compensated_sum: bool, // CPython >= 3.12
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct PosState {
    pub in_position: bool,
    pub entry: Option<usize>,
    pub peak_close: f64,
    pub stop: Option<f64>,
}

pub const FLAT: PosState = PosState {
    in_position: false,
    entry: None,
    peak_close: 0.0,
    stop: None,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reason {
    Rebalance,
    Stop,
    TakeProfitHalf,
}

impl Reason {
    pub fn as_str(self) -> &'static str {
        match self {
            Reason::Rebalance => "rebalance",
            Reason::Stop => "stop",
            Reason::TakeProfitHalf => "take_profit_half",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Fill {
    pub hour: usize,
    pub sym: usize,
    pub buy: bool,
    pub qty: f64,
    pub price: f64,
    pub fee: f64,
    pub reason: Reason,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Order {
    pub target_weight: f64,
    pub stop: Option<f64>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum SimError {
    Lot(LotError),
    NoPreviousClose(usize),
    BadInput(&'static str),
}

impl From<LotError> for SimError {
    fn from(e: LotError) -> Self {
        SimError::Lot(e)
    }
}

impl std::fmt::Display for SimError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            SimError::Lot(e) => write!(f, "{e}"),
            SimError::NoPreviousClose(s) => write!(f, "no previous close for symbol {s}"),
            SimError::BadInput(m) => write!(f, "{m}"),
        }
    }
}

#[inline]
pub fn py_min(a: f64, b: f64) -> f64 {
    if b < a {
        b
    } else {
        a
    }
}

#[inline]
pub fn py_max(a: f64, b: f64) -> f64 {
    if b > a {
        b
    } else {
        a
    }
}

pub struct Simulator {
    m: Market,
    p: Params,
    pub cash: f64,
    pub reserve: f64,
    pub fees: f64,
    pub min_cash: f64,
    books: Vec<LotBook>,
    qty: Vec<f64>, // books[s].qty(), refreshed after every change to the book
    states: Vec<PosState>,
    took_profit: Vec<bool>,
    last_px: Vec<Option<f64>>,
    prev_close: Vec<Option<f64>>,
    pending: Option<(Vec<Order>, i64)>,
    fills: Vec<Fill>,
    reals: Vec<(usize, Realisation)>,
}

impl Simulator {
    pub fn new(m: Market, p: Params) -> Result<Self, SimError> {
        let cells = m.n_sym * m.n_hours;
        if [
            m.open.len(),
            m.high.len(),
            m.low.len(),
            m.close.len(),
            m.present.len(),
        ]
        .iter()
        .any(|&l| l != cells)
            || m.hour_ns.len() != m.n_hours
        {
            return Err(SimError::BadInput(
                "bar arrays do not match n_sym x n_hours",
            ));
        }
        if m.hour_ns.windows(2).any(|w| w[0] >= w[1]) {
            return Err(SimError::BadInput("hours must be strictly increasing"));
        }
        let n = m.n_sym;
        Ok(Self {
            cash: p.initial_capital,
            reserve: 0.0,
            fees: 0.0,
            min_cash: p.initial_capital,
            books: (0..n).map(|_| LotBook::new(p.compensated_sum)).collect(),
            qty: vec![0.0; n],
            states: vec![FLAT; n],
            took_profit: vec![false; n],
            last_px: vec![None; n],
            prev_close: vec![None; n],
            pending: None,
            fills: Vec::new(),
            reals: Vec::new(),
            m,
            p,
        })
    }

    fn sell(
        &mut self,
        s: usize,
        qty: f64,
        reference: f64,
        t: usize,
        reason: Reason,
    ) -> Result<f64, SimError> {
        let px = reference * (1.0 - self.p.slip);
        let gross = qty * px;
        let fee = gross.abs() * self.p.fee_rate;
        let net_unit = (gross - fee) / qty;
        let mut out = Vec::new();
        self.books[s].sell(qty, net_unit, t, &mut out)?;
        self.qty[s] = self.books[s].qty();
        self.reals.extend(out.into_iter().map(|r| (s, r)));
        self.fees += fee;
        self.fills.push(Fill {
            hour: t,
            sym: s,
            buy: false,
            qty,
            price: px,
            fee,
            reason,
        });
        Ok(gross - fee)
    }

    fn buy(&mut self, s: usize, value: f64, reference: f64, t: usize) -> Result<(), SimError> {
        let px = reference * (1.0 + self.p.slip);
        let spend = py_min(value, self.cash / (1.0 + self.p.fee_rate)); // never borrow
        if spend <= 0.0 {
            return Ok(());
        }
        let qty = spend / px;
        let fee = spend.abs() * self.p.fee_rate;
        self.cash -= spend + fee;
        self.fees += fee;
        self.books[s].buy(qty, (spend + fee) / qty, t)?;
        self.qty[s] = self.books[s].qty();
        self.fills.push(Fill {
            hour: t,
            sym: s,
            buy: true,
            qty,
            price: px,
            fee,
            reason: Reason::Rebalance,
        });
        Ok(())
    }

    fn holdings_value(&self, prices: impl Fn(usize) -> f64) -> f64 {
        py_sum(
            (0..self.m.n_sym).map(|s| self.qty[s] * prices(s)),
            self.p.compensated_sum,
        )
    }

    /// Step 1a: yesterday's decisions fill at this bar's open, sells before buys.
    fn execute(&mut self, t: usize, orders: &[Order]) -> Result<(), SimError> {
        let n = self.m.n_sym;
        let opens: Vec<f64> = (0..n).map(|s| self.m.open[self.m.at(s, t)]).collect();
        // the take-profit reserve is outside `cash`, so it is not subtracted again
        let capital = self.cash + self.holdings_value(|s| opens[s]);
        let cur: Vec<f64> = (0..n)
            .map(|s| {
                if capital > 0.0 {
                    self.qty[s] * opens[s] / capital
                } else {
                    0.0
                }
            })
            .collect();
        // `sorted(syms, key=target - current)`: a stable sort, like Python's
        // A December tax bill can leave cash below zero. Then the band is not applied,
        // so the rebalance sells back to the targets instead of leaving a free loan.
        let in_debt = self.cash < 0.0;
        let mut order: Vec<usize> = (0..n).collect();
        order.sort_by(|&a, &b| {
            let ka = orders[a].target_weight - cur[a];
            let kb = orders[b].target_weight - cur[b];
            ka.partial_cmp(&kb).unwrap_or(std::cmp::Ordering::Equal)
        });
        for s in order {
            let dec = orders[s];
            let px = opens[s];
            let held = self.qty[s];
            let cur_w = cur[s];
            let tgt_w = dec.target_weight;
            let opening = held == 0.0 && tgt_w > 0.0;
            let closing = held > 0.0 && tgt_w == 0.0;
            if !(opening || closing || in_debt) && (tgt_w - cur_w).abs() < self.p.rebalance_band {
                // inside the band: no trade
            } else if tgt_w < cur_w {
                let q = if closing {
                    held
                } else {
                    (cur_w - tgt_w) * capital / px
                };
                let proceeds = self.sell(s, py_min(q, held), px, t, Reason::Rebalance)?;
                self.cash += proceeds;
            } else if tgt_w > cur_w {
                self.buy(s, (tgt_w - cur_w) * capital, px, t)?;
            }
            if self.qty[s] > 0.0 {
                let st = self.states[s];
                self.states[s] = if !st.in_position {
                    let prev = self.prev_close[s].ok_or(SimError::NoPreviousClose(s))?;
                    PosState {
                        in_position: true,
                        entry: Some(t),
                        peak_close: prev,
                        stop: dec.stop,
                    }
                } else {
                    PosState {
                        stop: dec.stop,
                        ..st
                    }
                };
            } else {
                self.states[s] = FLAT;
                self.took_profit[s] = false;
            }
        }
        Ok(())
    }

    /// Simulate master hours `h0..h1` (one UTC day): fills, then stops, then marks.
    pub fn run_hours(&mut self, h0: usize, h1: usize) -> Result<(), SimError> {
        if h0 > h1 || h1 > self.m.n_hours {
            return Err(SimError::BadInput("hour range out of bounds"));
        }
        let n = self.m.n_sym;
        for t in h0..h1 {
            // 1a. execute yesterday's decisions once every symbol has a bar
            if let Some((orders, due)) = self.pending.take() {
                if self.m.hour_ns[t] >= due && (0..n).all(|s| self.m.present[self.m.at(s, t)]) {
                    self.execute(t, &orders)?;
                } else {
                    self.pending = Some((orders, due));
                }
            }

            // 1b. intrabar stop and take-profit checks
            for s in 0..n {
                let i = self.m.at(s, t);
                if self.qty[s] <= 0.0 || !self.m.present[i] {
                    continue;
                }
                let (o, h, lo) = (self.m.open[i], self.m.high[i], self.m.low[i]);
                let stop = self.states[s].stop;
                let stop_hit = matches!(stop, Some(level) if lo <= level);
                let mut tp_level = f64::NAN;
                let tp_hit = self.p.take_profit_half_at_double && !self.took_profit[s] && {
                    tp_level = 2.0 * self.books[s].average_cost();
                    h >= tp_level
                };
                if tp_hit && !(stop_hit && self.p.stop_first) {
                    let half = self.qty[s] / 2.0;
                    let v = self.sell(s, half, py_max(o, tp_level), t, Reason::TakeProfitHalf)?;
                    self.reserve += v;
                    self.took_profit[s] = true;
                }
                if let (true, Some(level)) = (stop_hit, stop) {
                    let all = self.qty[s];
                    let v = self.sell(s, all, py_min(o, level), t, Reason::Stop)?;
                    self.cash += v;
                    self.states[s] = FLAT;
                    self.took_profit[s] = false;
                    // a stop before yesterday's order filled cancels that order
                    if let Some((orders, _)) = self.pending.as_mut() {
                        orders[s] = Order {
                            target_weight: 0.0,
                            stop: None,
                        };
                    }
                }
            }

            for s in 0..n {
                let i = self.m.at(s, t);
                if self.m.present[i] {
                    self.last_px[s] = Some(self.m.close[i]);
                }
            }
            self.min_cash = py_min(self.min_cash, self.cash);
        }
        Ok(())
    }

    /// Step 2, first part: raise each open position's peak close, then remember today's
    /// last prices as "previous close". `daily_close[s]` is used where `daily_present[s]`,
    /// else the last hourly close (the reference's `.get(day, last_px)`).
    pub fn end_of_day(&mut self, daily_close: &[f64], daily_present: &[bool]) {
        for s in 0..self.m.n_sym {
            let st = self.states[s];
            if st.in_position {
                let c = if daily_present[s] {
                    daily_close[s]
                } else {
                    self.last_px[s].unwrap_or(0.0)
                };
                self.states[s] = PosState {
                    peak_close: py_max(st.peak_close, c),
                    ..st
                };
            }
        }
        self.prev_close = self.last_px.clone();
    }

    pub fn pay_tax(&mut self, due: f64) {
        self.cash -= due;
    }

    pub fn holdings_value_at_last(&self) -> f64 {
        self.holdings_value(|s| self.last_px[s].unwrap_or(0.0))
    }

    pub fn set_pending(&mut self, orders: Vec<Order>, due_ns: i64) -> Result<(), SimError> {
        if orders.len() != self.m.n_sym {
            return Err(SimError::BadInput("one order per symbol"));
        }
        self.pending = Some((orders, due_ns));
        Ok(())
    }

    pub fn states(&self) -> &[PosState] {
        &self.states
    }

    pub fn last_px(&self) -> &[Option<f64>] {
        &self.last_px
    }

    pub fn lots(&self, s: usize) -> &LotBook {
        &self.books[s]
    }

    pub fn take_fills(&mut self) -> Vec<Fill> {
        std::mem::take(&mut self.fills)
    }

    pub fn take_realisations(&mut self) -> Vec<(usize, Realisation)> {
        std::mem::take(&mut self.reals)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn market(prices: &[f64]) -> Market {
        let n = prices.len();
        let open: Vec<f64> = std::iter::once(prices[0])
            .chain(prices[..n - 1].iter().copied())
            .collect();
        let high = open
            .iter()
            .zip(prices)
            .map(|(o, c)| o.max(*c) * 1.0001)
            .collect();
        let low = open
            .iter()
            .zip(prices)
            .map(|(o, c)| o.min(*c) * 0.9999)
            .collect();
        Market {
            n_sym: 1,
            n_hours: n,
            open,
            high,
            low,
            close: prices.to_vec(),
            present: vec![true; n],
            hour_ns: (0..n as i64).map(|h| h * 3_600_000_000_000).collect(),
        }
    }

    fn params() -> Params {
        Params {
            initial_capital: 1000.0,
            fee_rate: 0.0,
            slip: 0.0,
            stop_first: true,
            take_profit_half_at_double: false,
            rebalance_band: 0.05,
            compensated_sum: true,
        }
    }

    #[test]
    fn order_fills_at_the_open_once_due_and_a_stop_sells_everything() {
        let mut px = vec![100.0; 30];
        px[26] = 90.0; // trades through the stop at 95
        let mut sim = Simulator::new(market(&px), params()).unwrap();
        sim.run_hours(0, 24).unwrap();
        sim.end_of_day(&[100.0], &[true]);
        sim.set_pending(
            vec![Order {
                target_weight: 1.0,
                stop: Some(95.0),
            }],
            25 * 3_600_000_000_000,
        )
        .unwrap();
        sim.run_hours(24, 30).unwrap();
        let fills = sim.take_fills();
        assert_eq!(fills.len(), 2);
        assert_eq!(
            (fills[0].hour, fills[0].buy, fills[0].price),
            (25, true, 100.0)
        );
        assert_eq!(
            (fills[1].hour, fills[1].reason, fills[1].price),
            (26, Reason::Stop, 95.0)
        );
        assert_eq!(sim.states()[0], FLAT);
        assert!((sim.cash - 950.0).abs() < 1e-9);
    }

    #[test]
    fn cash_never_goes_negative_on_a_full_buy_with_fees() {
        let px = vec![100.0; 48];
        let mut p = params();
        p.fee_rate = 0.004;
        p.slip = 0.001;
        let mut sim = Simulator::new(market(&px), p).unwrap();
        sim.run_hours(0, 24).unwrap();
        sim.end_of_day(&[100.0], &[true]);
        sim.set_pending(
            vec![Order {
                target_weight: 1.0,
                stop: None,
            }],
            25 * 3_600_000_000_000,
        )
        .unwrap();
        sim.run_hours(24, 48).unwrap();
        assert!(sim.cash >= -1e-9 && sim.cash < 1e-6);
        assert_eq!(sim.min_cash, sim.cash);
    }

    #[test]
    fn mismatched_arrays_are_rejected() {
        let mut m = market(&[1.0, 2.0]);
        m.close.pop();
        assert!(Simulator::new(m, params()).is_err());
    }
}
