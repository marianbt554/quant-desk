"""CPCV, PBO and the trial-log check, on synthetic data with known answers."""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from scipy import stats

from quantdesk.lab.cpcv import cpcv_paths, cpcv_splits, n_paths, select_best
from quantdesk.lab.metrics import sharpe_ratio
from quantdesk.lab.overfitting import (
    ADDED_AFTER_FIRST_RUN,
    REGISTERED,
    OverfitConfig,
    TrialCoverageError,
    UncertaintyConfig,
    pbo_bootstrap,
    run_overfit_check,
    to_json,
    to_markdown,
    trial_returns,
)
from quantdesk.lab.pbo import block_bounds, null_pbo, pbo_cscv
from quantdesk.lab.trial_log import TrialLog, study_key

PPY = 365
STUDY = "unkeyed"  # specs in these tests name neither a study nor symbols


def noise(t: int, n: int, seed: int, mean: float = 0.0, sd: float = 0.01) -> np.ndarray:
    return np.random.default_rng(seed).normal(mean, sd, (t, n))


# ---------------------------------------------------------------- reference PBO


def pbo_reference(m: np.ndarray, n_splits: int) -> tuple[float, np.ndarray, np.ndarray]:
    """The paper's algorithm written out literally: concatenate rows, compute Sharpe."""
    bounds = block_bounds(len(m), n_splits)
    n = m.shape[1]
    logits, chosen = [], []
    for combo in itertools.combinations(range(n_splits), n_splits // 2):
        rest = [b for b in range(n_splits) if b not in combo]
        is_rows = np.concatenate([np.arange(*bounds[b]) for b in combo])
        oos_rows = np.concatenate([np.arange(*bounds[b]) for b in rest])
        is_sr = [sharpe_ratio(pd.Series(m[is_rows, j]), PPY) for j in range(n)]
        oos_sr = [sharpe_ratio(pd.Series(m[oos_rows, j]), PPY) for j in range(n)]
        best = int(np.argmax(is_sr))
        rank = stats.rankdata(oos_sr)[best]
        w = rank / (n + 1)
        logits.append(math.log(w / (1 - w)))
        chosen.append(best)
    lg = np.array(logits)
    return float(np.mean(lg <= 0)), lg, np.array(chosen)


def test_pbo_matches_literal_algorithm() -> None:
    m = noise(203, 5, seed=3, mean=0.0003)  # 203 rows: blocks of unequal length
    res = pbo_cscv(m, n_splits=8, periods_per_year=PPY)
    pbo, logits, chosen = pbo_reference(m, 8)
    assert res.pbo == pbo
    np.testing.assert_array_equal(res.chosen, chosen)
    np.testing.assert_allclose(res.logits, logits, rtol=0, atol=1e-12)
    assert res.n_combinations == math.comb(8, 4)


def test_vectorised_sharpe_is_accurate_with_a_large_mean() -> None:
    # sum-of-squares variance loses digits when the mean dwarfs the spread; centring fixes it
    m = noise(400, 3, seed=4, mean=0.05, sd=1e-4)
    res = pbo_cscv(m, n_splits=4, periods_per_year=PPY)
    _, logits, _ = pbo_reference(m, 4)
    np.testing.assert_allclose(res.logits, logits, atol=1e-12)


# ---------------------------------------------------------------- PBO known answers


def test_pbo_of_pure_noise_is_about_a_half() -> None:
    # no variant has skill: the in-sample best's out-of-sample rank is a coin flip
    vals = [pbo_cscv(noise(1000, 20, seed=s), n_splits=10).pbo for s in range(8)]
    assert 0.4 < float(np.mean(vals)) < 0.65


def test_pbo_of_one_real_edge_is_near_zero() -> None:
    m = noise(1500, 10, seed=5)
    m[:, 3] += 0.004  # a Sharpe of about 7 a year; the others have none
    res = pbo_cscv(m, n_splits=16)
    assert res.pbo < 0.01
    assert res.chosen_share()[3] > 0.99
    assert res.prob_oos_loss < 0.01


def test_pbo_of_reversing_luck_is_near_one() -> None:
    # each variant has one great block and is slightly negative elsewhere. Whatever looks
    # best in-sample had its great block in-sample, so out of sample it trails every
    # variant whose great block is out of sample: textbook overfitting.
    s = 8
    t = 800
    m = noise(t, s, seed=6, mean=-0.0005, sd=0.002)
    for j, (a, b) in enumerate(block_bounds(t, s)):
        m[a:b, j] += 0.01
    res = pbo_cscv(m, n_splits=s)
    assert res.pbo == 1.0
    assert res.degradation_slope < 0


def test_pbo_is_invariant_to_scaling_each_variant() -> None:
    m = noise(500, 6, seed=7, mean=0.0002)
    scaled = m * np.array([1.0, 3.0, 0.5, 10.0, 2.0, 0.1])
    a, b = pbo_cscv(m, 10), pbo_cscv(scaled, 10)
    assert a.pbo == b.pbo
    np.testing.assert_array_equal(a.chosen, b.chosen)


def test_pbo_input_checks() -> None:
    m = noise(100, 3, seed=8)
    with pytest.raises(ValueError, match="two variants"):
        pbo_cscv(m[:, :1])
    with pytest.raises(ValueError, match="even"):
        pbo_cscv(m, n_splits=7)
    bad = m.copy()
    bad[5, 1] = np.nan
    with pytest.raises(ValueError, match="NaN"):
        pbo_cscv(bad)
    with pytest.raises(ValueError, match="two rows"):
        pbo_cscv(m[:20], n_splits=16)


def test_block_bounds_cover_every_row_once() -> None:
    b = block_bounds(103, 10)
    assert b[0][0] == 0 and b[-1][1] == 103
    assert all(x[1] == y[0] for x, y in itertools.pairwise(b))
    sizes = [y - x for x, y in b]
    assert max(sizes) - min(sizes) <= 1


# ---------------------------------------------------------------- CPCV splits


def test_split_and_path_counts() -> None:
    splits = cpcv_splits(100, 6, 2)
    assert len(splits) == math.comb(6, 2) == 15
    assert n_paths(6, 2) == 5
    paths = cpcv_paths(6, 2)
    assert len(paths) == 5
    used = sorted((s, g) for path in paths for g, s in enumerate(path))
    expected = sorted((s, g) for s, sp in enumerate(splits) for g in sp.test_groups)
    assert used == expected  # every (split, test group) pair on exactly one path


def test_purge_and_embargo_remove_the_right_rows() -> None:
    # 20 rows, 4 groups of 5; test group 1 = rows 5..9
    split = next(s for s in cpcv_splits(20, 4, 1, purge=1, embargo=2) if s.test_groups == (1,))
    assert split.test.tolist() == [5, 6, 7, 8, 9]
    # purge 1 removes row 4 (before) and row 10 (after); embargo 2 removes 11 and 12
    assert split.removed.tolist() == [4, 10, 11, 12]
    assert split.train.tolist() == [0, 1, 2, 3, *range(13, 20)]


def test_no_purge_no_embargo_trains_on_everything_else() -> None:
    for s in cpcv_splits(30, 5, 2):
        assert len(s.removed) == 0
        assert sorted([*s.train, *s.test]) == list(range(30))


@settings(max_examples=60, deadline=None)
@given(
    n_obs=st.integers(40, 200),
    n_groups=st.integers(3, 8),
    data=st.data(),
)
def test_no_training_label_overlaps_a_test_label(
    n_obs: int, n_groups: int, data: st.DataObject
) -> None:
    k = data.draw(st.integers(1, n_groups - 1))
    h = data.draw(st.integers(0, 5))
    e = data.draw(st.integers(0, 5))
    for s in cpcv_splits(n_obs, n_groups, k, purge=h, embargo=e):
        assert set(s.train).isdisjoint(s.test)
        assert len(s.train) + len(s.test) + len(s.removed) == n_obs
        test = np.asarray(s.test)
        for i in s.train:
            # label spans [i, i+h] and [j, j+h] must not overlap ...
            assert not np.any((test <= i + h) & (i <= test + h))
            # ... and no training row may sit in the embargo after a test row
            assert not np.any((i > test) & (i <= test + h + e))


# ---------------------------------------------------------------- CPCV selection


def test_one_variant_paths_rebuild_the_full_history() -> None:
    # with nothing to choose, every path is the variant's own returns, day for day
    r = noise(300, 1, seed=9, mean=0.001)
    res = select_best(r, n_groups=6, n_test_groups=2, embargo=5, periods_per_year=PPY)
    for p in res.path_returns:
        np.testing.assert_array_equal(p, r[:, 0])
    np.testing.assert_allclose(res.path_sharpe, sharpe_ratio(pd.Series(r[:, 0]), PPY))


def test_a_real_edge_is_chosen_on_every_split() -> None:
    m = noise(1000, 8, seed=10)
    m[:, 5] += 0.004
    res = select_best(m, n_groups=10, n_test_groups=2, embargo=10)
    assert (res.chosen == 5).all()
    assert res.n_paths == 9
    assert res.quantile(0.0) > 3.0


def test_noise_selection_earns_nothing_out_of_sample() -> None:
    m = noise(2000, 20, seed=11)
    res = select_best(m, n_groups=10, n_test_groups=2, embargo=10)
    full_best = max(sharpe_ratio(pd.Series(m[:, j])) for j in range(20))
    # the hindsight best looks good; the honest out-of-sample paths do not
    assert full_best > 0.5
    assert abs(float(np.median(res.path_sharpe))) < 0.6


def test_embargo_cannot_eat_the_training_set() -> None:
    with pytest.raises(ValueError, match="training rows"):
        select_best(noise(20, 2, seed=12), n_groups=2, n_test_groups=1, embargo=30)


# ---------------------------------------------------------------- trial log glue


def _log_trials(log: TrialLog, rets: pd.DataFrame, period: str = "dev") -> None:
    for c in rets.columns:
        sr = sharpe_ratio(rets[c])
        log.append(
            variant=str(c),
            spec={"name": c},
            period=period,
            sharpe_annual=sr,
            sharpe_per_period=sr / math.sqrt(365),
            n_obs=len(rets),
            metrics={},
            code_version="test",
        )


def _rets(n: int = 4, t: int = 400, seed: int = 13) -> pd.DataFrame:
    idx = pd.date_range("2019-01-01", periods=t, freq="D", tz="UTC")
    return pd.DataFrame(
        noise(t, n, seed, mean=0.0005), index=idx, columns=[f"v{i}" for i in range(n)]
    )


def test_trial_returns_accepts_the_logged_set(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "log.jsonl")
    r = _rets()
    _log_trials(log, r)
    out = trial_returns(log, r[["v3", "v1", "v0", "v2"]], "dev", study=STUDY)
    assert list(out.columns) == ["v0", "v1", "v2", "v3"]  # log order, not input order


def test_trial_returns_refuses_a_dropped_trial(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "log.jsonl")
    r = _rets()
    _log_trials(log, r)
    with pytest.raises(TrialCoverageError, match="no returns for logged trial v2"):
        trial_returns(log, r.drop(columns="v2"), "dev", study=STUDY)


def test_trial_returns_refuses_an_unlogged_column(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "log.jsonl")
    r = _rets()
    _log_trials(log, r[["v0", "v1"]])
    with pytest.raises(TrialCoverageError, match=r"not in the trial log for study .*: v2, v3"):
        trial_returns(log, r, "dev", study=STUDY)


def test_trial_returns_refuses_returns_from_another_run(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "log.jsonl")
    r = _rets()
    _log_trials(log, r)
    changed = r.copy()
    changed["v1"] *= 1.0 + np.linspace(0, 0.1, len(r))
    with pytest.raises(TrialCoverageError, match=r"v1 .* do not match its logged run"):
        trial_returns(log, changed, "dev", study=STUDY)


def test_trial_returns_counts_a_changed_spec_under_an_old_name(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "log.jsonl")
    r = _rets()
    _log_trials(log, r)
    sr = sharpe_ratio(r["v0"])
    log.append(
        "v0", {"name": "v0", "lookback": 99}, "dev", sr, sr / math.sqrt(365), len(r), {}, "x"
    )
    with pytest.raises(TrialCoverageError, match="v0 was logged with 2 different specs"):
        trial_returns(log, r, "dev", study=STUDY)


def test_trial_returns_ignores_other_periods(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "log.jsonl")
    r = _rets()
    _log_trials(log, r)
    _log_trials(log, r[["v0"]] * 2, period="holdout")
    assert list(trial_returns(log, r, "dev", study=STUDY).columns) == list(r.columns)


def test_report_renders_and_serialises(tmp_path: Path) -> None:
    r = _rets(n=5, t=600)
    bench = pd.DataFrame({"buy_and_hold_btc": noise(600, 1, 14)[:, 0]}, index=r.index)
    rep = run_overfit_check(r, "dev", bench, primary="v0")
    md = to_markdown(rep)
    assert "PBO" in md and "v0 (primary)" in md and "buy_and_hold_btc" in md
    payload = json.dumps(to_json(rep), allow_nan=False)
    back = json.loads(payload)
    assert back["pbo"]["n_combinations"] == math.comb(REGISTERED.pbo_splits, 8)
    assert len(back["cpcv"]["path_sharpe"]) == n_paths(REGISTERED.cpcv_groups, 2)
    assert math.isclose(sum(back["pbo"]["chosen_share"].values()), 1.0)


def test_registered_settings_are_fixed() -> None:
    # changing these after seeing a result is a new test; this makes the change visible
    assert OverfitConfig(16, 10, 2, 0, 20) == REGISTERED


def test_pbo_of_near_copies_averages_the_no_skill_baseline() -> None:
    # a common factor with a real edge plus small independent differences: the edge is
    # real, but which copy wins a half is noise. On average PBO is the no-skill
    # baseline (4/7 for seven variants), but one history scatters widely around it.
    vals = []
    for seed in range(40):
        common = noise(1500, 1, seed=100 + seed, mean=0.001, sd=0.02)
        m = common + noise(1500, 7, seed=200 + seed, sd=0.003)
        vals.append(pbo_cscv(m, n_splits=16).pbo)
    v = np.array(vals)
    se = v.std(ddof=1) / math.sqrt(len(v))
    assert abs(v.mean() - null_pbo(7)) < 3 * se
    assert v.std(ddof=1) > 0.1  # a single history is far from a precise estimate


# ---------------------------------------------------------------- review additions


def test_null_pbo_counts_the_middle_rank_of_an_odd_set() -> None:
    assert null_pbo(2) == 0.5 and null_pbo(20) == 0.5
    assert null_pbo(7) == 4 / 7 and null_pbo(3) == 2 / 3
    with pytest.raises(ValueError):
        null_pbo(1)


def test_pbo_of_pure_noise_with_seven_variants_is_four_sevenths() -> None:
    vals, strict = [], []
    for s in range(60):
        r = pbo_cscv(noise(400, 7, seed=1000 + s), n_splits=8, periods_per_year=PPY)
        vals.append(r.pbo)
        strict.append(r.pbo_strict)
        assert r.pbo_strict <= r.pbo
        assert r.null_pbo == 4 / 7
    v = np.array(vals)
    assert abs(v.mean() - 4 / 7) < 3 * v.std(ddof=1) / math.sqrt(len(v))
    # the middle rank (logit exactly 0) is about 1/7 of the mass
    assert 0.08 < float(np.mean(v) - np.mean(strict)) < 0.2


def _select_reference(m: np.ndarray, g: int, k: int, embargo: int, pick: str) -> np.ndarray:
    """CPCV selection written out with plain loops and sets, for comparison."""
    t, n = m.shape
    bounds = block_bounds(t, g)
    combos = list(itertools.combinations(range(g), k))

    def sr(x: np.ndarray) -> float:
        return sharpe_ratio(pd.Series(x), PPY)

    choice = []
    for cmb in combos:
        off: set[int] = set()
        for grp in cmb:
            a, b = bounds[grp]
            off |= set(range(a, min(t, b + embargo)))
        train = [i for i in range(t) if i not in off]
        scores = [sr(m[train, j]) for j in range(n)]
        choice.append(int(np.argmax(scores) if pick == "best" else np.argmin(scores)))
    out = []
    for p in range(n_paths(g, k)):
        parts = []
        for grp in range(g):
            split = [ci for ci, cmb in enumerate(combos) if grp in cmb][p]
            a, b = bounds[grp]
            parts.append(m[a:b, choice[split]])
        out.append(sr(np.concatenate(parts)))
    return np.array(out)


@pytest.mark.parametrize("pick", ["best", "worst"])
def test_cpcv_paths_match_a_literal_loop(pick: str) -> None:
    # random variants, so the choice differs from split to split and a wrong mapping
    # from splits to path segments would show
    m = noise(240, 5, seed=21, mean=0.0002)
    res = select_best(m, n_groups=6, n_test_groups=2, embargo=4, periods_per_year=PPY, pick=pick)
    assert len(set(res.chosen.tolist())) > 1
    ref = _select_reference(m, 6, 2, 4, pick)
    np.testing.assert_allclose(res.path_sharpe, ref, rtol=0, atol=1e-12)


def test_pick_worst_control_beats_every_variant_when_results_are_equal() -> None:
    # each variant has one great group and is equal over the full period: picking the
    # training *loser* looks better than any variant, which no real rule can do
    g, t = 6, 600
    m = noise(t, g, seed=22, mean=-0.0005, sd=0.002)
    for j, (a, b) in enumerate(block_bounds(t, g)):
        m[a:b, j] += 0.01
    full = [sharpe_ratio(pd.Series(m[:, j]), PPY) for j in range(g)]
    worst = select_best(m, n_groups=g, n_test_groups=1, periods_per_year=PPY, pick="worst")
    best = select_best(m, n_groups=g, n_test_groups=1, periods_per_year=PPY)
    assert float(np.min(worst.path_sharpe)) > max(full)
    assert float(np.max(best.path_sharpe)) < min(full)


def test_select_best_rejects_an_unknown_pick() -> None:
    with pytest.raises(ValueError, match="pick"):
        select_best(noise(100, 2, seed=23), n_groups=4, pick="median")


def test_pbo_bootstrap_band_is_ordered_and_reproducible() -> None:
    m = noise(400, 5, seed=24, mean=0.0002)
    cfg = UncertaintyConfig(bootstrap_paths=30, mean_block_days=10, seed=3)
    a = pbo_bootstrap(m, 8, cfg, PPY)
    b = pbo_bootstrap(m, 8, cfg, PPY)
    assert a == b
    assert 0.0 <= a.p05 <= a.p50 <= a.p95 <= 1.0
    edge = noise(600, 5, seed=25)
    edge[:, 2] += 0.004
    assert pbo_bootstrap(edge, 8, cfg, PPY).p95 < 0.05


def test_studies_sharing_a_period_name_are_kept_apart(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "log.jsonl")
    r = _rets(n=3)
    for c in r.columns:
        sr = sharpe_ratio(r[c])
        log.append(
            c,
            {"name": c, "symbols": ["ETHUSDT", "BTCUSDT"]},
            "dev",
            sr,
            sr / math.sqrt(365),
            len(r),
            {},
            "x",
        )
    etf = _rets(n=2, seed=30).rename(columns={"v0": "etf_a", "v1": "etf_b"})
    for c in etf.columns:
        sr = sharpe_ratio(etf[c])
        log.append(
            c, {"name": c, "study": "etf_trend"}, "dev", sr, sr / math.sqrt(365), len(etf), {}, "x"
        )
    crypto = study_key({"symbols": ["BTCUSDT", "ETHUSDT"]})
    assert crypto == "symbols:BTCUSDT,ETHUSDT"
    assert list(trial_returns(log, r, "dev", study=crypto).columns) == list(r.columns)
    assert list(trial_returns(log, etf, "dev", study="etf_trend").columns) == ["etf_a", "etf_b"]
    with pytest.raises(TrialCoverageError, match="not in the trial log for study"):
        trial_returns(log, pd.concat([r, etf], axis=1), "dev", study=crypto)


def test_registered_uncertainty_settings_are_fixed() -> None:
    assert UncertaintyConfig(200, 20, 0) == ADDED_AFTER_FIRST_RUN


# ---------------------------------------------------------------- the CLI command


def _cli_fixture(tmp_path: Path, period: str = "dev", end: str = "2022-12-31") -> Path:
    idx = pd.date_range(end=end, periods=500, freq="D", tz="UTC")
    rng = np.random.default_rng(40)
    eq = pd.DataFrame(
        10_000 * np.cumprod(1 + rng.normal(0.0004, 0.01, (500, 4)), axis=0),
        index=idx,
        columns=["buy_and_hold_btc", "a", "b", "c"],
    ).round(2)
    study = tmp_path / "research" / "dev"
    study.mkdir(parents=True)
    eq.to_csv(study / "equity.csv")
    meta = {"period": period, "primary": "a", "benchmarks": [{"name": "buy_and_hold_btc"}]}
    (study / "metrics.json").write_text(json.dumps(meta))
    log = TrialLog(tmp_path / "research" / "trial_log.jsonl")
    rets = eq.pct_change().dropna()
    for c in ["a", "b", "c"]:
        sr = sharpe_ratio(rets[c])
        log.append(
            c,
            {"name": c, "symbols": ["BTCUSDT", "ETHUSDT"]},
            "dev",
            sr,
            sr / math.sqrt(365),
            len(rets),
            {},
            "x",
        )
    return tmp_path


def _run_cli(root: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    from quantdesk import cli

    monkeypatch.setattr(cli, "ROOT", root)
    monkeypatch.setattr(cli, "TRIAL_LOG", root / "research" / "trial_log.jsonl")
    return cli.main(["overfit"])


def test_cli_overfit_writes_results_without_benchmarks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _cli_fixture(tmp_path)
    assert _run_cli(root, monkeypatch) == 0
    out = json.loads((root / "research" / "dev" / "overfitting.json").read_text())
    assert out["variants"] == ["a", "b", "c"]
    assert list(out["benchmark_sharpe"]) == ["buy_and_hold_btc"]


def test_cli_overfit_refuses_holdout_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _run_cli(_cli_fixture(tmp_path, period="holdout"), monkeypatch) == 2


def test_cli_overfit_refuses_data_past_the_development_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _run_cli(_cli_fixture(tmp_path, end="2023-01-05"), monkeypatch) == 2
