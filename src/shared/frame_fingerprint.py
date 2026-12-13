"""Deterministic fingerprints for small read-model projections."""

from __future__ import annotations

from hashlib import blake2b

import numpy as np
import polars as pl

_FINGERPRINT_ALGO = "hash_rows_blake2b_v1"


def frame_fingerprint(frame: pl.DataFrame, columns: list[str]) -> str:
    """Return a deterministic 128-bit hex digest for the selected columns.

    Uses Polars ``hash_rows`` with fixed seeds and feeds an ordered ``u64``
    buffer into ``blake2b``, prefixed with the algorithm tag, Polars version,
    row height, and ordered column/dtype schema so cache keys automatically
    invalidate across Polars upgrades or schema changes.
    """
    selected = frame.select(columns)
    schema_sig = "|".join(f"{name}:{dtype}" for name, dtype in selected.schema.items())
    prefix = f"{_FINGERPRINT_ALGO}|{pl.__version__}|{selected.height}|{schema_sig}\x00"
    hasher = blake2b(prefix.encode("utf-8"), digest_size=16)
    if selected.height > 0:
        row_hashes = selected.hash_rows(seed=0, seed_1=1, seed_2=2, seed_3=3)
        ordered_u64 = np.asarray(row_hashes.to_numpy(), dtype="<u8")
        hasher.update(ordered_u64.tobytes())
    return hasher.hexdigest()
