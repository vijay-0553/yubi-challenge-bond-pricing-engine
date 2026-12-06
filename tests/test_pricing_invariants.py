import random
from datetime import date, timedelta
from decimal import Decimal

import pytest

from bondengine.calendar import BusinessDayConvention
from bondengine.daycount import DayCountConvention, year_fraction
from bondengine.pricing import (
    ZeroCurve,
    accrued_interest,
    price_from_curve,
    price_from_yield,
    yield_from_price,
)
from bondengine.schedule import generate_schedule
from bondengine.termsheet import BondTermSheet, BondValidationError


class TestPricingInvariants:
    @pytest.mark.parametrize("dc", list(DayCountConvention))
    @pytest.mark.parametrize("freq", [1, 2, 4, 12])
    def test_par_invariant_across_all_conventions_and_frequencies(self, dc, freq):
        coupon = Decimal("0.064")
        bond = BondTermSheet(
            issue_date=date(2024, 3, 15),
            maturity_date=date(2029, 3, 15),
            coupon_rate=coupon,
            frequency=freq,
            day_count=dc,
            face_value=Decimal("100"),
        )
        sched = generate_schedule(bond)
        # Check on issue date and on intermediate coupon dates
        for settle in [bond.issue_date, sched.cash_flows[0].payment_date, sched.cash_flows[-2].payment_date]:
            res = price_from_yield(bond, settle, coupon)
            assert res.accrued_interest == Decimal("0")
            assert abs(res.clean_price - Decimal("100")) < Decimal("1e-11")
            assert res.dirty_price == res.clean_price + res.accrued_interest

    @pytest.mark.parametrize("dc", list(DayCountConvention))
    @pytest.mark.parametrize("freq", [1, 2, 4])
    def test_zero_coupon_exact_formula(self, dc, freq):
        face = Decimal("1000")
        bond = BondTermSheet(
            issue_date=date(2024, 1, 10),
            maturity_date=date(2031, 7, 10),
            coupon_rate=Decimal("0"),
            frequency=freq,
            day_count=dc,
            face_value=face,
        )
        settle = date(2025, 5, 22)
        y = Decimal("0.0725")
        res = price_from_yield(bond, settle, y)
        t = year_fraction(settle, bond.maturity_date, dc)
        expected = face / ((Decimal("1") + y / Decimal(freq)) ** (Decimal(freq) * t))
        assert res.accrued_interest == Decimal("0")
        assert res.dirty_price == res.clean_price
        assert abs(res.clean_price - expected) < Decimal("1e-11")

    def test_monotonicity_negative_zero_and_high_yields(self):
        bond = BondTermSheet(
            issue_date=date(2023, 6, 15),
            maturity_date=date(2033, 6, 15),
            coupon_rate=Decimal("0.05"),
            frequency=2,
            day_count="30/360 US",
        )
        settle = date(2025, 8, 20)
        yields = [
            Decimal("-0.50"),
            Decimal("-0.05"),
            Decimal("0"),
            Decimal("0.05"),
            Decimal("0.20"),
            Decimal("1.50"),
            Decimal("5.00"),
        ]
        prices = [price_from_yield(bond, settle, y).clean_price for y in yields]
        assert all(prices[i] > prices[i + 1] for i in range(len(prices) - 1))

        # Zero yield: dirty price equals undiscounted sum of remaining cash flows
        sched = generate_schedule(bond)
        future_sum = sum((cf.total for cf in sched.future_cash_flows(settle)), Decimal("0"))
        assert abs(price_from_yield(bond, settle, Decimal("0")).dirty_price - future_sum) < Decimal("1e-11")

        # Round trip even at negative and extreme high yields
        for y in yields:
            px = price_from_yield(bond, settle, y)
            rt = yield_from_price(bond, settle, px.clean_price)
            assert abs(rt - y) < Decimal("1e-10")

    def test_edge_maturities_and_simple_yield_last_period(self):
        # Settlement one day before maturity
        bond = BondTermSheet(
            issue_date=date(2024, 1, 1),
            maturity_date=date(2025, 7, 1),
            coupon_rate=Decimal("0.06"),
            frequency=2,
            day_count="ACT/365F",
        )
        settle = date(2025, 6, 30)
        for simple_last in (False, True):
            y = Decimal("0.08")
            px = price_from_yield(bond, settle, y, simple_yield_last_period=simple_last)
            assert px.dirty_price == px.clean_price + px.accrued_interest
            rt = yield_from_price(bond, settle, px.clean_price, simple_yield_last_period=simple_last)
            assert abs(rt - y) < Decimal("1e-10")

        # Very short 14-day bond
        short_bond = BondTermSheet(
            issue_date=date(2025, 5, 1),
            maturity_date=date(2025, 5, 15),
            coupon_rate=Decimal("0.04"),
            frequency=4,
            day_count="ACT/360",
        )
        px_short = price_from_yield(short_bond, date(2025, 5, 5), Decimal("0.05"))
        rt_short = yield_from_price(short_bond, date(2025, 5, 5), px_short.clean_price)
        assert abs(rt_short - Decimal("0.05")) < Decimal("1e-10")

        # Very long 35-year bond
        long_bond = BondTermSheet(
            issue_date=date(2020, 1, 15),
            maturity_date=date(2055, 1, 15),
            coupon_rate=Decimal("0.045"),
            frequency=2,
            day_count="30/360 US",
        )
        px_long = price_from_yield(long_bond, date(2025, 3, 10), Decimal("0.052"))
        rt_long = yield_from_price(long_bond, date(2025, 3, 10), px_long.clean_price)
        assert abs(rt_long - Decimal("0.052")) < Decimal("1e-10")

    def test_zero_curve_pricing_and_flat_equivalence(self):
        bond = BondTermSheet(
            issue_date=date(2025, 1, 15),
            maturity_date=date(2028, 1, 15),
            coupon_rate=Decimal("0.05"),
            frequency=2,
            day_count="30/360 US",
        )
        # Flat annual curve matches annual compounding yield on issue date under 30/360
        ann_bond = BondTermSheet(
            issue_date=date(2025, 1, 15),
            maturity_date=date(2028, 1, 15),
            coupon_rate=Decimal("0.05"),
            frequency=1,
            day_count="30/360 US",
        )
        flat_curve = ZeroCurve(
            [(Decimal("0.5"), Decimal("0.06")), (Decimal("5.0"), Decimal("0.06"))],
            compounding="annual",
        )
        curve_px = price_from_curve(ann_bond, ann_bond.issue_date, flat_curve)
        yield_px = price_from_yield(ann_bond, ann_bond.issue_date, Decimal("0.06"))
        assert abs(curve_px.clean_price - yield_px.clean_price) < Decimal("1e-11")

        # Upward-sloping curve lowers price relative to short-end rate
        steep_curve = ZeroCurve(
            [(Decimal("1.0"), Decimal("0.04")), (Decimal("3.0"), Decimal("0.08"))],
            compounding="continuous",
        )
        flat_low = ZeroCurve([(Decimal("1.0"), Decimal("0.04"))], compounding="continuous")
        assert price_from_curve(bond, date(2025, 4, 1), steep_curve).clean_price < (
            price_from_curve(bond, date(2025, 4, 1), flat_low).clean_price
        )

    def test_rejects_invalid_yield_and_price_domains(self):
        bond = BondTermSheet(date(2025, 1, 1), date(2028, 1, 1), Decimal("0.05"), frequency=2)
        with pytest.raises(BondValidationError):
            price_from_yield(bond, date(2025, 6, 1), Decimal("-2.0"))  # 1 + y/f == 0
        with pytest.raises(BondValidationError):
            yield_from_price(bond, date(2025, 6, 1), Decimal("-50"))  # negative dirty price

    def test_seeded_random_1050_unseen_bonds_and_all_invariants(self):
        """Anti-overfitting property test: 1,050 randomized unseen bonds & settlements."""
        rng = random.Random(20260415)
        conventions = list(DayCountConvention)
        bdcs = list(BusinessDayConvention)
        freqs = [1, 2, 4, 12]

        for case_idx in range(1050):
            issue_year = rng.randint(2018, 2025)
            issue_month = rng.randint(1, 12)
            issue_day = rng.randint(1, 28)
            issue = date(issue_year, issue_month, issue_day)

            years = rng.randint(1, 20)
            freq = rng.choice(freqs)
            dc = rng.choice(conventions)
            bdc = rng.choice(bdcs)
            eom = rng.choice([False, True])
            if eom:
                # Pick EOM issue for some cases
                issue = date(issue_year, 1, 31) if issue_month == 1 else issue
            maturity = date(issue.year + years, issue.month, issue.day)

            is_zero = (case_idx % 10 == 0)
            coupon = Decimal("0") if is_zero else Decimal(str(round(rng.uniform(0.005, 0.12), 4)))
            face = Decimal(str(rng.choice([100, 1000])))

            # Include occasional short/long first stub or amortizing bond
            first_cpn = None
            if not is_zero and case_idx % 15 == 1 and years >= 2:
                candidate_cpn = issue + timedelta(days=rng.randint(35, 110))
                if candidate_cpn < maturity:
                    # Keep stub boundary >= 7 days from maturity/regular dates to avoid BDC collapse
                    if (maturity - candidate_cpn).days > 14 and candidate_cpn.day not in (28, 29, 30, 31):
                        first_cpn = candidate_cpn

            bond = BondTermSheet(
                issue_date=issue,
                maturity_date=maturity,
                coupon_rate=coupon,
                frequency=freq,
                day_count=dc,
                business_day_convention=bdc,
                face_value=face,
                first_coupon_date=first_cpn,
                end_of_month=eom,
                bond_id=f"RAND-{case_idx}",
            )

            # Occasionally attach a valid amortizing schedule matching generated period count
            if not is_zero and case_idx % 12 == 2:
                base_sched = generate_schedule(bond)
                n_cf = len(base_sched.cash_flows)
                if n_cf >= 2:
                    per_cf = face // Decimal(n_cf)
                    amort = [per_cf] * (n_cf - 1) + [face - per_cf * Decimal(n_cf - 1)]
                    bond = BondTermSheet(
                        issue_date=issue,
                        maturity_date=maturity,
                        coupon_rate=coupon,
                        frequency=freq,
                        day_count=dc,
                        business_day_convention=bdc,
                        face_value=face,
                        first_coupon_date=first_cpn,
                        end_of_month=eom,
                        amortization_schedule=amort,
                        bond_id=f"RAND-{case_idx}",
                    )

            sched = generate_schedule(bond)
            # Invariant: sum of principal == face
            assert sched.total_principal == face
            # Invariant: strictly increasing payment dates
            pay_dates = [cf.payment_date for cf in sched.cash_flows]
            assert all(pay_dates[i] < pay_dates[i + 1] for i in range(len(pay_dates) - 1))

            # Random settlement strictly in [issue, maturity - 1 day]
            span_days = (maturity - issue).days
            settle = issue + timedelta(days=rng.randint(0, max(0, span_days - 2)))
            future = sched.future_cash_flows(settle)
            if not future:
                continue
            assert all(cf.payment_date > settle for cf in future)

            y = Decimal(str(round(rng.uniform(-0.02, 0.25), 6)))
            px = price_from_yield(bond, settle, y)
            acc = accrued_interest(bond, settle)

            # Dirty = Clean + Accrued
            assert px.dirty_price == px.clean_price + px.accrued_interest
            assert px.accrued_interest == acc
            # 0 <= accrued <= next coupon
            assert Decimal("0") <= acc <= future[0].coupon + Decimal("1e-12")

            # Monotonicity on small +10bp bump
            px_up = price_from_yield(bond, settle, y + Decimal("0.001"))
            assert px_up.dirty_price < px.dirty_price

            # Round-trip YTM within 1e-10
            rt_y = yield_from_price(bond, settle, px.clean_price)
            assert abs(rt_y - y) < Decimal("1e-10"), (
                f"Case {case_idx} failed round-trip: y={y}, rt={rt_y}, bond={bond}, settle={settle}"
            )
