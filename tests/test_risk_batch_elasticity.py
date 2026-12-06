import json
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from bondengine.batch import price_batch, price_yield_grid
from bondengine.cli import main as cli_main
from bondengine.daycount import DayCountConvention
from bondengine.elasticity import (
    ElasticityError,
    arc_elasticity,
    estimate_elasticity,
    log_log_elasticity,
    suggest_price_adjustment,
)
from bondengine.pricing import price_from_yield
from bondengine.risk import compute_risk_metrics
from bondengine.termsheet import BondTermSheet


class TestRiskMetrics:
    @pytest.mark.parametrize("freq", [1, 2, 4, 12])
    def test_duration_convexity_dv01_against_finite_difference(self, freq):
        bond = BondTermSheet(
            issue_date=date(2022, 5, 15),
            maturity_date=date(2032, 5, 15),
            coupon_rate=Decimal("0.055"),
            frequency=freq,
            day_count="30/360 US",
        )
        settle = date(2025, 8, 10)
        y = Decimal("0.0625")
        risk = compute_risk_metrics(bond, settle, y)

        # Modified duration == Macaulay / (1 + y/f)
        expected_mod = risk.macaulay_duration / (Decimal("1") + y / Decimal(freq))
        assert abs(risk.modified_duration - expected_mod) < Decimal("1e-11")

        # Finite-difference checks
        h = Decimal("0.0001")  # 1 bp
        p0 = price_from_yield(bond, settle, y).dirty_price
        p_up = price_from_yield(bond, settle, y + h).dirty_price
        p_dn = price_from_yield(bond, settle, y - h).dirty_price

        fd_dv01 = (p_dn - p_up) / Decimal("2")
        assert abs(risk.dv01 - fd_dv01) < Decimal("1e-6")

        fd_mod_dur = (p_dn - p_up) / (Decimal("2") * h * p0)
        assert abs(risk.modified_duration - fd_mod_dur) < Decimal("1e-5")

        fd_conv = (p_dn - Decimal("2") * p0 + p_up) / (h * h * p0)
        assert abs(risk.convexity - fd_conv) < Decimal("1e-3")

        # Taylor approximation check for a 25 bps shock
        dy = Decimal("0.0025")
        p_shock = price_from_yield(bond, settle, y + dy).dirty_price
        actual_rel_change = (p_shock - p0) / p0
        approx_rel_change = -risk.modified_duration * dy + Decimal("0.5") * risk.convexity * dy * dy
        assert abs(actual_rel_change - approx_rel_change) < Decimal("1e-6")


class TestBatchParityAndDeterminism:
    def test_numpy_batch_matches_decimal_within_1e_9(self):
        bonds = [
            BondTermSheet(date(2024, 1, 15), date(2029, 1, 15), Decimal("0.07"), 2, "30/360 US"),
            BondTermSheet(date(2024, 6, 1), date(2027, 6, 1), Decimal("0"), 2, "ACT/365F"),
            BondTermSheet(
                date(2025, 2, 1),
                date(2028, 6, 15),
                Decimal("0.065"),
                2,
                "ACT/ACT (ISDA)",
                first_coupon_date=date(2025, 6, 15),
            ),
            BondTermSheet(
                date(2025, 1, 1),
                date(2026, 7, 1),
                Decimal("0.08"),
                4,
                "30E/360",
                amortization_schedule=[Decimal("15"), Decimal("15"), Decimal("15"), Decimal("15"), Decimal("20"), Decimal("20")],
            ),
            BondTermSheet(date(2020, 5, 15), date(2050, 5, 15), Decimal("0.05"), 12, "ACT/360"),
        ]
        settlements = [date(2025, 4, 15)] * len(bonds)
        yields = [Decimal("-0.01"), Decimal("0.0"), Decimal("0.065"), Decimal("0.09"), Decimal("0.18")]

        batch_res = price_batch(bonds, settlements, yields)
        for i, (b, s, y) in enumerate(zip(bonds, settlements, yields)):
            dec_res = price_from_yield(b, s, y)
            rel_clean = abs(batch_res.clean_prices[i] - float(dec_res.clean_price)) / max(
                1.0, abs(float(dec_res.clean_price))
            )
            rel_dirty = abs(batch_res.dirty_prices[i] - float(dec_res.dirty_price)) / max(
                1.0, abs(float(dec_res.dirty_price))
            )
            assert rel_clean < 1e-9
            assert rel_dirty < 1e-9

        # Yield grid helper test
        grid_res = price_yield_grid(bonds[:2], settlements[:2], [0.03, 0.05, 0.07])
        assert grid_res.clean_prices.shape == (6,)

    def test_determinism_same_and_cross_process(self):
        bond = BondTermSheet(
            date(2024, 3, 15),
            date(2031, 3, 15),
            Decimal("0.0675"),
            2,
            DayCountConvention.ACT_ACT_ISDA,
        )
        r1 = price_from_yield(bond, date(2025, 7, 22), Decimal("0.0585"))
        r2 = price_from_yield(bond, date(2025, 7, 22), Decimal("0.0585"))
        assert r1 == r2

        repo_src = str(Path(__file__).resolve().parents[1] / "src")
        code = (
            "from datetime import date; from decimal import Decimal; "
            "from bondengine import BondTermSheet, price_from_yield; "
            "b = BondTermSheet(date(2024,3,15), date(2031,3,15), Decimal('0.0675'), 2, 'ACT/ACT (ISDA)'); "
            "r = price_from_yield(b, date(2025,7,22), Decimal('0.0585')); "
            "print(f'{r.clean_price}|{r.dirty_price}|{r.accrued_interest}')"
        )
        env = {"PYTHONPATH": repo_src}
        p1 = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
        p2 = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
        assert p1.stdout.strip() == p2.stdout.strip()
        assert p1.stdout.strip() == f"{r1.clean_price}|{r1.dirty_price}|{r1.accrued_interest}"


