"""Deterministic Decimal bond pricing, yield solver, accrued interest, and zero-curve valuation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Iterable, Sequence

from .daycount import DECIMAL_PRECISION, year_fraction
from .schedule import CashFlow, Schedule, generate_schedule
from .termsheet import BondTermSheet, BondValidationError, _to_decimal, validate_settlement

# Documented rounding precision for returned pricing & yield values (ROUND_HALF_UP).
# 12 decimal places preserves sub-1e-10 YTM round-trip accuracy even on 1-day-to-maturity bonds.
OUTPUT_QUANT = Decimal("1e-12")
MONEY_QUANT = Decimal("0.01")


def round_output(value: Decimal, quant: Decimal = OUTPUT_QUANT) -> Decimal:
    """Round ``value`` using explicit ROUND_HALF_UP at ``quant``."""
    return value.quantize(quant, rounding=ROUND_HALF_UP)


def round_money(value: Decimal, places: int = 2) -> Decimal:
    """Round a monetary amount to ``places`` decimal places using ROUND_HALF_UP."""
    quant = Decimal("1").scaleb(-places)
    return value.quantize(quant, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class PriceResult:
    """Bond valuation output in Decimal precision."""

    clean_price: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    ytm: Decimal | None = None


@dataclass(frozen=True)
class ZeroCurvePoint:
    """Single tenor/rate point on a zero-coupon yield curve."""

    tenor: Decimal
    rate: Decimal

    def __post_init__(self) -> None:
        t = _to_decimal(self.tenor, "tenor")
        r = _to_decimal(self.rate, "rate")
        if t < Decimal("0"):
            raise BondValidationError(f"Zero curve tenor must be >= 0, got {t}")
        object.__setattr__(self, "tenor", t)
        object.__setattr__(self, "rate", r)


class ZeroCurve:
    """Zero-coupon discount curve with linear interpolation on zero rates and flat extrapolation."""

    def __init__(
        self,
        points: Iterable[ZeroCurvePoint | tuple[Decimal | float | str, Decimal | float | str]],
        compounding: str = "continuous",
    ) -> None:
        parsed: list[ZeroCurvePoint] = []
        for item in points:
            if isinstance(item, ZeroCurvePoint):
                parsed.append(item)
            elif isinstance(item, (tuple, list)) and len(item) == 2:
                parsed.append(ZeroCurvePoint(tenor=item[0], rate=item[1]))  # type: ignore[arg-type]
            else:
                raise BondValidationError(f"Invalid zero curve point: {item!r}")

        if not parsed:
            raise BondValidationError("ZeroCurve requires at least one tenor/rate point")

        parsed.sort(key=lambda p: p.tenor)
        for i in range(1, len(parsed)):
            if parsed[i].tenor <= parsed[i - 1].tenor:
                raise BondValidationError(
                    f"ZeroCurve tenors must be strictly increasing, duplicate {parsed[i].tenor}"
                )

        comp = compounding.strip().lower()
        comp_freq_map = {
            "continuous": 0,
            "annual": 1,
            "semi-annual": 2,
            "semiannual": 2,
            "quarterly": 4,
            "monthly": 12,
        }
        if comp not in comp_freq_map:
            raise BondValidationError(f"Unknown zero curve compounding: {compounding!r}")

        self.points: tuple[ZeroCurvePoint, ...] = tuple(parsed)
        self.compounding: str = comp
        self._freq: int = comp_freq_map[comp]

    def zero_rate(self, tenor: Decimal) -> Decimal:
        """Linearly interpolate the zero rate at ``tenor`` with flat boundary extrapolation."""
        t = _to_decimal(tenor, "tenor")
        if t < Decimal("0"):
            raise BondValidationError(f"Tenor must be >= 0, got {t}")
        if t <= self.points[0].tenor:
            return self.points[0].rate
        if t >= self.points[-1].tenor:
            return self.points[-1].rate

        with localcontext() as ctx:
            ctx.prec = DECIMAL_PRECISION
            for i in range(len(self.points) - 1):
                p0, p1 = self.points[i], self.points[i + 1]
                if p0.tenor <= t <= p1.tenor:
                    weight = (t - p0.tenor) / (p1.tenor - p0.tenor)
                    return p0.rate + (p1.rate - p0.rate) * weight
        return self.points[-1].rate

    def discount_factor(self, tenor: Decimal) -> Decimal:
        """Compute the discount factor DF(t) at ``tenor`` in years."""
        t = _to_decimal(tenor, "tenor")
        if t == Decimal("0"):
            return Decimal("1")
        r = self.zero_rate(t)
        with localcontext() as ctx:
            ctx.prec = DECIMAL_PRECISION
            if self._freq == 0:
                return (-r * t).exp()
            f = Decimal(self._freq)
            base = Decimal("1") + r / f
            if base <= Decimal("0"):
                raise BondValidationError(f"Invalid zero rate {r} for compounding frequency {self._freq}")
            return base ** (-(f * t))


@dataclass(frozen=True)
class PricingVectors:
    """Internal aligned cash-flow and period-exponent representation for a (bond, settlement) pair."""

    settlement: date
    future_flows: tuple[CashFlow, ...]
    cash_flows: tuple[Decimal, ...]
    ft_exponents: tuple[Decimal, ...]
    years_to_payment: tuple[Decimal, ...]
    accrued_raw: Decimal
    is_single_period: bool


def build_pricing_vectors(
    bond: BondTermSheet,
    settlement: date | str,
    schedule: Schedule | None = None,
) -> PricingVectors:
    """Project remaining cash flows and street-convention compounding periods from ``settlement``."""
    settle = validate_settlement(bond, settlement)
    sched = schedule if schedule is not None else generate_schedule(bond)
    future = sched.future_cash_flows(settle)
    if not future:
        raise BondValidationError(f"No future cash flows remain after settlement {settle}")

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        freq_dec = Decimal(bond.frequency)

        if bond.is_zero_coupon:
            cf = future[0]
            t = year_fraction(settle, cf.payment_date, bond.day_count)
            return PricingVectors(
                settlement=settle,
                future_flows=future,
                cash_flows=(cf.total,),
                ft_exponents=(freq_dec * t,),
                years_to_payment=(t,),
                accrued_raw=Decimal("0"),
                is_single_period=True,
            )

        first_cf = future[0]
        prev_cf: CashFlow | None = None
        for item in sched.cash_flows:
            if item.payment_date <= settle:
                prev_cf = item
            else:
                break

        on_coupon_date = prev_cf is not None and settle == prev_cf.payment_date
        on_issue_date = settle == bond.issue_date

        if on_coupon_date or on_issue_date:
            accrued_raw = Decimal("0")
            if first_cf.is_stub:
                remain_yf = year_fraction(settle, first_cf.accrual_end, bond.day_count)
                w = freq_dec * remain_yf
            else:
                w = Decimal("1")
        else:
            acc_start = first_cf.accrual_start
            acc_end = first_cf.accrual_end
            eff_settle = min(max(settle, acc_start), acc_end)
            period_yf = year_fraction(acc_start, acc_end, bond.day_count)
            accrued_yf = year_fraction(acc_start, eff_settle, bond.day_count)
            remain_yf = year_fraction(eff_settle, acc_end, bond.day_count)
            accrued_raw = (
                first_cf.coupon * (accrued_yf / period_yf)
                if period_yf > Decimal("0")
                else Decimal("0")
            )
            if first_cf.is_stub:
                w = freq_dec * remain_yf
            else:
                w = remain_yf / period_yf if period_yf > Decimal("0") else Decimal("0")

        cf_amounts: list[Decimal] = []
        ft_exponents: list[Decimal] = []
        years: list[Decimal] = []

        cum_periods = w
        for idx, cf in enumerate(future):
            if idx > 0:
                if cf.is_stub:
                    cum_periods += freq_dec * year_fraction(
                        cf.accrual_start, cf.accrual_end, bond.day_count
                    )
                else:
                    cum_periods += Decimal("1")
            cf_amounts.append(cf.total)
            ft_exponents.append(cum_periods)
            years.append(cum_periods / freq_dec)

        return PricingVectors(
            settlement=settle,
            future_flows=future,
            cash_flows=tuple(cf_amounts),
            ft_exponents=tuple(ft_exponents),
            years_to_payment=tuple(years),
            accrued_raw=accrued_raw,
            is_single_period=(len(future) == 1),
        )


def accrued_interest(
    bond: BondTermSheet,
    settlement: date | str,
    schedule: Schedule | None = None,
) -> Decimal:
    """Compute accrued interest in ``Decimal`` rounded to ``OUTPUT_QUANT`` with ROUND_HALF_UP."""
    vectors = build_pricing_vectors(bond, settlement, schedule=schedule)
    return round_output(vectors.accrued_raw)


def _pv_and_deriv(
    vectors: PricingVectors,
    frequency: int,
    ytm: Decimal,
    simple_yield_last_period: bool,
) -> tuple[Decimal, Decimal]:
    """Evaluate dirty price and d(dirty_price)/dy at ``ytm`` in high-precision Decimal."""
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        freq_dec = Decimal(frequency)

        if simple_yield_last_period and vectors.is_single_period:
            t = vectors.years_to_payment[0]
            denom = Decimal("1") + ytm * t
            if denom <= Decimal("0"):
                raise BondValidationError(
                    f"Yield {ytm} causes non-positive simple-yield discount factor (1 + y*t = {denom})"
                )
            cf = vectors.cash_flows[0]
            pv = cf / denom
            dpv = -(t * cf) / (denom * denom)
            return pv, dpv

        base = Decimal("1") + ytm / freq_dec
        if base <= Decimal("0"):
            raise BondValidationError(
                f"Yield {ytm} must be > -{frequency} so (1 + y/f) > 0"
            )

        pv = Decimal("0")
        dpv = Decimal("0")
        ln_base = base.ln()
        for cf, ft, t in zip(vectors.cash_flows, vectors.ft_exponents, vectors.years_to_payment):
            df = (-ft * ln_base).exp()
            pv += cf * df
            dpv -= t * cf * df / base
        return pv, dpv


def price_from_yield(
    bond: BondTermSheet,
    settlement: date | str,
    ytm: Decimal | float | str,
    simple_yield_last_period: bool = False,
    schedule: Schedule | None = None,
) -> PriceResult:
    """Compute clean price, dirty price, and accrued interest from ``ytm``."""
    y = _to_decimal(ytm, "ytm")
    vectors = build_pricing_vectors(bond, settlement, schedule=schedule)
    dirty_raw, _ = _pv_and_deriv(vectors, bond.frequency, y, simple_yield_last_period)

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        dirty_q = round_output(dirty_raw)
        accrued_q = round_output(vectors.accrued_raw)
        clean_q = round_output(dirty_q - accrued_q)

    return PriceResult(
        clean_price=clean_q,
        dirty_price=dirty_q,
        accrued_interest=accrued_q,
        ytm=round_output(y),
    )


def price_from_curve(
    bond: BondTermSheet,
    settlement: date | str,
    curve: ZeroCurve,
    schedule: Schedule | None = None,
) -> PriceResult:
    """Price ``bond`` by discounting each future cash flow on a ``ZeroCurve``."""
    vectors = build_pricing_vectors(bond, settlement, schedule=schedule)
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        dirty_raw = Decimal("0")
        for cf_flow, cf_amt in zip(vectors.future_flows, vectors.cash_flows):
            t = year_fraction(vectors.settlement, cf_flow.payment_date, bond.day_count)
            dirty_raw += cf_amt * curve.discount_factor(t)

        dirty_q = round_output(dirty_raw)
        accrued_q = round_output(vectors.accrued_raw)
        clean_q = round_output(dirty_q - accrued_q)

    return PriceResult(
        clean_price=clean_q,
        dirty_price=dirty_q,
        accrued_interest=accrued_q,
        ytm=None,
    )


def _brent_solve(
    fn,
    a: Decimal,
    b: Decimal,
    fa: Decimal,
    fb: Decimal,
    tol_x: Decimal,
    tol_f: Decimal,
    max_iter: int,
) -> Decimal:
    """Safeguarded Brent's root-finder on bracket [a, b] where fa and fb have opposite signs."""
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        c = a
        fc = fa
        d = b - a
        e = d

        for _ in range(max_iter):
            if (fb > 0 and fc > 0) or (fb < 0 and fc < 0):
                c = a
                fc = fa
                d = b - a
                e = d

            if abs(fc) < abs(fb):
                a, b, c = b, c, b
                fa, fb, fc = fb, fc, fb

            tol1 = Decimal("2") * Decimal("1e-26") * abs(b) + Decimal("0.5") * tol_x
            m = Decimal("0.5") * (c - b)

            if abs(m) <= tol1 or abs(fb) <= tol_f:
                return b

            if abs(e) >= tol1 and abs(fa) > abs(fb):
                s = fb / fa
                if a == c:
                    p = Decimal("2") * m * s
                    q = Decimal("1") - s
                else:
                    q = fa / fc
                    r = fb / fc
                    p = s * (Decimal("2") * m * q * (q - r) - (b - a) * (r - Decimal("1")))
                    q = (q - Decimal("1")) * (r - Decimal("1")) * (s - Decimal("1"))

                if p > 0:
                    q = -q
                else:
                    p = -p

                if (
                    q != 0
                    and Decimal("2") * p < min(Decimal("3") * m * q - abs(tol1 * q), abs(e * q))
                ):
                    e = d
                    d = p / q
                else:
                    d = m
                    e = m
            else:
                d = m
                e = m

            a = b
            fa = fb
            if abs(d) > tol1:
                b += d
            else:
                b += tol1 if m >= 0 else -tol1
            fb = fn(b)

        return b


