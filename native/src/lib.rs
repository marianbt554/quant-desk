//! Python bindings (PyO3) for `quantdesk-core`. No logic lives here: arguments are
//! checked and converted, the core does the work, results are converted back.

use numpy::{PyArray2, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::{PyKeyError, PyValueError};
use pyo3::prelude::*;

use quantdesk_core::bootstrap::{self, Draws};
use quantdesk_core::sim::{self, Market, Order, Params, SimError};

fn to_py(e: SimError) -> PyErr {
    match e {
        SimError::NoPreviousClose(_) => PyKeyError::new_err(e.to_string()),
        _ => PyValueError::new_err(e.to_string()),
    }
}

/// The array's data in row-major order. Only C-contiguous arrays are accepted: rust-numpy's
/// `as_slice` also accepts Fortran order, which the kernels would then misread, because
/// they index (row, column) as `row * n_cols + column`.
fn contiguous<'a, T: numpy::Element>(
    a: &'a PyReadonlyArray2<'_, T>,
    name: &str,
) -> PyResult<&'a [T]> {
    let err = || PyValueError::new_err(format!("{name} must be C-contiguous"));
    if !a.is_c_contiguous() {
        return Err(err());
    }
    a.as_slice().map_err(|_| err())
}

/// State of one position: (in_position, entry hour index or None, peak close, stop).
type PyPosState = (bool, Option<usize>, f64, Option<f64>);
/// (hour, symbol, is_buy, qty, price, fee, reason)
type PyFill = (usize, usize, bool, f64, f64, f64, &'static str);
/// (hour, symbol, qty, proceeds, cost, acquired hour)
type PyRealisation = (usize, usize, f64, f64, f64, usize);

/// The hourly simulation loop. See `backtest/native_engine.py` for the driver.
#[pyclass(module = "quantdesk_native._core")]
struct Simulator {
    inner: sim::Simulator,
}

#[pymethods]
impl Simulator {
    #[new]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (open, high, low, close, present, hour_ns, *, initial_capital, fee_rate,
        slip, stop_first, take_profit_half_at_double, rebalance_band, compensated_sum))]
    fn new(
        open: PyReadonlyArray2<'_, f64>,
        high: PyReadonlyArray2<'_, f64>,
        low: PyReadonlyArray2<'_, f64>,
        close: PyReadonlyArray2<'_, f64>,
        present: PyReadonlyArray2<'_, bool>,
        hour_ns: PyReadonlyArray1<'_, i64>,
        initial_capital: f64,
        fee_rate: f64,
        slip: f64,
        stop_first: bool,
        take_profit_half_at_double: bool,
        rebalance_band: f64,
        compensated_sum: bool,
    ) -> PyResult<Self> {
        let shape = open.shape();
        let (n_sym, n_hours) = (shape[0], shape[1]);
        for (a, name) in [(&high, "high"), (&low, "low"), (&close, "close")] {
            if a.shape() != shape {
                return Err(PyValueError::new_err(format!(
                    "{name} has a different shape"
                )));
            }
        }
        if present.shape() != shape {
            return Err(PyValueError::new_err("present has a different shape"));
        }
        let m = Market {
            n_sym,
            n_hours,
            open: contiguous(&open, "open")?.to_vec(),
            high: contiguous(&high, "high")?.to_vec(),
            low: contiguous(&low, "low")?.to_vec(),
            close: contiguous(&close, "close")?.to_vec(),
            present: contiguous(&present, "present")?.to_vec(),
            hour_ns: hour_ns.as_slice()?.to_vec(),
        };
        let p = Params {
            initial_capital,
            fee_rate,
            slip,
            stop_first,
            take_profit_half_at_double,
            rebalance_band,
            compensated_sum,
        };
        Ok(Self {
            inner: sim::Simulator::new(m, p).map_err(to_py)?,
        })
    }

    fn run_hours(&mut self, py: Python<'_>, h0: usize, h1: usize) -> PyResult<()> {
        let inner = &mut self.inner;
        py.detach(|| inner.run_hours(h0, h1)).map_err(to_py)
    }

    fn end_of_day(&mut self, daily_close: Vec<f64>, daily_present: Vec<bool>) -> PyResult<()> {
        let n = self.inner.states().len();
        if daily_close.len() != n || daily_present.len() != n {
            return Err(PyValueError::new_err("one daily close per symbol"));
        }
        self.inner.end_of_day(&daily_close, &daily_present);
        Ok(())
    }

    fn pay_tax(&mut self, due: f64) {
        self.inner.pay_tax(due);
    }

    fn holdings_value(&self) -> f64 {
        self.inner.holdings_value_at_last()
    }

    /// `orders`: one (target_weight, stop or None) per symbol; due at `due_ns`.
    fn set_pending(&mut self, orders: Vec<(f64, Option<f64>)>, due_ns: i64) -> PyResult<()> {
        let orders = orders
            .into_iter()
            .map(|(target_weight, stop)| Order {
                target_weight,
                stop,
            })
            .collect();
        self.inner.set_pending(orders, due_ns).map_err(to_py)
    }

    fn states(&self) -> Vec<PyPosState> {
        self.inner
            .states()
            .iter()
            .map(|s| (s.in_position, s.entry, s.peak_close, s.stop))
            .collect()
    }

    fn last_px(&self) -> Vec<Option<f64>> {
        self.inner.last_px().to_vec()
    }

    /// FIFO lots of symbol `s`: (qty, unit_cost, acquired hour).
    fn lots(&self, s: usize) -> PyResult<Vec<(f64, f64, usize)>> {
        if s >= self.inner.states().len() {
            return Err(PyValueError::new_err("symbol index out of range"));
        }
        Ok(self
            .inner
            .lots(s)
            .lots
            .iter()
            .map(|l| (l.qty, l.unit_cost, l.acquired))
            .collect())
    }

    fn take_fills(&mut self) -> Vec<PyFill> {
        self.inner
            .take_fills()
            .into_iter()
            .map(|f| {
                (
                    f.hour,
                    f.sym,
                    f.buy,
                    f.qty,
                    f.price,
                    f.fee,
                    f.reason.as_str(),
                )
            })
            .collect()
    }

    fn take_realisations(&mut self) -> Vec<PyRealisation> {
        self.inner
            .take_realisations()
            .into_iter()
            .map(|(s, r)| (r.when, s, r.qty, r.proceeds, r.cost, r.acquired))
            .collect()
    }

    #[getter]
    fn cash(&self) -> f64 {
        self.inner.cash
    }

    #[getter]
    fn reserve(&self) -> f64 {
        self.inner.reserve
    }

    #[getter]
    fn fees(&self) -> f64 {
        self.inner.fees
    }

    #[getter]
    fn min_cash(&self) -> f64 {
        self.inner.min_cash
    }
}

