"""Fail if a private term appears anywhere public in this repository.

The terms (for example the names, tickers and ISINs of holdings that must stay private)
come from the PRIVATE_TERMS secret, so this public repository never contains them.
One term per line; a single line may instead hold comma-separated terms. A term that
starts with `=` is matched case-sensitively (for short tickers that are also words).

What is scanned:

* every tracked file, its path and its text (binary files are counted and skipped);
* every commit reachable from any fetched ref, message and diff, merges included
  (`--cc`), plus the heads of this repository's own pull requests, closed ones too;
* branch and tag names;
* with a GitHub token: titles and bodies of issues and pull requests, issue and review
  comments, review bodies and release notes, **written by the repository owner** (or
  `TRUSTED_AUTHORS`) only;
* the current pull request's title and body.

Only owner-written text is scanned on purpose. Pass/fail and hit locations are public;
scanning text a stranger can write would let them test guesses one comment at a time.

A term matches inside snake_case, next to digits, at a CamelCase edge, and across any
run of spaces, punctuation or line breaks between its words, but not in the middle of a
longer word ("acme" does not match "acmes" or "placement").

Logs of a public repository are public, so a hit is reported by location only, and
every term is masked first. With no terms the job fails, except on a pull request from
a fork (FORK_PR=true), which GitHub never gives secrets.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

MIN_TERM_CHARS = 3
_WORD = re.compile(r"[^\W_]+")


@dataclass(frozen=True)
class Term:
    tokens: tuple[str, ...]
    case_sensitive: bool


def parse_terms(raw: str) -> list[Term]:
    """Terms from the secret's text. Raises ValueError on a term too short to scan."""
    parts = raw.splitlines() if "\n" in raw.strip() else raw.split(",")
    terms = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        case_sensitive = p.startswith("=")
        tokens = tuple(_WORD.findall(p[1:] if case_sensitive else p))
        if sum(len(t) for t in tokens) < MIN_TERM_CHARS:
            raise ValueError(
                f"a term has fewer than {MIN_TERM_CHARS} letters or digits; "
                "it would match almost everything"
            )
        terms.append(Term(tokens, case_sensitive))
    return terms


def mask_values(raw: str) -> set[str]:
    """Strings to mask in the log: each term and each of its words, in three cases."""
    values: set[str] = set()
    for line in raw.splitlines():
        for part in line.split(","):
            p = part.strip().lstrip("=").strip()
            for v in [p, *(w for w in _WORD.findall(p) if len(w) >= MIN_TERM_CHARS)]:
                if v:
                    values |= {v, v.lower(), v.upper(), v.title()}
    return values


def _edge_ok(text: str, start: int, end: int) -> bool:
    """A match must not sit inside a longer word, except at a CamelCase edge."""
    if start > 0:
        prev, first = text[start - 1], text[start]
        if prev.isalpha() and not (prev.islower() and first.isupper()):
            return False
    if end < len(text):
        last, nxt = text[end - 1], text[end]
        if nxt.isalpha() and not (last.islower() and nxt.isupper()):
            return False
    return True


class Matcher:
    def __init__(self, terms: list[Term]) -> None:
        sep = r"[\W_]*"
        self._patterns = []
        for t in terms:
            body = sep.join(re.escape(tok) for tok in t.tokens)
            flags = 0 if t.case_sensitive else re.IGNORECASE
            # Lookahead so overlapping candidates are all tried against the edge rule.
            self._patterns.append(re.compile(f"(?=({body}))", flags))

    def spans(self, text: str) -> Iterator[tuple[int, int]]:
        for pat in self._patterns:
            for m in pat.finditer(text):
                if _edge_ok(text, m.start(1), m.end(1)):
                    yield m.start(1), m.end(1)

    def found(self, text: str) -> bool:
        return next(self.spans(text), None) is not None

    def redact(self, text: str) -> str:
        """The text with every match replaced by ***, for printing a location safely.

        Log masking alone is not enough: it is case-sensitive and exact, while a
        match here can differ in case and spacing.
        """
        spans = sorted(self.spans(text))
        out, pos = [], 0
        for a, b in spans:
            if a >= pos:
                out.append(text[pos:a])
                out.append("***")
                pos = b
            elif b > pos:
                pos = b
        out.append(text[pos:])
        return "".join(out)


def _git(*args: str, cwd: Path) -> bytes:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True).stdout


def scan_files(m: Matcher, root: Path) -> tuple[list[str], int]:
    hits: list[str] = []
    binary = 0
    for f in filter(None, _git("ls-files", "-z", cwd=root).split(b"\0")):
        name = f.decode("utf-8", errors="replace")
        shown = m.redact(name)
        if shown != name:
            hits.append(f"file path {shown}")
        try:
            data = (root / name).read_bytes()
        except (IsADirectoryError, FileNotFoundError):
            continue
        if b"\0" in data[:8192]:
            binary += 1
            continue
        text = data.decode("utf-8", errors="replace")
        lines = sorted({text.count("\n", 0, a) + 1 for a, _ in m.spans(text)})
        hits += [f"file {shown}, line {n}" for n in lines]
    return hits, binary


def scan_history(m: Matcher, root: Path) -> list[str]:
    log = _git(
        "log", "--all", "--cc", "-p", "--format=@@COMMIT %H%n%an <%ae>%n%B", cwd=root
    ).decode("utf-8", errors="replace")
    hits = []
    for chunk in re.split(r"^@@COMMIT ", log, flags=re.MULTILINE):
        if not chunk.strip():
            continue
        sha, _, body = chunk.partition("\n")
        if m.found(body):
            hits.append(f"commit {sha[:12]} (message, author or diff)")
    return hits