class TestElasticity:
    def test_exact_log_log_recovery_and_suggestion(self):
        prices = np.array([95.0, 98.0, 100.0, 102.0, 105.0])
        true_eps = -2.5
        quantities = 1000.0 * (prices / 100.0) ** true_eps

        res = estimate_elasticity(prices, quantities)
        assert abs(res.regression_elasticity - true_eps) < 1e-10
        assert res.standard_error < 1e-10
        assert abs(res.r_squared - 1.0) < 1e-10
        assert res.arc_elasticity < 0.0

        # Price adjustment: target +20% volume -> P_new = 100 * 1.2^(1/-2.5)
        adj = suggest_price_adjustment(100.0, res.regression_elasticity, 0.20)
        expected_p = 100.0 * (1.2 ** (1.0 / true_eps))
        assert abs(adj.suggested_price - expected_p) < 1e-10
        assert adj.pct_price_change < 0.0

    def test_elasticity_edge_cases(self):
        # < 3 points for regression
        with pytest.raises(ElasticityError):
            log_log_elasticity([100.0, 101.0], [50.0, 45.0])
        with pytest.raises(ElasticityError):
            estimate_elasticity([100.0, 101.0], [50.0, 45.0])
        # Arc elasticity works with 2 points
        assert arc_elasticity([100.0, 102.0], [100.0, 90.0]) < 0.0

        # Zero variance in prices
        with pytest.raises(ElasticityError):
            log_log_elasticity([100.0, 100.0, 100.0], [10.0, 20.0, 30.0])
        with pytest.raises(ElasticityError):
            arc_elasticity([100.0, 100.0, 100.0], [10.0, 20.0, 30.0])

        # Zero variance in quantities (perfectly inelastic -> slope 0, SE 0)
        beta, se, _, _ = log_log_elasticity([98.0, 100.0, 102.0], [50.0, 50.0, 50.0])
        assert beta == 0.0
        assert se == 0.0

        # Non-positive values & NaN
        with pytest.raises(ElasticityError):
            estimate_elasticity([0.0, 100.0, 101.0], [10.0, 9.0, 8.0])
        with pytest.raises(ElasticityError):
            estimate_elasticity([99.0, 100.0, 101.0], [10.0, -1.0, 8.0])
        with pytest.raises(ElasticityError):
            estimate_elasticity([99.0, float("nan"), 101.0], [10.0, 9.0, 8.0])
        with pytest.raises(ElasticityError):
            estimate_elasticity([99.0, 100.0], [10.0, 9.0, 8.0])

        # suggest_price_adjustment edge cases
        with pytest.raises(ElasticityError):
            suggest_price_adjustment(100.0, 0.0, 0.1)
        with pytest.raises(ElasticityError):
            suggest_price_adjustment(100.0, -2.0, -1.0)
        with pytest.raises(ElasticityError):
            suggest_price_adjustment(-100.0, -2.0, 0.1)


class TestCLI:
    def test_demo_price_and_yield_subcommands(self, tmp_path):
        repo_root = Path(__file__).resolve().parents[1]
        out_json = tmp_path / "results.json"
        rc = cli_main(["demo", "--data-dir", str(repo_root / "data"), "--out", str(out_json)])
        assert rc == 0
        assert out_json.exists()
        data = json.loads(out_json.read_text(encoding="utf-8"))
        assert len(data["bonds"]) == 5
        assert data["elasticity_overlay"] is not None

        # Price subcommand
        price_in = tmp_path / "price_in.json"
        price_out = tmp_path / "price_out.json"
        price_in.write_text(
            json.dumps(
                {
                    "bond": {
                        "bond_id": "CLI-TEST",
                        "issue_date": "2024-01-15",
                        "maturity_date": "2028-01-15",
                        "coupon_rate": "0.06",
                        "frequency": 2,
                        "day_count": "30/360 US",
                    },
                    "settlement": "2025-07-15",
                    "yield": "0.06",
                }
            ),
            encoding="utf-8",
        )
        assert cli_main(["price", "-i", str(price_in), "-o", str(price_out)]) == 0
        priced = json.loads(price_out.read_text(encoding="utf-8"))
        assert Decimal(priced["clean_price"]) == Decimal("100.000000000000")

        # Yield subcommand
        yield_in = tmp_path / "yield_in.json"
        yield_out = tmp_path / "yield_out.json"
        yield_in.write_text(
            json.dumps(
                {
                    "bond": {
                        "bond_id": "CLI-TEST",
                        "issue_date": "2024-01-15",
                        "maturity_date": "2028-01-15",
                        "coupon_rate": "0.06",
                        "frequency": 2,
                        "day_count": "30/360 US",
                    },
                    "settlement": "2025-07-15",
                    "clean_price": priced["clean_price"],
                }
            ),
            encoding="utf-8",
        )
        assert cli_main(["yield", "-i", str(yield_in), "-o", str(yield_out)]) == 0
        solved = json.loads(yield_out.read_text(encoding="utf-8"))
        assert abs(Decimal(solved["ytm"]) - Decimal("0.06")) < Decimal("1e-11")
