"""Demand-side price elasticity of demand overlay (numpy-only).

NOTE: Price elasticity is a market-microstructure / demand-side overlay for
order-book sizing and execution pricing analysis. It NEVER modifies the
deterministic fair-value price produced by ``bondengine.pricing``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np


class ElasticityError(ValueError):
    """Raised when elasticity estimation or price adjustment inputs are invalid."""


@dataclass(frozen=True)
class ElasticityResult:
    """Estimated demand elasticity metrics from observed (price, quantity) pairs."""

    arc_elasticity: float
    regression_elasticity: float
    standard_error: float
    intercept: float
    r_squared: float
    n_obs: int


@dataclass(frozen=True)
class PriceAdjustmentSuggestion:
    """Suggested execution price adjustment given target volume change and elasticity."""

    current_price: float
    suggested_price: float
    pct_price_change: float
    target_volume_change: float
    elasticity: float


def _validate_series(
    prices: Sequence[float],
    quantities: Sequence[float],
    min_points: int,
) -> tuple[np.ndarray, np.ndarray]:
    p = np.asarray(prices, dtype=np.float64)
    q = np.asarray(quantities, dtype=np.float64)

    if p.ndim != 1 or q.ndim != 1:
        raise ElasticityError("prices and quantities must be 1D sequences")
    if len(p) != len(q):
        raise ElasticityError(
            f"prices and quantities must have equal length ({len(p)} != {len(q)})"
        )
    if len(p) < min_points:
        raise ElasticityError(
            f"At least {min_points} observations are required, got {len(p)}"
        )
    if not (np.all(np.isfinite(p)) and np.all(np.isfinite(q))):
        raise ElasticityError("prices and quantities must be finite numbers")
    if np.any(p <= 0.0) or np.any(q <= 0.0):
        raise ElasticityError("All prices and quantities must be strictly positive (> 0)")
    return p, q


def arc_elasticity(
    prices: Sequence[float],
    quantities: Sequence[float],
) -> float:
    """Compute midpoint arc elasticity between min-price and max-price observations.

    Aggregates quantities by mean at duplicate min/max price points.
    """
    p, q = _validate_series(prices, quantities, min_points=2)
    p_min = float(np.min(p))
    p_max = float(np.max(p))
    if np.isclose(p_max, p_min, rtol=1e-12, atol=1e-15):
        raise ElasticityError("Zero variance in prices; arc elasticity is undefined")

    q_at_min = float(np.mean(q[np.isclose(p, p_min, rtol=1e-12, atol=1e-15)]))
    q_at_max = float(np.mean(q[np.isclose(p, p_max, rtol=1e-12, atol=1e-15)]))

    p_mid = 0.5 * (p_min + p_max)
    q_mid = 0.5 * (q_at_min + q_at_max)
    pct_q = (q_at_max - q_at_min) / q_mid
    pct_p = (p_max - p_min) / p_mid
    return float(pct_q / pct_p)


def log_log_elasticity(
    prices: Sequence[float],
    quantities: Sequence[float],
) -> tuple[float, float, float, float]:
    """Estimate constant price elasticity via OLS on ln(Q) = alpha + beta * ln(P).

    Returns ``(elasticity_beta, standard_error, intercept_alpha, r_squared)``.
    Requires at least 3 observations so residual degrees of freedom (n - 2) >= 1.
    """
    p, q = _validate_series(prices, quantities, min_points=3)
    x = np.log(p)
    y = np.log(q)

    x_mean = float(np.mean(x))
    y_mean = float(np.mean(y))
    dx = x - x_mean
    dy = y - y_mean
    sxx = float(np.dot(dx, dx))
    if sxx <= 1e-18:
        raise ElasticityError("Zero variance in log(prices); regression elasticity is undefined")

    sxy = float(np.dot(dx, dy))
    syy = float(np.dot(dy, dy))

    beta = sxy / sxx
    alpha = y_mean - beta * x_mean
    residuals = y - (alpha + beta * x)
    sse = float(np.dot(residuals, residuals))
    dof = len(p) - 2
    se_beta = float(np.sqrt((sse / dof) / sxx))
    r_squared = 1.0 - (sse / syy) if syy > 1e-18 else (1.0 if sse <= 1e-18 else 0.0)
    r_squared = float(np.clip(r_squared, 0.0, 1.0))

    return float(beta), se_beta, float(alpha), r_squared


def estimate_elasticity(
    prices: Sequence[float],
    quantities: Sequence[float],
) -> ElasticityResult:
    """Estimate both arc elasticity and log-log OLS elasticity with standard error."""
    p, q = _validate_series(prices, quantities, min_points=3)
    arc = arc_elasticity(p, q)
    beta, se_beta, alpha, r2 = log_log_elasticity(p, q)
    return ElasticityResult(
        arc_elasticity=arc,
        regression_elasticity=beta,
        standard_error=se_beta,
        intercept=alpha,
        r_squared=r2,
        n_obs=len(p),
    )


def suggest_price_adjustment(
    current_price: float,
    elasticity: float,
    target_volume_change: float,
) -> PriceAdjustmentSuggestion:
    """Suggest a demand-side price change to achieve ``target_volume_change`` (e.g. +0.10 = +10%).

    Uses the constant-elasticity inverse demand relationship:
    ``P_new = P_cur * (1 + target_volume_change) ** (1 / elasticity)``.
    """
    p_cur = float(current_price)
    eps = float(elasticity)
    dv = float(target_volume_change)

    if not (np.isfinite(p_cur) and np.isfinite(eps) and np.isfinite(dv)):
        raise ElasticityError("Inputs to suggest_price_adjustment must be finite")
    if p_cur <= 0.0:
        raise ElasticityError(f"current_price must be > 0, got {p_cur}")
    if np.isclose(eps, 0.0, atol=1e-15):
        raise ElasticityError("elasticity cannot be zero when targeting a volume change")
    if dv <= -1.0:
        raise ElasticityError(
            f"target_volume_change must be > -1.0 (-100%), got {dv}"
        )

    ratio = (1.0 + dv) ** (1.0 / eps)
    suggested = p_cur * ratio
    pct_change = ratio - 1.0
    return PriceAdjustmentSuggestion(
        current_price=p_cur,
        suggested_price=float(suggested),
        pct_price_change=float(pct_change),
        target_volume_change=dv,
        elasticity=eps,
    )
