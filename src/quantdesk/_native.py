"""Optional Rust kernels, with the pure-Python code as the fallback and the reference.

The kernels live in the separate `quantdesk-native` package (`native/`, built with
maturin). Install them with `uv sync --extra native`; that needs a Rust toolchain.
Without them everything still works, on the Python implementation the kernels are
tested against.

Choosing the implementation, everywhere a kernel exists:

- `"auto"` (the default): Rust if the extension is importable, else Python.
- `"python"`: always the reference implementation.
- `"native"`: Rust, and an error if the extension is missing.

The environment variable `QUANTDESK_NATIVE=0` turns "auto" into "python" for a whole
run, without touching code.
"""

from __future__ import annotations

import importlib
import os
from types import ModuleType
from typing import Literal

Implementation = Literal["auto", "python", "native"]

_module: ModuleType | None
_IMPORT_ERROR: ImportError | None = None
try:
    _module = importlib.import_module("quantdesk_native")
except ImportError as exc:  # the extension is optional
    _module = None
    _IMPORT_ERROR = exc


def available() -> bool:
    return _module is not None


def resolve(implementation: Implementation) -> ModuleType | None:
    """The native module to use, or None for the Python reference."""
    if implementation == "python":
        return None
    if implementation == "native":
        if _module is None:
            raise ImportError(
                "the Rust extension is not installed (uv sync --extra native)"
            ) from _IMPORT_ERROR
        return _module
    if implementation != "auto":
        raise ValueError(f"unknown implementation {implementation!r}")
    if os.environ.get("QUANTDESK_NATIVE", "1") == "0":
        return None
    return _module
