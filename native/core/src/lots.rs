//! FIFO tax lots, mirroring `quantdesk.backtest.tax.LotBook` line for line.
//!
//! Times are hour indices into the simulation's master clock; the Python side turns
//! them back into timestamps.

use std::collections::VecDeque;

use crate::pysum::py_sum;

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Lot {
    pub qty: f64,
    pub unit_cost: f64, // includes the buy fee, per unit
    pub acquired: usize,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Realisation {
    pub when: usize,
    pub qty: f64,
    pub proceeds: f64, // net of the sell fee
    pub cost: f64,
    pub acquired: usize,
}

#[derive(Debug, PartialEq, Eq)]
pub enum LotError {
    NonPositiveQty,
    Oversell,
}

impl std::fmt::Display for LotError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            LotError::NonPositiveQty => write!(f, "qty must be positive"),
            LotError::Oversell => write!(f, "cannot sell more than held (no shorting)"),
        }
    }
}

#[derive(Clone, Debug, Default)]
pub struct LotBook {
    pub lots: VecDeque<Lot>,
    compensated: bool,
}

impl LotBook {
    pub fn new(compensated_sum: bool) -> Self {
        Self {
            lots: VecDeque::new(),
            compensated: compensated_sum,
        }
    }

    pub fn qty(&self) -> f64 {
        py_sum(self.lots.iter().map(|l| l.qty), self.compensated)
    }

    pub fn cost_basis(&self) -> f64 {
        py_sum(
            self.lots.iter().map(|l| l.qty * l.unit_cost),
            self.compensated,
        )
    }

    pub fn average_cost(&self) -> f64 {
        let q = self.qty();
        if q > 0.0 {
            self.cost_basis() / q
        } else {
            0.0
        }
    }

    pub fn buy(&mut self, qty: f64, unit_cost: f64, when: usize) -> Result<(), LotError> {
        if qty <= 0.0 {
            return Err(LotError::NonPositiveQty);
        }
        self.lots.push_back(Lot {
            qty,
            unit_cost,
            acquired: when,
        });
        Ok(())
    }

    pub fn sell(
        &mut self,
        qty: f64,
        net_unit_proceeds: f64,
        when: usize,
        out: &mut Vec<Realisation>,
    ) -> Result<(), LotError> {
        if qty <= 0.0 {
            return Err(LotError::NonPositiveQty);
        }
        let held = self.qty();
        if qty > held * (1.0 + 1e-9) {
            return Err(LotError::Oversell);
        }
        // A sale of (almost) everything closes the book exactly: no dust lots.
        let full_close = qty >= held * (1.0 - 1e-9);
        let mut remaining = qty;
        while let Some(lot) = self.lots.front_mut() {
            if !(full_close || remaining > 0.0) {
                break;
            }
            let take = if full_close {
                lot.qty
            } else if remaining < lot.qty {
                remaining
            } else {
                lot.qty // Python's min(a, b) returns a on ties
            };
            out.push(Realisation {
                when,
                qty: take,
                proceeds: take * net_unit_proceeds,
                cost: take * lot.unit_cost,
                acquired: lot.acquired,
            });
            lot.qty -= take;
            remaining -= take;
            if full_close || lot.qty <= 1e-12 * (lot.qty + take) {
                self.lots.pop_front();
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fifo_partial_sale_takes_the_oldest_lot_first() {
        let mut b = LotBook::new(true);
        b.buy(1.0, 10.0, 0).unwrap();
        b.buy(1.0, 20.0, 5).unwrap();
        let mut r = Vec::new();
        b.sell(1.5, 30.0, 9, &mut r).unwrap();
        assert_eq!(r.len(), 2);
        assert_eq!((r[0].qty, r[0].cost, r[0].acquired), (1.0, 10.0, 0));
        assert_eq!((r[1].qty, r[1].cost, r[1].acquired), (0.5, 10.0, 5));
        assert_eq!(b.qty(), 0.5);
    }

    #[test]
    fn near_full_sale_closes_the_book() {
        let mut b = LotBook::new(true);
        b.buy(0.1, 1.0, 0).unwrap();
        b.buy(0.2, 1.0, 1).unwrap();
        let mut r = Vec::new();
        b.sell(0.3 * (1.0 - 1e-10), 1.0, 2, &mut r).unwrap();
        assert!(b.lots.is_empty());
    }

    #[test]
    fn oversell_is_refused() {
        let mut b = LotBook::new(false);
        b.buy(1.0, 1.0, 0).unwrap();
        let mut r = Vec::new();
        assert_eq!(b.sell(1.1, 1.0, 1, &mut r), Err(LotError::Oversell));
        assert_eq!(b.sell(0.0, 1.0, 1, &mut r), Err(LotError::NonPositiveQty));
    }
}