def scan_refs(m: Matcher, root: Path) -> list[str]:
    refs = _git("for-each-ref", "--format=%(refname)", cwd=root).decode().splitlines()
    return [
        f"ref {i + 1} of {len(refs)} (a branch or tag name)"
        for i, r in enumerate(refs)
        if m.found(r)
    ]


Fetch = Callable[[str], list[dict[str, object]]]


def github_fetch(repo: str, token: str) -> Fetch:
    def fetch(path: str) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        page = 1
        while True:
            sep = "&" if "?" in path else "?"
            req = urllib.request.Request(
                f"https://api.github.com/repos/{repo}/{path}{sep}per_page=100&page={page}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                },
            )
            with urllib.request.urlopen(req, timeout=30) as r:
                batch = json.load(r)
            if not batch:
                return out
            out += batch
            page += 1

    return fetch


def _login(item: dict[str, object]) -> str:
    user = item.get("user")
    return str(user.get("login", "")) if isinstance(user, dict) else ""


def own_pr_numbers(fetch: Fetch, repo: str) -> list[int]:
    nums = []
    for pr in fetch("pulls?state=all"):
        head = pr.get("head")
        head_repo = head.get("repo") if isinstance(head, dict) else None
        if isinstance(head_repo, dict) and head_repo.get("full_name") == repo:
            nums.append(int(str(pr["number"])))
    return nums


def fetch_pr_heads(root: Path, numbers: list[int]) -> None:
    """Fetch this repo's own PR heads (merged, closed or open) so history covers them."""
    if numbers:
        specs = [f"+refs/pull/{n}/head:refs/scan/pr/{n}" for n in numbers]
        _git("fetch", "--no-tags", "--quiet", "origin", *specs, cwd=root)


def scan_github_text(m: Matcher, fetch: Fetch, trusted: set[str], prs: list[int]) -> list[str]:
    hits = []

    def check(item: dict[str, object], where: str, *fields: str) -> None:
        if _login(item) not in trusted:
            return
        for f in fields:
            if m.found(str(item.get(f) or "")):
                hits.append(f"{where} ({f})")

    for it in fetch("issues?state=all"):
        kind = "pull request" if "pull_request" in it else "issue"
        check(it, f"{kind} #{it.get('number')}", "title", "body")
    for c in fetch("issues/comments"):
        check(c, f"comment {m.redact(str(c.get('html_url')))}", "body")
    for c in fetch("pulls/comments"):
        check(c, f"review comment {m.redact(str(c.get('html_url')))}", "body")
    for n in prs:
        for rv in fetch(f"pulls/{n}/reviews"):
            check(rv, f"review on pull request #{n}", "body")
    for rel in fetch("releases"):
        rel_user = {"user": rel.get("author")}
        if _login(rel_user) in trusted:
            for f in ("name", "body", "tag_name"):
                if m.found(str(rel.get(f) or "")):
                    hits.append(f"release {rel.get('id')} ({f})")
    return hits


def run(env: dict[str, str], root: Path, fetch: Fetch | None) -> tuple[int, list[str]]:
    """Exit code and log lines. Never puts a term in the log lines."""
    out: list[str] = []
    try:
        terms = parse_terms(env.get("PRIVATE_TERMS", ""))
    except ValueError as e:
        return 1, [f"::error::PRIVATE_TERMS: {e}"]
    if not terms:
        if env.get("FORK_PR") == "true":
            return 0, ["::notice::Pull request from a fork: no secrets, check skipped."]
        return 1, [
            "::error::PRIVATE_TERMS is empty or not set. Set it in Settings > Secrets and "
            "variables > Actions; this check fails until it is."
        ]
    out += [f"::add-mask::{v}" for v in sorted(mask_values(env.get("PRIVATE_TERMS", "")))]
    m = Matcher(terms)
    hits: list[str] = []
    repo = env.get("GITHUB_REPOSITORY", "")
    prs: list[int] = []
    if fetch is not None:
        prs = own_pr_numbers(fetch, repo)
        fetch_pr_heads(root, prs)
    file_hits, binary = scan_files(m, root)
    hits += file_hits
    hits += scan_history(m, root)
    hits += scan_refs(m, root)
    if fetch is not None:
        trusted = {env.get("GITHUB_REPOSITORY_OWNER", ""), "github-actions[bot]"}
        trusted |= {t.strip() for t in env.get("TRUSTED_AUTHORS", "").split(",") if t.strip()}
        trusted.discard("")
        hits += scan_github_text(m, fetch, trusted, prs)
    else:
        out.append("::warning::No GitHub token: issues, comments and reviews not scanned.")
    for label in ("PR_TITLE", "PR_BODY"):
        if m.found(env.get(label, "")):
            hits.append(f"this pull request's {label.split('_')[1].lower()}")
    if binary:
        out.append(f"{binary} binary file(s) not scanned.")
    if hits:
        out.append(f"::error::{len(hits)} private-term hit(s); text withheld from the log.")
        out += [f"  {h}" for h in hits]
        return 1, out
    out.append(f"No private terms found ({len(terms)} checked).")
    return 0, out


def main() -> int:
    env = dict(os.environ)
    token, repo = env.get("GITHUB_TOKEN", ""), env.get("GITHUB_REPOSITORY", "")
    fetch = github_fetch(repo, token) if token and repo else None
    code, lines = run(env, Path.cwd(), fetch)
    # Masks first, then everything else, so no later line can show a term.
    for line in sorted(lines, key=lambda s: not s.startswith("::add-mask::")):
        print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
