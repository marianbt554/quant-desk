"""Undo changes to study outputs that are only floating-point noise.

The same code on the same data can differ in the last bits of a float between runner
CPUs (vectorised sums take different paths). Committing that as "new results" adds
hundreds of changed lines that mean nothing. This restores every changed file under
the given directories whose text is the same as the committed version except for
numbers that agree to a relative 1e-9. A file with any real change is left as is.

Usage: python3 drop_float_noise.py DIR [DIR ...]   (run from the repository root)
"""

from __future__ import annotations

import math
import re
import subprocess
import sys

_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
REL_TOL = 1e-9
ABS_TOL = 1e-12


def same_up_to_noise(old: str, new: str) -> bool:
    if _NUM.sub("#", old) != _NUM.sub("#", new):
        return False
    return all(
        math.isclose(float(a), float(b), rel_tol=REL_TOL, abs_tol=ABS_TOL)
        for a, b in zip(_NUM.findall(old), _NUM.findall(new), strict=True)
    )


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, check=True, text=True).stdout


def main(dirs: list[str]) -> int:
    changed = _git("diff", "--name-only", "--", *dirs).split()
    for path in changed:
        old = _git("show", f"HEAD:{path}")
        with open(path, encoding="utf-8") as f:
            new = f.read()
        if same_up_to_noise(old, new):
            _git("checkout", "--", path)
            print(f"{path}: float noise only, restored")
        else:
            print(f"{path}: real change, kept")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
