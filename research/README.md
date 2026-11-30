# Research outputs

Everything in this folder is written by code, mostly by the CI workflows, so each number
can be traced to a commit.

| File | Written by | What it is |
| --- | --- | --- |
| `trial_log.jsonl` | every study run | Append-only log of every variant tested, with its spec hash and metrics. Never edited by hand. |
| `data_manifest.json` | `quantdesk fetch` | SHA-256 of every market data file used. |
| `dev/` | `research-dev` workflow | Development-period study (2017-08 to 2022-12): report, metrics, daily equity. |
| `dev/overfitting.md`, `dev/overfitting.json` | `quantdesk overfit` (in the `research-dev` workflow) | PBO and CPCV over every development trial in the trial log. |
| `holdout/frozen_spec.json` | `quantdesk freeze` | The rule frozen before the holdout, with its hash. |
| `holdout/` | `research-holdout` workflow | The out-of-sample run (2023-01 to 2026-10), and any pre-registered correction runs. |
| `etf_trend/PREREGISTRATION.md` | by hand, before any run | The ETF trend study's rules, data, periods, pass bar and trials. |
| `etf_trend/dev/` | `research-etf-dev` workflow | ETF study, development period (2001-09 to 2022-12), with its overfitting check. |
| `etf_trend/holdout/` | `research-etf-holdout` workflow | ETF study, the holdout (2023-01 to 2026-09): one original run, archived in `run1/`, and one declared correction run for an engine bug (`corrections.json`). |
| `etf_trend/data_manifest.json` | `quantdesk etf-dev` / `etf-holdout` | Fingerprints of the monthly series used, so a vendor revision fails the run. |
| `etf_trend/FINDINGS.md` | by hand, after both runs | The ETF study's write-up. |
| `pm_crash_brake/PREREGISTRATION.md` | by hand, before any code | The PM crash-brake study's question, trials, periods and pass bar, with Amendment 1. |
| `pm_crash_brake/run/` | `research-brake` workflow | The study's single locked run (periods A and B together): frozen spec, result, report, equity, overfitting check. |
| `pm_crash_brake/data_manifest.json` | `quantdesk brake-run` | Fingerprints of the long monthly series used. |
| `pm_crash_brake/FINDINGS.md` | by hand, after the run | The crash-brake study's write-up. |
| `crypto_donchian/PREREGISTRATION.md` | by hand, before any code | The crypto Donchian study's rule, trials, periods, data use status and pass bar. |
| `crypto_donchian/run/` | `research-donchian` workflow | The study's single locked run (development, clean BTC 2013 to 2017 and second-use 2023 to 2026 together): frozen spec, result, report, equity per period, overfitting check. |
| `crypto_donchian/FINDINGS.md` | by hand, after the run | The crypto Donchian study's write-up. |
| `crypto_donchian/data_manifest.json` | `quantdesk donchian-run` | Fingerprint of the Bitstamp BTC/USD series (the API publishes no checksums). |
| `data_uses.json` | each study's locked run (first entries backfilled by hand) | Every time a study scored a stretch of market data, so a second use is counted. |

## Protocol

1. The rule and its variants are registered in `src/quantdesk/lab/variants.py` before any
   result is seen.
2. CI runs the development study and commits the results here.
3. The primary rule is frozen (`quantdesk freeze`) and the spec is committed.
4. That commit triggers the holdout run, once. Its result stands, pass or fail.
5. If an engine bug is found later, the *same frozen rule* may be re-run as a correction:
   the request and its reason are committed to `holdout/corrections.json` first, each
   request runs once, the earlier outputs are archived (`holdout/run1/`), and
   `holdout/result.json` counts every run. A correction cannot upgrade a verdict.
6. A failed rule is dropped. A new idea needs new unseen data, or paper trading.
