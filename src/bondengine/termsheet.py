"""Bond term sheet dataclass and strict input validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable, Sequence

from .calendar import BusinessDayConvention, normalize_business_day_convention
from .daycount import DayCountConvention, normalize_day_count


class BondValidationError(ValueError):
    """Raised when a bond term sheet or pricing input fails validation."""


_FREQUENCY_MAP: dict[str, int] = {
    "ANNUAL": 1,
    "ANNUALLY": 1,
    "1": 1,
    "SEMI-ANNUAL": 2,
    "SEMIANNUAL": 2,
    "SEMI_ANNUAL": 2,
    "SEMI": 2,
    "2": 2,
    "QUARTERLY": 4,
    "4": 4,
    "MONTHLY": 12,
    "12": 12,
}

VALID_FREQUENCIES: frozenset[int] = frozenset({1, 2, 4, 12})


def normalize_frequency(frequency: int | str) -> int:
    """Normalize payment/compounding frequency to payments per year in {1, 2, 4, 12}."""
    if isinstance(frequency, bool):
        raise BondValidationError(f"Invalid frequency: {frequency!r}")
    if isinstance(frequency, int):
        if frequency in VALID_FREQUENCIES:
            return frequency
        raise BondValidationError(
            f"Invalid frequency {frequency!r}; expected one of {sorted(VALID_FREQUENCIES)}"
        )
    if isinstance(frequency, str):
        key = frequency.strip().upper()
        if key in _FREQUENCY_MAP:
            return _FREQUENCY_MAP[key]
    raise BondValidationError(
        f"Invalid frequency {frequency!r}; expected annual, semi-annual, quarterly, monthly, or 1/2/4/12"
    )


def _to_decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool):
        raise BondValidationError(f"{name} must be numeric, got bool")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, (int, str)):
        try:
            dec = Decimal(value)
        except Exception as exc:
            raise BondValidationError(f"Invalid decimal for {name}: {value!r}") from exc
    elif isinstance(value, float):
        try:
            dec = Decimal(str(value))
        except Exception as exc:
            raise BondValidationError(f"Invalid float for {name}: {value!r}") from exc
    else:
        raise BondValidationError(f"{name} must be numeric, got {type(value).__name__}")
    if not dec.is_finite():
        raise BondValidationError(f"{name} must be finite, got {value!r}")
    return dec


def _to_date(value: Any, name: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise BondValidationError(f"Invalid ISO date for {name}: {value!r}") from exc
    raise BondValidationError(f"{name} must be a date or ISO string, got {type(value).__name__}")


@dataclass(frozen=True)
class BondTermSheet:
    """Immutable, validated fixed-income bond term sheet."""

    issue_date: date
    maturity_date: date
    coupon_rate: Decimal
    frequency: int = 2
    day_count: str | DayCountConvention = DayCountConvention.THIRTY_360_US
    business_day_convention: str | BusinessDayConvention = BusinessDayConvention.UNADJUSTED
    face_value: Decimal = Decimal("100")
    redemption_value: Decimal | None = None
    first_coupon_date: date | None = None
    end_of_month: bool = False
    amortization_schedule: tuple[Decimal, ...] | tuple[tuple[date, Decimal], ...] | None = None
    holidays: frozenset[date] = field(default_factory=frozenset)
    bond_id: str = ""

    def __post_init__(self) -> None:
        issue = _to_date(self.issue_date, "issue_date")
        maturity = _to_date(self.maturity_date, "maturity_date")
        if maturity <= issue:
            raise BondValidationError(
                f"maturity_date ({maturity}) must be strictly after issue_date ({issue})"
            )

        coupon = _to_decimal(self.coupon_rate, "coupon_rate")
        if coupon < Decimal("0"):
            raise BondValidationError(f"coupon_rate must be >= 0, got {coupon}")

        freq = normalize_frequency(self.frequency)

        try:
            dc = normalize_day_count(self.day_count)
        except ValueError as exc:
            raise BondValidationError(str(exc)) from exc

        try:
            bdc = normalize_business_day_convention(self.business_day_convention)
        except ValueError as exc:
            raise BondValidationError(str(exc)) from exc

        face = _to_decimal(self.face_value, "face_value")
        if face <= Decimal("0"):
            raise BondValidationError(f"face_value must be > 0, got {face}")

        redemption = (
            face if self.redemption_value is None else _to_decimal(self.redemption_value, "redemption_value")
        )
        if redemption <= Decimal("0"):
            raise BondValidationError(f"redemption_value must be > 0, got {redemption}")

        first_cpn: date | None = None
        if self.first_coupon_date is not None:
            first_cpn = _to_date(self.first_coupon_date, "first_coupon_date")
            if first_cpn <= issue or first_cpn > maturity:
                raise BondValidationError(
                    f"first_coupon_date ({first_cpn}) must satisfy issue_date ({issue}) < first_coupon_date <= maturity_date ({maturity})"
                )

        if not isinstance(self.end_of_month, bool):
            raise BondValidationError("end_of_month must be a bool")

        norm_holidays = frozenset(_to_date(h, "holiday") for h in self.holidays)

        norm_amort: tuple[Decimal, ...] | tuple[tuple[date, Decimal], ...] | None = None
        if self.amortization_schedule is not None:
            items = list(self.amortization_schedule)
            if not items:
                raise BondValidationError("amortization_schedule cannot be empty when provided")
            if isinstance(items[0], (tuple, list)):
                pairs: list[tuple[date, Decimal]] = []
                total_principal = Decimal("0")
                seen_dates: set[date] = set()
                for entry in items:
                    if not isinstance(entry, (tuple, list)) or len(entry) != 2:
                        raise BondValidationError(
                            "Date-keyed amortization_schedule entries must be (date, amount) pairs"
                        )
                    d_val = _to_date(entry[0], "amortization_date")
                    amt = _to_decimal(entry[1], "amortization_amount")
                    if amt < Decimal("0"):
                        raise BondValidationError(f"Amortization amount must be >= 0, got {amt}")
                    if d_val <= issue or d_val > maturity:
                        raise BondValidationError(
                            f"Amortization date {d_val} must be in (issue_date, maturity_date]"
                        )
                    if d_val in seen_dates:
                        raise BondValidationError(f"Duplicate amortization date: {d_val}")
                    seen_dates.add(d_val)
                    total_principal += amt
                    pairs.append((d_val, amt))
                if total_principal != face:
                    raise BondValidationError(
                        f"Sum of amortization principal ({total_principal}) must equal face_value ({face})"
                    )
                pairs.sort(key=lambda x: x[0])
                norm_amort = tuple(pairs)
            else:
                amounts: list[Decimal] = []
                total_principal = Decimal("0")
                for raw_amt in items:
                    amt = _to_decimal(raw_amt, "amortization_amount")
                    if amt < Decimal("0"):
                        raise BondValidationError(f"Amortization amount must be >= 0, got {amt}")
                    total_principal += amt
                    amounts.append(amt)
                if total_principal != face:
                    raise BondValidationError(
                        f"Sum of amortization principal ({total_principal}) must equal face_value ({face})"
                    )
                norm_amort = tuple(amounts)

            if redemption != face:
                raise BondValidationError(
                    "redemption_value must equal face_value for amortizing bonds"
                )

        object.__setattr__(self, "issue_date", issue)
        object.__setattr__(self, "maturity_date", maturity)
        object.__setattr__(self, "coupon_rate", coupon)
        object.__setattr__(self, "frequency", freq)
        object.__setattr__(self, "day_count", dc)
        object.__setattr__(self, "business_day_convention", bdc)
        object.__setattr__(self, "face_value", face)
        object.__setattr__(self, "redemption_value", redemption)
        object.__setattr__(self, "first_coupon_date", first_cpn)
        object.__setattr__(self, "amortization_schedule", norm_amort)
        object.__setattr__(self, "holidays", norm_holidays)

    @property
    def is_zero_coupon(self) -> bool:
        return self.coupon_rate == Decimal("0") and self.amortization_schedule is None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BondTermSheet:
        """Construct and validate a ``BondTermSheet`` from a JSON-compatible dictionary."""
        if not isinstance(data, dict):
            raise BondValidationError("Term sheet payload must be a JSON object")
        amort_raw = data.get("amortization_schedule")
        amort: Any = None
        if amort_raw is not None:
            if not isinstance(amort_raw, Sequence) or isinstance(amort_raw, (str, bytes)):
                raise BondValidationError("amortization_schedule must be a list")
            if amort_raw and isinstance(amort_raw[0], dict):
                amort = [(item["date"], item["principal"]) for item in amort_raw]
            elif amort_raw and isinstance(amort_raw[0], (list, tuple)):
                amort = [tuple(item) for item in amort_raw]
            else:
                amort = list(amort_raw)

        holidays_raw: Iterable[Any] = data.get("holidays", ())
        return cls(
            issue_date=data["issue_date"],
            maturity_date=data["maturity_date"],
            coupon_rate=data["coupon_rate"],
            frequency=data.get("frequency", 2),
            day_count=data.get("day_count", "30/360 US"),
            business_day_convention=data.get("business_day_convention", "Unadjusted"),
            face_value=data.get("face_value", "100"),
            redemption_value=data.get("redemption_value"),
            first_coupon_date=data.get("first_coupon_date"),
            end_of_month=bool(data.get("end_of_month", False)),
            amortization_schedule=amort,
            holidays=frozenset(_to_date(h, "holiday") for h in holidays_raw),
            bond_id=str(data.get("bond_id", "")),
        )


def validate_settlement(bond: BondTermSheet, settlement: date | str) -> date:
    """Validate settlement date against bond issue and maturity dates."""
    settle = _to_date(settlement, "settlement")
    if settle < bond.issue_date:
        raise BondValidationError(
            f"settlement ({settle}) cannot precede issue_date ({bond.issue_date})"
        )
    if settle >= bond.maturity_date:
        raise BondValidationError(
            f"maturity_date ({bond.maturity_date}) must be strictly after settlement ({settle})"
        )
    return settle
