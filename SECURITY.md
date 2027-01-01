# Security

This repository is public, and so is its whole history and every workflow log.

## What never goes in this repo

- API keys, tokens, passwords, PINs, or `.env` files (they are in `.gitignore`).
- Personal portfolio data: holdings, cash, trades, ledgers, tax records, account numbers,
  chat IDs, or logs that print any of them.

Deleting a file later does not help, because it stays in the git history. Secrets live
only in GitHub Actions encrypted secrets, a password manager, or the provider's side.
None of the code in this repo needs a secret: it reads public market data only.

## Safeguards

- **gitleaks** scans the full history on every push and pull request (`ci.yml`), with a
  few project-specific rules in `.gitleaks.toml`. It can also run before each commit via
  `.pre-commit-config.yaml`.
- **GitHub secret scanning and push protection** should be enabled in the repository
  settings (Settings, Code security).
- **Workflows are hardened**: every third-party action is pinned to a full commit SHA,
  default permissions are read-only, and only the research workflows can write, to commit
  their own results. Pull requests from forks get no secrets.
- **Dependabot** keeps the pinned actions and Python dependencies up to date.
  Its runs get no Actions secrets, so the private-names check (`private-terms.yml`) is
  skipped on them; the daily run of that check covers its branches.

## If a secret leaks

Revoke and replace it immediately. Rewriting history is not enough, because copies stay
in clones, forks and caches.

## Reporting

Please open a private security advisory on this repository rather than a public issue.
