"""The private-terms CI check (.github/scripts/private_terms.py). All terms are invented."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "private_terms", Path(__file__).parents[1] / ".github" / "scripts" / "private_terms.py"
)
assert _SPEC and _SPEC.loader
pt = importlib.util.module_from_spec(_SPEC)
sys.modules["private_terms"] = pt
_SPEC.loader.exec_module(pt)

TERMS = "Zorbex\nQ9QQ00000016\nBroad Wide Fund\n=NET\nVantor Inc."


def matcher(raw: str = TERMS) -> pt.Matcher:  # type: ignore[name-defined]
    return pt.Matcher(pt.parse_terms(raw))


@pytest.mark.parametrize(
    "text",
    [
        "zorbex_thesis.md",
        "weight_ZORBEX = 0.4",
        "ZORBEX2026",
        "ZorbexThesis",
        "myZorbex",
        "see zorbex.",
        "q9qq00000016",
        "Broad  Wide\nFund",
        "BroadWideFund",
        "broad-wide-fund",
        "the NET position",
        "Vantor Inc. said",
        "Vantor Inc",
    ],
)
def test_catches_the_ways_a_name_leaks(text: str) -> None:
    assert matcher().found(text)


@pytest.mark.parametrize(
    "text",
    ["zorbexes", "unzorbex", "ZORBEXA", "the net result", "network", "Broad Wider Fund"],
)
def test_does_not_match_inside_longer_words(text: str) -> None:
    assert not matcher().found(text)


def test_comma_separated_secret_still_works() -> None:
    m = matcher("Zorbex, Q9QQ00000016")
    assert m.found("a zorbex") and m.found("Q9QQ00000016")


def test_too_short_term_is_an_error() -> None:
    with pytest.raises(ValueError, match="fewer than"):
        pt.parse_terms("Zorbex\nAB")


def test_redact_hides_every_match() -> None:
    m = matcher()
    assert m.redact("docs/zorbex_thesis.md") == "docs/***_thesis.md"
    assert m.redact("nothing here") == "nothing here"


def test_mask_values_cover_case_variants_and_words() -> None:
    v = pt.mask_values("Broad Wide Fund\n=NET")
    assert {"Broad Wide Fund", "broad wide fund", "BROAD", "wide", "NET", "net"} <= v


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.txt").write_text("clean\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "start")
    return tmp_path


def run(root: Path, **env: str) -> tuple[int, list[str]]:
    base = {"PRIVATE_TERMS": TERMS}
    base.update(env)
    return pt.run(base, root, None)  # type: ignore[no-any-return]


def body(lines: list[str]) -> str:
    """The log without the mask commands (which GitHub does not print)."""
    return "\n".join(x for x in lines if not x.startswith("::add-mask::"))


def test_clean_repo_passes(repo: Path) -> None:
    code, lines = run(repo)
    assert code == 0
    assert "No private terms found (5 checked)." in lines


def test_missing_secret_fails_except_on_fork_pulls(repo: Path) -> None:
    assert run(repo, PRIVATE_TERMS="")[0] == 1
    code, lines = run(repo, PRIVATE_TERMS="", FORK_PR="true")
    assert code == 0 and "fork" in lines[0]


def test_hit_in_file_reports_location_never_text(repo: Path) -> None:
    (repo / "zorbex_notes.md").write_text("line one\nholding: ZORBEX 41%\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "notes")
    code, lines = run(repo)
    log = body(lines)
    assert code == 1
    assert "file ***_notes.md, line 2" in log
    assert "file path ***_notes.md" in log
    assert "zorbex" not in log.lower()
    # Masks come before anything else in what main() prints.
    assert lines[0].startswith("::add-mask::") or lines[0].startswith("::")


def test_hit_only_in_history_and_commit_message(repo: Path) -> None:
    (repo / "a.txt").write_text("Q9QQ00000016\n")
    _git(repo, "commit", "-qam", "add it")
    (repo / "a.txt").write_text("clean\n")
    _git(repo, "commit", "-qam", "remove it")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "about Vantor Inc. today")
    code, lines = run(repo)
    assert code == 1
    assert sum("commit " in x for x in lines) == 3  # added, removed, message


def test_hit_in_a_merge_resolution(repo: Path) -> None:
    _git(repo, "checkout", "-qb", "side")
    (repo / "f.txt").write_text("x\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "side")
    _git(repo, "checkout", "-q", "main")
    (repo / "g.txt").write_text("y\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "main")
    _git(repo, "merge", "-q", "--no-commit", "side")
    (repo / "f.txt").write_text("x\nzorbex\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "merge")
    (repo / "f.txt").write_text("x\n")
    _git(repo, "commit", "-qam", "clean up")
    code, lines = run(repo)
    assert code == 1 and any("commit" in x for x in lines)


def test_hit_in_branch_name_and_pr_text(repo: Path) -> None:
    _git(repo, "branch", "zorbex-idea")
    code, lines = run(repo, PR_BODY="the broad wide fund")
    log = body(lines)
    assert code == 1
    assert "a branch or tag name" in log
    assert "this pull request's body" in log
    assert "zorbex" not in log.lower()


def test_binary_files_are_counted(repo: Path) -> None:
    (repo / "b.bin").write_bytes(b"\0zorbex")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "bin")
    code, lines = run(repo)
    assert code == 0  # the bytes are not read, and git shows no text diff for them
    assert "1 binary file(s) not scanned." in lines


def test_github_text_only_from_trusted_authors(repo: Path) -> None:
    def fetch(path: str) -> list[dict[str, object]]:
        owner, stranger = {"login": "owner"}, {"login": "stranger"}
        data: dict[str, list[dict[str, object]]] = {
            "pulls?state=all": [
                {"number": 1, "head": {"repo": {"full_name": "o/r"}}},
                {"number": 2, "head": {"repo": {"full_name": "fork/r"}}},
            ],
            "issues?state=all": [
                {"number": 1, "title": "t", "body": "Zorbex", "user": owner, "pull_request": {}},
                {"number": 3, "title": "Zorbex", "body": "", "user": stranger},
            ],
            "issues/comments": [
                {"body": "zorbex", "user": stranger, "html_url": "u1"},
                {"body": "BROAD WIDE FUND", "user": owner, "html_url": "u2"},
            ],
            "pulls/comments": [{"body": "fine", "user": owner, "html_url": "u3"}],
            "pulls/1/reviews": [{"body": "zorbex", "user": owner}],
            "releases": [{"id": 9, "name": "Zorbex", "author": owner}],
        }
        return data.get(path, [])

    hits = pt.scan_github_text(matcher(), fetch, {"owner"}, [1])
    assert hits == [
        "pull request #1 (body)",
        "comment u2 (body)",
        "review on pull request #1 (body)",
        "release 9 (name)",
    ]
    assert pt.own_pr_numbers(fetch, "o/r") == [1]
