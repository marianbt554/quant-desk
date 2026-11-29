# Research outputs

Everything in this folder is written by code, mostly by the CI workflows, so each number
can be traced to a commit.

| File | Written by | What it is |
| --- | --- | --- |
| `trial_log.jsonl` | every study run | Append-only log of every variant tested, with its spec hash and metrics. Never edited by hand. |
| `data_manifest.json` | `quantdesk fetch` | SHA-256 of every market data file used. |
| `dev/` | `research-dev` workflow | Development-period study (2017-08 to 2022-12): report, metrics, daily equity. |
| `holdout/frozen_spec.json` | `quantdesk freeze` | The rule frozen before the holdout, with its hash. |
| `holdout/` | `research-holdout` workflow | The single out-of-sample run (2023-01 to 2026-10). |

## Protocol

1. The rule and its variants are registered in `src/quantdesk/lab/variants.py` before any
   result is seen.
2. CI runs the development study and commits the results here.
3. The primary rule is frozen (`quantdesk freeze`) and the spec is committed.
4. That commit triggers the holdout run, once. Its result stands, pass or fail.
5. A failed rule is dropped. A new idea needs new unseen data, or paper trading.
