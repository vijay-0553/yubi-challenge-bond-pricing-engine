"""Day-count convention calculations using exact Decimal arithmetic."""

from __future__ import annotations

import calendar as py_calendar
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from enum import Enum

DECIMAL_PRECISION = 28


class DayCountConvention(str, Enum):
    """Supported fixed-income day-count conventions."""

    THIRTY_360_US = "30/360 US"
    THIRTY_E_360 = "30E/360"
    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    ACT_ACT_ISDA = "ACT/ACT (ISDA)"


_CONVENTION_ALIASES: dict[str, DayCountConvention] = {
    "30/360": DayCountConvention.THIRTY_360_US,
    "30/360 US": DayCountConvention.THIRTY_360_US,
    "30U/360": DayCountConvention.THIRTY_360_US,
    "BOND_BASIS": DayCountConvention.THIRTY_360_US,
    "BOND BASIS": DayCountConvention.THIRTY_360_US,
    "30/360 BOND BASIS": DayCountConvention.THIRTY_360_US,
    "30/360 US (BOND BASIS)": DayCountConvention.THIRTY_360_US,
    "30E/360": DayCountConvention.THIRTY_E_360,
    "30E/360 EUROBOND": DayCountConvention.THIRTY_E_360,
    "EUROBOND": DayCountConvention.THIRTY_E_360,
    "ACT/360": DayCountConvention.ACT_360,
    "ACTUAL/360": DayCountConvention.ACT_360,
    "ACT/365F": DayCountConvention.ACT_365F,
    "ACT/365": DayCountConvention.ACT_365F,
    "ACTUAL/365F": DayCountConvention.ACT_365F,
    "ACTUAL/365 FIXED": DayCountConvention.ACT_365F,
    "ACT/ACT": DayCountConvention.ACT_ACT_ISDA,
    "ACT/ACT (ISDA)": DayCountConvention.ACT_ACT_ISDA,
    "ACT/ACT ISDA": DayCountConvention.ACT_ACT_ISDA,
    "ACTUAL/ACTUAL": DayCountConvention.ACT_ACT_ISDA,
    "ACTUAL/ACTUAL ISDA": DayCountConvention.ACT_ACT_ISDA,
    "ACTUAL/ACTUAL (ISDA)": DayCountConvention.ACT_ACT_ISDA,
}


def normalize_day_count(convention: str | DayCountConvention) -> DayCountConvention:
    """Normalize a day-count convention string or enum, raising ValueError if unknown."""
    if isinstance(convention, DayCountConvention):
        return convention
    if not isinstance(convention, str):
        raise ValueError(f"Unknown day-count convention: {convention!r}")
    key = " ".join(convention.strip().upper().split())
    if key not in _CONVENTION_ALIASES:
        raise ValueError(f"Unknown day-count convention: {convention!r}")
    return _CONVENTION_ALIASES[key]


def _coerce_date(value: date) -> date:
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, date):
        raise TypeError(f"Expected datetime.date, got {type(value).__name__}")
    return value


def _is_last_day_of_feb(d: date) -> bool:
    return d.month == 2 and (d + timedelta(days=1)).month == 3


def _year_fraction_30_360_us(start: date, end: date) -> Decimal:
    d1 = start.day
    d2 = end.day
    if _is_last_day_of_feb(start) and _is_last_day_of_feb(end):
        d2 = 30
    if _is_last_day_of_feb(start):
        d1 = 30
    if d2 == 31 and d1 in (30, 31):
        d2 = 30
    if d1 == 31:
        d1 = 30
    days = 360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        return Decimal(days) / Decimal(360)


def _year_fraction_30e_360(start: date, end: date) -> Decimal:
    d1 = 30 if start.day == 31 else start.day
    d2 = 30 if end.day == 31 else end.day
    days = 360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        return Decimal(days) / Decimal(360)


def _year_fraction_act_act_isda(start: date, end: date) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        total = Decimal("0")
        for year in range(start.year, end.year + 1):
            year_start = date(year, 1, 1)
            year_end = date(year + 1, 1, 1)
            seg_start = max(start, year_start)
            seg_end = min(end, year_end)
            if seg_end > seg_start:
                days_in_year = 366 if py_calendar.isleap(year) else 365
                total += Decimal((seg_end - seg_start).days) / Decimal(days_in_year)
        return total


def year_fraction(
    start: date,
    end: date,
    convention: str | DayCountConvention,
) -> Decimal:
    """Compute the year fraction between ``start`` and ``end`` under ``convention``.

    Pure function returning a high-precision ``Decimal`` (28 significant digits).
    """
    start_d = _coerce_date(start)
    end_d = _coerce_date(end)
    conv = normalize_day_count(convention)

    if end_d < start_d:
        raise ValueError(f"end date {end_d} must be >= start date {start_d}")
    if end_d == start_d:
        return Decimal("0")

    if conv is DayCountConvention.THIRTY_360_US:
        return _year_fraction_30_360_us(start_d, end_d)
    if conv is DayCountConvention.THIRTY_E_360:
        return _year_fraction_30e_360(start_d, end_d)
    if conv is DayCountConvention.ACT_360:
        with localcontext() as ctx:
            ctx.prec = DECIMAL_PRECISION
            return Decimal((end_d - start_d).days) / Decimal(360)
    if conv is DayCountConvention.ACT_365F:
        with localcontext() as ctx:
            ctx.prec = DECIMAL_PRECISION
            return Decimal((end_d - start_d).days) / Decimal(365)
    if conv is DayCountConvention.ACT_ACT_ISDA:
        return _year_fraction_act_act_isda(start_d, end_d)

    raise ValueError(f"Unhandled day-count convention: {conv}")
