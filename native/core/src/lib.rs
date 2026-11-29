//! Rust kernels for the quantdesk lab.
//!
//! Every function here mirrors a Python reference implementation in `src/quantdesk`,
//! operation for operation, so that the two give bit-identical results on the same
//! inputs. The Python code stays the specification; this crate is only allowed to be
//! faster, never different. `tests/test_native_equivalence.py` checks that.
//!
//! - [`pysum`]: CPython's `sum()` over floats (compensated from Python 3.12).
//! - [`npsum`]: NumPy's pairwise summation, used by `mean` and `std`.
//! - [`lots`]: FIFO tax lots (`backtest/tax.py::LotBook`).
//! - [`sim`]: the hourly fill and stop loop (`backtest/engine.py`).
//! - [`bootstrap`]: stationary block bootstrap path statistics (`lab/bootstrap.py`).

pub mod bootstrap;
pub mod lots;
pub mod npsum;
pub mod pysum;
pub mod sim;
