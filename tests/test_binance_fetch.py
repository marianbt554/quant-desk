"""Download path, with the network replaced by local bytes."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from quantdesk.data import binance

CSV = (
    b"1500000000000,1,2,0.5,1.5,1,1500003599999,1,1,1,1,0\n"
    b"1500003600000,1.5,2,1,1.8,1,1500007199999,1,1,1,1,0\n"
)


def _zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("X-1h-2017-07.csv", CSV)
    return buf.getvalue()


def _fake_get(blob: bytes, checksum: str):  # type: ignore[no-untyped-def]
    def get(url: str, retries: int = 4) -> bytes:
        if url.endswith(".CHECKSUM"):
            return f"{checksum}  X-1h-2017-07.zip\n".encode()
        if "2017-07" not in url:
            raise FileNotFoundError(url)
        return blob

    return get


def test_fetch_verifies_checksum_and_builds_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blob = _zip()
    monkeypatch.setattr(binance, "_get", _fake_get(blob, hashlib.sha256(blob).hexdigest()))
    manifest: dict[str, str] = {}
    df = binance.load_symbol("X", ["2017-06", "2017-07"], tmp_path, manifest=manifest)
    assert len(df) == 2 and list(manifest) == ["X-1h-2017-07.zip"]
    # second load uses the cache and agrees with the manifest
    df2 = binance.load_symbol("X", ["2017-07"], tmp_path, manifest=manifest)
    assert df2.equals(df)
    out = tmp_path / "m.json"
    binance.write_manifest(out, manifest)
    assert binance.read_manifest(out) == manifest


def test_fetch_rejects_bad_checksum(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(binance, "_get", _fake_get(_zip(), "0" * 64))
    with pytest.raises(ValueError, match="checksum"):
        binance.fetch_month("X", "1h", "2017-07", tmp_path)


def test_manifest_mismatch_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blob = _zip()
    monkeypatch.setattr(binance, "_get", _fake_get(blob, hashlib.sha256(blob).hexdigest()))
    with pytest.raises(ValueError, match="manifest"):
        binance.load_symbol("X", ["2017-07"], tmp_path, manifest={"X-1h-2017-07.zip": "bad"})
