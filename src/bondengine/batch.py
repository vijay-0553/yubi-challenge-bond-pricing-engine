"""High-throughput vectorized NumPy float64 batch bond pricer.

Designed to match the deterministic Decimal pricing engine within 1e-9 relative
error while pricing 100,000+ bond-yield pairs via vectorized SIMD operations.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Sequence

import numpy as np

from .pricing import build_pricing_vectors
from .schedule import Schedule, generate_schedule
from .termsheet import BondTermSheet, BondValidationError


@dataclass(frozen=True)
class PreparedBatch:
    """Padded 2D NumPy cash-flow representation ready for vectorized yield evaluation."""

    cf_matrix: np.ndarray        # shape (N, M_max), float64
    ft_matrix: np.ndarray        # shape (N, M_max), float64 (f * t_i)
    freqs: np.ndarray            # shape (N,), float64
    accrued: np.ndarray          # shape (N,), float64
    simple_last_mask: np.ndarray # shape (N,), bool

    @property
    def size(self) -> int:
        return int(self.freqs.shape[0])


@dataclass(frozen=True)
class BatchPriceResult:
    """Vectorized NumPy pricing outputs."""

    clean_prices: np.ndarray
    dirty_prices: np.ndarray
    accrued_interest: np.ndarray


def prepare_batch(
    bonds: Sequence[BondTermSheet],
    settlements: Sequence[date | str],
) -> PreparedBatch:
    """Project schedules and align cash-flow matrices into contiguous float64 arrays."""
    n = len(bonds)
    if len(settlements) != n:
        raise BondValidationError(
            f"bonds ({n}) and settlements ({len(settlements)}) must have equal length"
        )
    if n == 0:
        empty_2d = np.zeros((0, 0), dtype=np.float64)
        empty_1d = np.zeros((0,), dtype=np.float64)
        return PreparedBatch(
            cf_matrix=empty_2d,
            ft_matrix=empty_2d,
            freqs=empty_1d,
            accrued=empty_1d,
            simple_last_mask=np.zeros((0,), dtype=bool),
        )

    sched_cache: dict[int, Schedule] = {}
    projected = []
    max_flows = 1
    for bond, settle in zip(bonds, settlements):
        key = id(bond)
        sched = sched_cache.get(key)
        if sched is None:
            sched = generate_schedule(bond)
            sched_cache[key] = sched
        vec = build_pricing_vectors(bond, settle, schedule=sched)
        projected.append((bond.frequency, vec))
        if len(vec.cash_flows) > max_flows:
            max_flows = len(vec.cash_flows)

    cf_matrix = np.zeros((n, max_flows), dtype=np.float64)
    ft_matrix = np.zeros((n, max_flows), dtype=np.float64)
    freqs = np.empty(n, dtype=np.float64)
    accrued = np.empty(n, dtype=np.float64)
    simple_last_mask = np.zeros(n, dtype=bool)

    for i, (freq, vec) in enumerate(projected):
        m = len(vec.cash_flows)
        cf_matrix[i, :m] = [float(x) for x in vec.cash_flows]
        ft_matrix[i, :m] = [float(x) for x in vec.ft_exponents]
        freqs[i] = float(freq)
        accrued[i] = float(vec.accrued_raw)
        simple_last_mask[i] = vec.is_single_period

    return PreparedBatch(
        cf_matrix=cf_matrix,
        ft_matrix=ft_matrix,
        freqs=freqs,
        accrued=accrued,
        simple_last_mask=simple_last_mask,
    )


def price_batch_arrays(
    prepared: PreparedBatch,
    yields: np.ndarray | Sequence[float | Decimal],
    simple_yield_last_period: bool = False,
    chunk_size: int = 50_000,
) -> BatchPriceResult:
    """Evaluate clean, dirty, and accrued prices on pre-built NumPy arrays."""
    y = np.asarray(yields, dtype=np.float64)
    n = prepared.size
    if y.ndim != 1 or y.shape[0] != n:
        raise BondValidationError(
            f"yields must be a 1D array of length {n}, got shape {y.shape}"
        )
    if n == 0:
        empty = np.zeros((0,), dtype=np.float64)
        return BatchPriceResult(clean_prices=empty, dirty_prices=empty, accrued_interest=empty)
    if not np.all(np.isfinite(y)):
        raise BondValidationError("All yields must be finite")

    use_simple = simple_yield_last_period and bool(np.any(prepared.simple_last_mask))
    if use_simple:
        simple_mask = prepared.simple_last_mask
        compound_mask = ~simple_mask
        if np.any(1.0 + y[compound_mask] / prepared.freqs[compound_mask] <= 0.0):
            raise BondValidationError("Yield violates (1 + y/f) > 0 for compounded bonds")
        t_first = prepared.ft_matrix[simple_mask, 0] / prepared.freqs[simple_mask]
        if np.any(1.0 + y[simple_mask] * t_first <= 0.0):
            raise BondValidationError("Yield violates (1 + y*t) > 0 for simple-yield bonds")
    else:
        if np.any(1.0 + y / prepared.freqs <= 0.0):
            raise BondValidationError("Yield violates (1 + y/f) > 0")

    dirty = np.empty(n, dtype=np.float64)
    for start in range(0, n, chunk_size):
        end = min(start + chunk_size, n)
        cf_chunk = prepared.cf_matrix[start:end]
        ft_chunk = prepared.ft_matrix[start:end]
        y_chunk = y[start:end]
        f_chunk = prepared.freqs[start:end]

        log_base = np.log1p(y_chunk / f_chunk)
        df = np.exp(-ft_chunk * log_base[:, None])
        dirty_chunk = np.einsum("ij,ij->i", cf_chunk, df)

        if use_simple:
            local_simple = prepared.simple_last_mask[start:end]
            if np.any(local_simple):
                t_local = ft_chunk[local_simple, 0] / f_chunk[local_simple]
                dirty_chunk[local_simple] = cf_chunk[local_simple, 0] / (
                    1.0 + y_chunk[local_simple] * t_local
                )

        dirty[start:end] = dirty_chunk

    accrued = prepared.accrued.copy()
    clean = dirty - accrued
    return BatchPriceResult(
        clean_prices=clean,
        dirty_prices=dirty,
        accrued_interest=accrued,
    )


def price_batch(
    bonds: Sequence[BondTermSheet],
    settlements: Sequence[date | str],
    yields: Sequence[float | Decimal] | np.ndarray,
    simple_yield_last_period: bool = False,
) -> BatchPriceResult:
    """Price N bonds at N settlements and N yields using vectorized NumPy float64."""
    prepared = prepare_batch(bonds, settlements)
    return price_batch_arrays(
        prepared,
        yields,
        simple_yield_last_period=simple_yield_last_period,
    )


def price_yield_grid(
    bonds: Sequence[BondTermSheet],
    settlements: Sequence[date | str],
    yield_grid: Sequence[float | Decimal] | np.ndarray,
    simple_yield_last_period: bool = False,
) -> BatchPriceResult:
    """Price K bonds across S yields (N = K * S total pricings), caching schedules once per bond."""
    base = prepare_batch(bonds, settlements)
    grid = np.asarray(yield_grid, dtype=np.float64)
    if grid.ndim != 1 or grid.size == 0:
        raise BondValidationError("yield_grid must be a non-empty 1D sequence")

    s = int(grid.size)
    tiled = PreparedBatch(
        cf_matrix=np.repeat(base.cf_matrix, s, axis=0),
        ft_matrix=np.repeat(base.ft_matrix, s, axis=0),
        freqs=np.repeat(base.freqs, s),
        accrued=np.repeat(base.accrued, s),
        simple_last_mask=np.repeat(base.simple_last_mask, s),
    )
    yields_expanded = np.tile(grid, base.size)
    return price_batch_arrays(
        tiled,
        yields_expanded,
        simple_yield_last_period=simple_yield_last_period,
    )
