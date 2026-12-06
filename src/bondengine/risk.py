"""Analytic fixed-income interest-rate risk metrics: duration, convexity, and DV01."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from .daycount import DECIMAL_PRECISION
from .pricing import build_pricing_vectors, round_output
from .schedule import Schedule
from .termsheet import BondTermSheet, BondValidationError, _to_decimal


@dataclass(frozen=True)
class RiskMetrics:
    """Analytic bond risk sensitivities at a given settlement and yield."""

    macaulay_duration: Decimal
    modified_duration: Decimal
    convexity: Decimal
    dv01: Decimal
    dirty_price: Decimal


def compute_risk_metrics(
    bond: BondTermSheet,
    settlement: date | str,
    ytm: Decimal | float | str,
    simple_yield_last_period: bool = False,
    schedule: Schedule | None = None,
) -> RiskMetrics:
    """Compute analytic Macaulay duration, modified duration, convexity, and DV01."""
    y = _to_decimal(ytm, "ytm")
    vectors = build_pricing_vectors(bond, settlement, schedule=schedule)

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        freq_dec = Decimal(bond.frequency)

        if simple_yield_last_period and vectors.is_single_period:
            t = vectors.years_to_payment[0]
            denom = Decimal("1") + y * t
            if denom <= Decimal("0"):
                raise BondValidationError(
                    f"Yield {y} causes non-positive simple-yield discount factor (1 + y*t = {denom})"
                )
            cf = vectors.cash_flows[0]
            pv = cf / denom
            mac_dur = t
            mod_dur = t / denom
            conv = (Decimal("2") * t * t) / (denom * denom)
            dv01 = pv * mod_dur * Decimal("0.0001")
        else:
            base = Decimal("1") + y / freq_dec
            if base <= Decimal("0"):
                raise BondValidationError(
                    f"Yield {y} must be > -{bond.frequency} so (1 + y/f) > 0"
                )

            ln_base = base.ln()
            inv_f = Decimal("1") / freq_dec
            pv = Decimal("0")
            weighted_t = Decimal("0")
            weighted_conv = Decimal("0")

            for cf, ft, t in zip(
                vectors.cash_flows,
                vectors.ft_exponents,
                vectors.years_to_payment,
            ):
                df = (-ft * ln_base).exp()
                pv_i = cf * df
                pv += pv_i
                weighted_t += t * pv_i
                weighted_conv += t * (t + inv_f) * pv_i

            mac_dur = weighted_t / pv
            mod_dur = mac_dur / base
            conv = (weighted_conv / pv) / (base * base)
            dv01 = pv * mod_dur * Decimal("0.0001")

        return RiskMetrics(
            macaulay_duration=round_output(mac_dur),
            modified_duration=round_output(mod_dur),
            convexity=round_output(conv),
            dv01=round_output(dv01),
            dirty_price=round_output(pv),
        )