def yield_from_price(
    bond: BondTermSheet,
    settlement: date | str,
    clean_price: Decimal | float | str,
    simple_yield_last_period: bool = False,
    tol: Decimal = Decimal("1e-12"),
    max_iter: int = 100,
    schedule: Schedule | None = None,
) -> Decimal:
    """Solve for yield-to-maturity from ``clean_price`` using safeguarded Newton + Brent fallback."""
    clean_dec = _to_decimal(clean_price, "clean_price")
    tol_dec = _to_decimal(tol, "tol")
    if tol_dec <= Decimal("0"):
        raise BondValidationError(f"tol must be > 0, got {tol_dec}")

    vectors = build_pricing_vectors(bond, settlement, schedule=schedule)
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        target_dirty = clean_dec + round_output(vectors.accrued_raw)
        if target_dirty <= Decimal("0"):
            raise BondValidationError(
                f"Target dirty price ({target_dirty}) must be > 0"
            )

        if simple_yield_last_period and vectors.is_single_period:
            t = vectors.years_to_payment[0]
            cf = vectors.cash_flows[0]
            y_exact = (cf / target_dirty - Decimal("1")) / t
            return round_output(y_exact)

        def residual(y_val: Decimal) -> Decimal:
            pv, _ = _pv_and_deriv(vectors, bond.frequency, y_val, simple_yield_last_period)
            return pv - target_dirty

        y_min = -Decimal(bond.frequency)
        lo = y_min * Decimal("0.99")
        hi = Decimal("1.0")

        f_lo = residual(lo)
        for _ in range(60):
            if f_lo >= Decimal("0"):
                break
            lo = y_min + (lo - y_min) * Decimal("0.1")
            f_lo = residual(lo)

        f_hi = residual(hi)
        for _ in range(60):
            if f_hi <= Decimal("0"):
                break
            hi = hi * Decimal("2") + Decimal("1")
            f_hi = residual(hi)

        if f_lo < Decimal("0") or f_hi > Decimal("0"):
            raise BondValidationError(
                f"Could not bracket yield for clean_price={clean_dec}"
            )

        if f_lo == Decimal("0"):
            return round_output(lo)
        if f_hi == Decimal("0"):
            return round_output(hi)

        # Safeguarded Newton-Raphson with bracket shrinkage; falls back to Brent on stall or out-of-bracket step
        a, b = lo, hi
        fa, fb = f_lo, f_hi
        guess = bond.coupon_rate
        if guess <= a or guess >= b:
            guess = (a + b) * Decimal("0.5")

        y = guess
        tol_x = min(tol_dec, Decimal("1e-13"))
        tol_f = min(tol_dec * Decimal("1e-2"), Decimal("1e-13"))
        prev_abs_f: Decimal | None = None
        slow_steps = 0

        for _ in range(min(30, max_iter)):
            pv, dpv = _pv_and_deriv(vectors, bond.frequency, y, simple_yield_last_period)
            fy = pv - target_dirty
            abs_fy = abs(fy)

            if abs_fy <= tol_f:
                return round_output(y)

            if fy > Decimal("0"):
                a, fa = y, fy
            else:
                b, fb = y, fy

            if (b - a) <= tol_x:
                return round_output((a + b) * Decimal("0.5"))

            if prev_abs_f is not None and abs_fy > prev_abs_f * Decimal("0.5"):
                slow_steps += 1
            else:
                slow_steps = 0
            prev_abs_f = abs_fy

            if dpv == Decimal("0") or slow_steps >= 3:
                root = _brent_solve(residual, a, b, fa, fb, tol_x, tol_f, max_iter)
                return round_output(root)

            y_next = y - fy / dpv
            if y_next <= a or y_next >= b:
                root = _brent_solve(residual, a, b, fa, fb, tol_x, tol_f, max_iter)
                return round_output(root)

            if abs(y_next - y) <= tol_x:
                return round_output(y_next)
            y = y_next

        root = _brent_solve(residual, a, b, fa, fb, tol_x, tol_f, max_iter)
        return round_output(root)
