from datetime import date
from decimal import Decimal

import pytest

from bondengine.calendar import (
    BusinessDayConvention,
    add_months,
    adjust_date,
    is_business_day,
    is_end_of_month,
)
from bondengine.daycount import DayCountConvention, year_fraction


class TestDayCount:
    def test_30_360_us_textbook_and_feb_eom(self):
        # Feb end-of-month leap vs non-leap
        assert year_fraction(date(2023, 2, 28), date(2024, 2, 29), "30/360 US") == Decimal("1")
        assert year_fraction(date(2024, 2, 29), date(2024, 3, 31), "30/360 US") == Decimal("30") / Decimal("360")
        assert year_fraction(date(2023, 2, 28), date(2023, 3, 1), "30/360 US") == Decimal("1") / Decimal("360")
        # 31st-day rules
        assert year_fraction(date(2023, 1, 31), date(2023, 3, 31), "30/360 US") == Decimal("60") / Decimal("360")
        assert year_fraction(date(2023, 1, 30), date(2023, 3, 31), "30/360 US") == Decimal("60") / Decimal("360")
        assert year_fraction(date(2023, 1, 29), date(2023, 3, 31), "30/360 US") == Decimal("62") / Decimal("360")
        assert year_fraction(date(2023, 1, 31), date(2023, 2, 28), "30/360 US") == Decimal("28") / Decimal("360")

    def test_30e_360_rules(self):
        # 30E/360 treats D1=31->30 and D2=31->30 unconditionally, no Feb EOM adjustment
        assert year_fraction(date(2023, 1, 31), date(2023, 3, 31), "30E/360") == Decimal("60") / Decimal("360")
        assert year_fraction(date(2023, 1, 29), date(2023, 3, 31), "30E/360") == Decimal("61") / Decimal("360")
        assert year_fraction(date(2023, 2, 28), date(2024, 2, 29), "30E/360") == Decimal("361") / Decimal("360")

    def test_act_360_and_act_365f(self):
        d1 = date(2024, 1, 1)
        d2 = date(2024, 7, 1)  # 182 days in leap year 2024
        assert year_fraction(d1, d2, "ACT/360") == Decimal("182") / Decimal("360")
        assert year_fraction(d1, d2, "ACT/365F") == Decimal("182") / Decimal("365")

    def test_act_act_isda_across_leap_year(self):
        # Full non-leap year 2023
        assert year_fraction(date(2023, 1, 1), date(2024, 1, 1), "ACT/ACT (ISDA)") == Decimal("1")
        # Full leap year 2024
        assert year_fraction(date(2024, 1, 1), date(2025, 1, 1), "ACT/ACT (ISDA)") == Decimal("1")
        # Spanning 2023 (non-leap) and 2024 (leap): 184 days in 2023 + 182 days in 2024
        expected = Decimal("184") / Decimal("365") + Decimal("182") / Decimal("366")
        actual = year_fraction(date(2023, 7, 1), date(2024, 7, 1), DayCountConvention.ACT_ACT_ISDA)
        assert abs(actual - expected) < Decimal("1e-26")

    def test_same_date_and_invalid_order(self):
        d = date(2025, 5, 15)
        for conv in DayCountConvention:
            assert year_fraction(d, d, conv) == Decimal("0")
            with pytest.raises(ValueError):
                year_fraction(date(2025, 5, 16), d, conv)

    def test_unknown_daycount_rejected(self):
        with pytest.raises(ValueError):
            year_fraction(date(2025, 1, 1), date(2025, 6, 1), "ACT/999")


class TestCalendar:
    def test_weekend_and_holiday_rolls(self):
        # 2025-05-31 is Saturday, 2025-06-01 is Sunday, 2025-06-02 is Monday
        sat = date(2025, 5, 31)
        assert not is_business_day(sat)
        assert adjust_date(sat, "Unadjusted") == sat
        assert adjust_date(sat, "Following") == date(2025, 6, 2)
        assert adjust_date(sat, "Preceding") == date(2025, 5, 30)
        # Modified Following crosses from May into June -> rolls back to May 30
        assert adjust_date(sat, "Modified Following") == date(2025, 5, 30)

        # Mid-month Saturday 2025-05-10 -> Mod Following goes to Monday 2025-05-12
        mid_sat = date(2025, 5, 10)
        assert adjust_date(mid_sat, BusinessDayConvention.MODIFIED_FOLLOWING) == date(2025, 5, 12)

        # Custom holiday on Monday 2025-05-12 pushes Following to Tuesday 2025-05-13
        holidays = {date(2025, 5, 12)}
        assert adjust_date(mid_sat, "Following", holidays=holidays) == date(2025, 5, 13)

    def test_end_of_month_stepping(self):
        assert is_end_of_month(date(2024, 2, 29))
        assert not is_end_of_month(date(2024, 2, 28))
        assert add_months(date(2024, 2, 29), 6, end_of_month=True) == date(2024, 8, 31)
        assert add_months(date(2023, 2, 28), 6, end_of_month=True) == date(2023, 8, 31)
        assert add_months(date(2024, 8, 31), -6, end_of_month=True) == date(2024, 2, 29)
        assert add_months(date(2023, 2, 28), 6, end_of_month=False) == date(2023, 8, 28)

    def test_unknown_business_day_convention_rejected(self):
        with pytest.raises(ValueError):
            adjust_date(date(2025, 1, 1), "NextTuesday")
