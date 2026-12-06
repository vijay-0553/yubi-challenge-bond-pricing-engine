"""Business-day calendars, date adjustment conventions, and end-of-month date stepping."""

from __future__ import annotations

import calendar as py_calendar
from datetime import date, datetime, timedelta
from enum import Enum
from typing import AbstractSet

from dateutil.relativedelta import relativedelta


class BusinessDayConvention(str, Enum):
    """Supported business-day date roll conventions."""

    FOLLOWING = "Following"
    MODIFIED_FOLLOWING = "Modified Following"
    PRECEDING = "Preceding"
    UNADJUSTED = "Unadjusted"


_BDC_ALIASES: dict[str, BusinessDayConvention] = {
    "FOLLOWING": BusinessDayConvention.FOLLOWING,
    "MODIFIED FOLLOWING": BusinessDayConvention.MODIFIED_FOLLOWING,
    "MODIFIED_FOLLOWING": BusinessDayConvention.MODIFIED_FOLLOWING,
    "MODFOLLOWING": BusinessDayConvention.MODIFIED_FOLLOWING,
    "MOD FOLLOWING": BusinessDayConvention.MODIFIED_FOLLOWING,
    "PRECEDING": BusinessDayConvention.PRECEDING,
    "UNADJUSTED": BusinessDayConvention.UNADJUSTED,
}

_MAX_ROLL_DAYS = 3660


def normalize_business_day_convention(
    convention: str | BusinessDayConvention,
) -> BusinessDayConvention:
    """Normalize a business-day convention string or enum, raising ValueError if unknown."""
    if isinstance(convention, BusinessDayConvention):
        return convention
    if not isinstance(convention, str):
        raise ValueError(f"Unknown business-day convention: {convention!r}")
    key = " ".join(convention.strip().upper().replace("_", " ").split())
    if key not in _BDC_ALIASES:
        raise ValueError(f"Unknown business-day convention: {convention!r}")
    return _BDC_ALIASES[key]


def _coerce_date(value: date) -> date:
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, date):
        raise TypeError(f"Expected datetime.date, got {type(value).__name__}")
    return value


def is_business_day(
    d: date,
    holidays: AbstractSet[date] | None = None,
) -> bool:
    """Return True if ``d`` is a weekday and not in ``holidays``."""
    target = _coerce_date(d)
    if target.weekday() >= 5:
        return False
    if holidays and target in holidays:
        return False
    return True


def _step_to_business_day(
    d: date,
    direction: int,
    holidays: AbstractSet[date] | None = None,
) -> date:
    cur = d
    for _ in range(_MAX_ROLL_DAYS):
        if is_business_day(cur, holidays):
            return cur
        cur += timedelta(days=direction)
    raise ValueError(f"No business day found within {_MAX_ROLL_DAYS} days of {d}")


def adjust_date(
    d: date,
    convention: str | BusinessDayConvention,
    holidays: AbstractSet[date] | None = None,
) -> date:
    """Adjust ``d`` to a business day according to ``convention`` and ``holidays``."""
    target = _coerce_date(d)
    conv = normalize_business_day_convention(convention)

    if conv is BusinessDayConvention.UNADJUSTED:
        return target
    if is_business_day(target, holidays):
        return target
    if conv is BusinessDayConvention.FOLLOWING:
        return _step_to_business_day(target, 1, holidays)
    if conv is BusinessDayConvention.PRECEDING:
        return _step_to_business_day(target, -1, holidays)
    if conv is BusinessDayConvention.MODIFIED_FOLLOWING:
        candidate = _step_to_business_day(target, 1, holidays)
        if candidate.month != target.month:
            return _step_to_business_day(target, -1, holidays)
        return candidate

    raise ValueError(f"Unhandled business-day convention: {conv}")


def last_day_of_month(year: int, month: int) -> int:
    """Return the last calendar day number (28-31) for the given year and month."""
    return py_calendar.monthrange(year, month)[1]


def is_end_of_month(d: date) -> bool:
    """Return True if ``d`` is the final calendar day of its month."""
    target = _coerce_date(d)
    return target.day == last_day_of_month(target.year, target.month)


def add_months(d: date, months: int, end_of_month: bool = False) -> date:
    """Shift ``d`` by ``months`` calendar months, preserving EOM if enabled."""
    target = _coerce_date(d)
    shifted = target + relativedelta(months=months)
    if end_of_month and is_end_of_month(target):
        return date(shifted.year, shifted.month, last_day_of_month(shifted.year, shifted.month))
    return shifted
