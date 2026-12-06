from datetime import date
from decimal import Decimal

import pytest

from bondengine.schedule import generate_schedule
from bondengine.termsheet import BondTermSheet, BondValidationError, validate_settlement


class TestTermSheetValidation:
    def test_rejects_invalid_inputs(self):
        # maturity <= issue
        with pytest.raises(BondValidationError):
            BondTermSheet(date(2025, 1, 1), date(2025, 1, 1), Decimal("0.05"))
        with pytest.raises(BondValidationError):
            BondTermSheet(date(2025, 6, 1), date(2025, 1, 1), Decimal("0.05"))

        # negative coupon rate
        with pytest.raises(BondValidationError):
            BondTermSheet(date(2025, 1, 1), date(2030, 1, 1), Decimal("-0.01"))

        # invalid day-count and business-day conventions
        with pytest.raises(BondValidationError):
            BondTermSheet(date(2025, 1, 1), date(2030, 1, 1), Decimal("0.05"), day_count="BOGUS")
        with pytest.raises(BondValidationError):
            BondTermSheet(
                date(2025, 1, 1),
                date(2030, 1, 1),
                Decimal("0.05"),
                business_day_convention="BOGUS",
            )

        # invalid frequencies (including bool)
        for bad_freq in (0, 3, 6, 24, "biweekly", True):
            with pytest.raises(BondValidationError):
                BondTermSheet(
                    date(2025, 1, 1),
                    date(2030, 1, 1),
                    Decimal("0.05"),
                    frequency=bad_freq,  # type: ignore[arg-type]
                )

        # negative / zero face or redemption
        with pytest.raises(BondValidationError):
            BondTermSheet(date(2025, 1, 1), date(2030, 1, 1), Decimal("0.05"), face_value=Decimal("0"))
        with pytest.raises(BondValidationError):
            BondTermSheet(
                date(2025, 1, 1),
                date(2030, 1, 1),
                Decimal("0.05"),
                redemption_value=Decimal("-10"),
            )

        # bad amortization sum
        with pytest.raises(BondValidationError):
            BondTermSheet(
                date(2025, 1, 1),
                date(2026, 1, 1),
                Decimal("0.05"),
                frequency=2,
                amortization_schedule=[Decimal("40"), Decimal("50")],
            )

    def test_rejects_maturity_le_settlement_and_settlement_lt_issue(self):
        bond = BondTermSheet(date(2025, 1, 1), date(2030, 1, 1), Decimal("0.05"))
        with pytest.raises(BondValidationError):
            validate_settlement(bond, date(2030, 1, 1))
        with pytest.raises(BondValidationError):
            validate_settlement(bond, date(2030, 1, 2))
        with pytest.raises(BondValidationError):
            validate_settlement(bond, date(2024, 12, 31))


class TestScheduleGeneration:
    def test_bullet_schedule_invariants(self):
        bond = BondTermSheet(
            issue_date=date(2025, 1, 15),
            maturity_date=date(2028, 1, 15),
            coupon_rate=Decimal("0.06"),
            frequency="semi-annual",
            day_count="30/360 US",
            face_value=Decimal("100"),
        )
        sched = generate_schedule(bond)
        assert len(sched.cash_flows) == 6
        assert sched.total_principal == bond.face_value
        dates = [cf.payment_date for cf in sched.cash_flows]
        assert all(dates[i] < dates[i + 1] for i in range(len(dates) - 1))

        # No cash flow on or before settlement
        settle = date(2026, 1, 15)
        future = sched.future_cash_flows(settle)
        assert all(cf.payment_date > settle for cf in future)
        assert len(future) == 4

    def test_short_and_long_first_stub(self):
        # Short first stub: 2 months (Apr 15 -> Jun 15)
        short_stub = BondTermSheet(
            issue_date=date(2025, 4, 15),
            first_coupon_date=date(2025, 6, 15),
            maturity_date=date(2027, 6, 15),
            coupon_rate=Decimal("0.06"),
            frequency=2,
            day_count="30/360 US",
        )
        s1 = generate_schedule(short_stub)
        assert s1.cash_flows[0].is_stub is True
        assert s1.cash_flows[0].coupon == Decimal("1")  # 100 * 0.06 * (2/12)
        assert s1.cash_flows[1].is_stub is False
        assert s1.cash_flows[1].coupon == Decimal("3")

        # Long first stub: 8 months (Apr 15 -> Dec 15)
        long_stub = BondTermSheet(
            issue_date=date(2025, 4, 15),
            first_coupon_date=date(2025, 12, 15),
            maturity_date=date(2027, 6, 15),
            coupon_rate=Decimal("0.06"),
            frequency=2,
            day_count="30/360 US",
        )
        s2 = generate_schedule(long_stub)
        assert s2.cash_flows[0].is_stub is True
        assert s2.cash_flows[0].coupon == Decimal("4")  # 100 * 0.06 * (8/12)
        assert s2.cash_flows[1].coupon == Decimal("3")

    def test_amortizing_and_zero_coupon_schedules(self):
        amort = BondTermSheet(
            issue_date=date(2025, 1, 1),
            maturity_date=date(2027, 1, 1),
            coupon_rate=Decimal("0.08"),
            frequency=2,
            amortization_schedule=[Decimal("25"), Decimal("25"), Decimal("25"), Decimal("25")],
        )
        sched = generate_schedule(amort)
        assert sched.total_principal == Decimal("100")
        coupons = [cf.coupon for cf in sched.cash_flows]
        assert coupons == [Decimal("4"), Decimal("3"), Decimal("2"), Decimal("1")]

        zero = BondTermSheet(
            issue_date=date(2025, 1, 1),
            maturity_date=date(2030, 1, 1),
            coupon_rate=Decimal("0"),
            frequency=2,
            face_value=Decimal("1000"),
        )
        z_sched = generate_schedule(zero)
        assert len(z_sched.cash_flows) == 1
        assert z_sched.cash_flows[0].coupon == Decimal("0")
        assert z_sched.total_principal == Decimal("1000")

    def test_eom_schedule_leap_year(self):
        bond = BondTermSheet(
            issue_date=date(2024, 2, 29),
            maturity_date=date(2026, 2, 28),
            coupon_rate=Decimal("0.05"),
            frequency=2,
            end_of_month=True,
        )
        sched = generate_schedule(bond)
        pay_dates = [cf.payment_date for cf in sched.cash_flows]
        assert pay_dates == [
            date(2024, 8, 31),
            date(2025, 2, 28),
            date(2025, 8, 31),
            date(2026, 2, 28),
        ]
        assert all(not cf.is_stub for cf in sched.cash_flows)
