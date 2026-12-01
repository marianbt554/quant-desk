"""Fail if any private term appears in the tree, the git history, or the PR text.

The terms (for example the names of holdings that must stay private) come from the
PRIVATE_TERMS secret, one per line or comma-separated, so this public repository never
contains them. Logs of a public repository are public too, so a hit is reported by
location only: file and line, or commit, never the matching text.

Skips with a notice when the secret is not set (forks, or before it is configured).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path


def main() -> int:
    raw = os.environ.get("PRIVATE_TERMS", "")
    terms = [t.strip() for t in re.split(r"[\n,]", raw) if t.strip()]
    if not terms:
        print("::notice::PRIVATE_TERMS is not set; private-term check skipped.")
        return 0
    for t in terms:
        print(f"::add-mask::{t}")
    pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, terms)) + r")\b", re.IGNORECASE)
    hits: list[str] = []

    files = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout.split(
        b"\0"
    )
    for f in filter(None, files):
        name = f.decode()
        try:
            text = Path(name).read_text(encoding="utf-8", errors="ignore")
        except (IsADirectoryError, FileNotFoundError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if pattern.search(line):
                hits.append(f"file {name}, line {n}")

    log = subprocess.run(
        ["git", "log", "--all", "-p", "--format=@@COMMIT %H%n%B"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", errors="ignore")
    commit = "?"
    flagged: set[str] = set()
    for line in log.splitlines():
        if line.startswith("@@COMMIT "):
            commit = line.split()[1]
        elif commit not in flagged and pattern.search(line):
            flagged.add(commit)
            hits.append(f"commit {commit[:12]} (message or diff)")

    for label in ("PR_TITLE", "PR_BODY"):
        if pattern.search(os.environ.get(label, "")):
            hits.append(f"pull request {label.split('_')[1].lower()}")

    if hits:
        print(f"::error::{len(hits)} private-term hit(s); text withheld from the log.")
        for h in hits:
            print(f"  {h}")
        return 1
    print(f"No private terms found ({len(terms)} checked).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
