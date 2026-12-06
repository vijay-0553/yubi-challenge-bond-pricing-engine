"""Cash-flow schedule generation for zero-coupon, bullet, stub, and amortizing bonds."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from .calendar import add_months, adjust_date
from .daycount import DECIMAL_PRECISION, year_fraction
from .termsheet import BondTermSheet, BondValidationError, validate_settlement


@dataclass(frozen=True)
class CashFlow:
    """Single scheduled cash flow for a bond."""

    period_index: int
    accrual_start: date
    accrual_end: date
    payment_date: date
    outstanding_principal: Decimal
    coupon: Decimal
    principal: Decimal
    redemption_premium: Decimal
    total: Decimal
    is_stub: bool


@dataclass(frozen=True)
class Schedule:
    """Complete cash-flow schedule from issue date to maturity."""

    bond: BondTermSheet
    cash_flows: tuple[CashFlow, ...]

    def future_cash_flows(self, settlement: date) -> tuple[CashFlow, ...]:
        """Return strictly future cash flows with ``payment_date > settlement``."""
        settle = validate_settlement(self.bond, settlement)
        return tuple(cf for cf in self.cash_flows if cf.payment_date > settle)

    @property
    def total_principal(self) -> Decimal:
        return sum((cf.principal for cf in self.cash_flows), Decimal("0"))


def _generate_unadjusted_boundaries(bond: BondTermSheet) -> list[date]:
    period_months = 12 // bond.frequency
    anchor = bond.first_coupon_date if bond.first_coupon_date is not None else bond.issue_date

    dates_desc: list[date] = [bond.maturity_date]
    k = 1
    while True:
        candidate = add_months(
            bond.maturity_date,
            -k * period_months,
            end_of_month=bond.end_of_month,
        )
        if candidate <= anchor:
            break
        dates_desc.append(candidate)
        k += 1

    if bond.first_coupon_date is not None:
        dates_desc.append(bond.first_coupon_date)
    dates_desc.append(bond.issue_date)
    dates_desc.reverse()
    return dates_desc


def generate_schedule(bond: BondTermSheet) -> Schedule:
    """Generate a validated, strictly increasing cash-flow schedule for ``bond``."""
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION

        if bond.is_zero_coupon:
            pay_date = adjust_date(
                bond.maturity_date,
                bond.business_day_convention,
                bond.holidays,
            )
            if pay_date <= bond.issue_date:
                raise BondValidationError(
                    f"Adjusted maturity payment date {pay_date} must be after issue_date {bond.issue_date}"
                )
            assert bond.redemption_value is not None
            premium = bond.redemption_value - bond.face_value
            cf = CashFlow(
                period_index=1,
                accrual_start=bond.issue_date,
                accrual_end=bond.maturity_date,
                payment_date=pay_date,
                outstanding_principal=bond.face_value,
                coupon=Decimal("0"),
                principal=bond.face_value,
                redemption_premium=premium,
                total=bond.redemption_value,
                is_stub=False,
            )
            return Schedule(bond=bond, cash_flows=(cf,))

        boundaries = _generate_unadjusted_boundaries(bond)
        num_periods = len(boundaries) - 1
        period_months = 12 // bond.frequency

        payment_dates: list[date] = []
        prev_pay = bond.issue_date
        for idx in range(num_periods):
            acc_end = boundaries[idx + 1]
            pay_date = adjust_date(acc_end, bond.business_day_convention, bond.holidays)
            if pay_date <= prev_pay:
                raise BondValidationError(
                    f"Non-increasing payment dates after adjustment: {pay_date} <= {prev_pay}"
                )
            payment_dates.append(pay_date)
            prev_pay = pay_date

        principals: list[Decimal]
        if bond.amortization_schedule is None:
            principals = [Decimal("0")] * (num_periods - 1) + [bond.face_value]
        elif isinstance(bond.amortization_schedule[0], tuple):
            amort_pairs: tuple[tuple[date, Decimal], ...] = bond.amortization_schedule  # type: ignore[assignment]
            unadj_map = {boundaries[i + 1]: i for i in range(num_periods)}
            pay_map = {payment_dates[i]: i for i in range(num_periods)}
            principals = [Decimal("0")] * num_periods
            for d_val, amt in amort_pairs:
                if d_val in unadj_map:
                    principals[unadj_map[d_val]] += amt
                elif d_val in pay_map:
                    principals[pay_map[d_val]] += amt
                else:
                    raise BondValidationError(
                        f"Amortization date {d_val} does not match any scheduled coupon date"
                    )
        else:
            amort_list: tuple[Decimal, ...] = bond.amortization_schedule  # type: ignore[assignment]
            if len(amort_list) != num_periods:
                raise BondValidationError(
                    f"amortization_schedule length ({len(amort_list)}) must match number of coupon periods ({num_periods})"
                )
            principals = list(amort_list)

        cash_flows: list[CashFlow] = []
        outstanding = bond.face_value
        assert bond.redemption_value is not None

        for i in range(num_periods):
            acc_start = boundaries[i]
            acc_end = boundaries[i + 1]
            pay_date = payment_dates[i]

            expected_start = add_months(
                acc_end,
                -period_months,
                end_of_month=bond.end_of_month,
            )
            is_stub = acc_start != expected_start

            if is_stub:
                factor = year_fraction(acc_start, acc_end, bond.day_count)
            else:
                factor = Decimal("1") / Decimal(bond.frequency)

            coupon = outstanding * bond.coupon_rate * factor
            principal_repay = principals[i]
            premium = (
                bond.redemption_value - bond.face_value
                if i == num_periods - 1
                else Decimal("0")
            )
            total = coupon + principal_repay + premium

            cash_flows.append(
                CashFlow(
                    period_index=i + 1,
                    accrual_start=acc_start,
                    accrual_end=acc_end,
                    payment_date=pay_date,
                    outstanding_principal=outstanding,
                    coupon=coupon,
                    principal=principal_repay,
                    redemption_premium=premium,
                    total=total,
                    is_stub=is_stub,
                )
            )
            outstanding -= principal_repay

        if outstanding != Decimal("0"):
            raise BondValidationError(
                f"Remaining principal after maturity is {outstanding}, expected 0"
            )

        return Schedule(bond=bond, cash_flows=tuple(cash_flows))
