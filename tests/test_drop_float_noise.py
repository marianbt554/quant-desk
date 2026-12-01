"""The CI helper that keeps last-bit float noise out of committed study outputs."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).parents[1] / ".github" / "scripts" / "drop_float_noise.py"
_SPEC = importlib.util.spec_from_file_location("drop_float_noise", _PATH)
assert _SPEC and _SPEC.loader
dfn = importlib.util.module_from_spec(_SPEC)
sys.modules["drop_float_noise"] = dfn
_SPEC.loader.exec_module(dfn)


@pytest.mark.parametrize(
    ("old", "new", "same"),
    [
        ('{"sharpe": 0.5036924470510307}', '{"sharpe": 0.5036924470510311}', True),
        ("2020-01-31,1234.5678901234\n", "2020-01-31,1234.5678901236\n", True),
        ('{"sharpe": 0.5036}', '{"sharpe": 0.5037}', False),
        ('{"n": 3}', '{"n": 4}', False),
        ('{"a": 1}', '{"b": 1}', False),
        ('{"a": 1}', '{"a": 1, "b": 2}', False),
        ("x,1e-20\n", "x,2e-20\n", True),  # both are zero to within 1e-12
    ],
)
def test_same_up_to_noise(old: str, new: str, same: bool) -> None:
    assert dfn.same_up_to_noise(old, new) is same


def test_restores_noise_and_keeps_real_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def git(*a: str) -> None:
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    d = tmp_path / "out"
    d.mkdir()
    (d / "noise.json").write_text('{"x": 0.10000000000000001}\n')
    (d / "real.json").write_text('{"x": 0.1}\n')
    git("add", ".")
    git("commit", "-qm", "base")
    (d / "noise.json").write_text('{"x": 0.10000000000000003}\n')
    (d / "real.json").write_text('{"x": 0.2}\n')
    monkeypatch.chdir(tmp_path)
    assert dfn.main(["out"]) == 0
    assert (d / "noise.json").read_text() == '{"x": 0.10000000000000001}\n'
    assert (d / "real.json").read_text() == '{"x": 0.2}\n'