/// Block bootstrap path statistics. `starts` and `jumps` are (n_paths, n); `first` is
/// (n_paths,). Returns (strategy stats (n_paths, 4), benchmark stats (n_paths, 2)).
#[pyfunction]
#[allow(clippy::type_complexity)]
fn bootstrap_path_stats<'py>(
    py: Python<'py>,
    strategy: PyReadonlyArray1<'py, f64>,
    benchmark: PyReadonlyArray1<'py, f64>,
    first: PyReadonlyArray1<'py, i64>,
    starts: PyReadonlyArray2<'py, bool>,
    jumps: PyReadonlyArray2<'py, i64>,
    periods_per_year: f64,
) -> PyResult<(Bound<'py, PyArray2<f64>>, Bound<'py, PyArray2<f64>>)> {
    // Everything is copied into owned buffers before the GIL is released: a read-only
    // borrow does not stop another Python thread from writing to the arrays meanwhile,
    // which could break the index check below or put an invalid bool in `starts`.
    let s = strategy.as_slice()?.to_vec();
    let b = benchmark.as_slice()?.to_vec();
    let n = s.len();
    if b.len() != n || n == 0 {
        return Err(PyValueError::new_err(
            "strategy and benchmark must be aligned, non-empty",
        ));
    }
    let n_paths = first.len();
    if starts.shape() != [n_paths, n] || jumps.shape() != [n_paths, n] {
        return Err(PyValueError::new_err("draws must have shape (n_paths, n)"));
    }
    if !(periods_per_year.is_finite() && periods_per_year > 0.0) {
        return Err(PyValueError::new_err("periods_per_year must be positive"));
    }
    let first = first.as_slice()?.to_vec();
    let starts = contiguous(&starts, "starts")?.to_vec();
    let jumps = contiguous(&jumps, "jumps")?.to_vec();
    if first
        .iter()
        .chain(&jumps)
        .any(|&j| j < 0 || j as usize >= n)
    {
        return Err(PyValueError::new_err("draws must be indices in [0, n)"));
    }
    let draws: Vec<Draws<'_>> = (0..n_paths)
        .map(|i| Draws {
            first: first[i],
            starts: &starts[i * n..(i + 1) * n],
            jumps: &jumps[i * n..(i + 1) * n],
        })
        .collect();
    let rows = py.detach(|| bootstrap::run(&s, &b, &draws, periods_per_year));
    let strat: Vec<Vec<f64>> = rows.iter().map(|(a, _)| a.to_vec()).collect();
    let bench: Vec<Vec<f64>> = rows.iter().map(|(_, b)| b.to_vec()).collect();
    let strat = if n_paths == 0 {
        PyArray2::zeros(py, [0, 4], false)
    } else {
        PyArray2::from_vec2(py, &strat)?
    };
    let bench = if n_paths == 0 {
        PyArray2::zeros(py, [0, 2], false)
    } else {
        PyArray2::from_vec2(py, &bench)?
    };
    Ok((strat, bench))
}

/// `_path_stats` for one return series (exposed for the equivalence tests).
#[pyfunction]
fn path_stats(
    r: PyReadonlyArray1<'_, f64>,
    periods_per_year: f64,
) -> PyResult<(f64, f64, f64, f64)> {
    let r = r.as_slice()?;
    if r.is_empty() || !(periods_per_year.is_finite() && periods_per_year > 0.0) {
        return Err(PyValueError::new_err(
            "need returns and a positive periods_per_year",
        ));
    }
    let [a, b, c, d] = bootstrap::path_stats(r, periods_per_year);
    Ok((a, b, c, d))
}

#[pymodule]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Simulator>()?;
    m.add_function(wrap_pyfunction!(bootstrap_path_stats, m)?)?;
    m.add_function(wrap_pyfunction!(path_stats, m)?)?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
