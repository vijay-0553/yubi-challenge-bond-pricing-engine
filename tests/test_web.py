import json
import threading
import urllib.error
import urllib.request
from datetime import date
from decimal import Decimal

import pytest

from bondengine.pricing import price_from_yield
from bondengine.risk import compute_risk_metrics
from bondengine.termsheet import BondTermSheet
from bondengine.web import create_server


@pytest.fixture()
def web_base_url():
    server = create_server(host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _request(url: str, method: str = "GET", body: bytes | None = None):
    req = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read().decode("utf-8")


class TestWebAPI:
    def test_static_assets_served(self, web_base_url):
        status, ctype, html = _request(f"{web_base_url}/")
        assert status == 200
        assert "text/html" in ctype
        assert "Bond Pricing Engine" in html

        s_css, ctype_css, css = _request(f"{web_base_url}/style.css")
        assert s_css == 200
        assert "text/css" in ctype_css
        assert "#f6f6f4" in css

        s_js, ctype_js, js = _request(f"{web_base_url}/app.js")
        assert s_js == 200
        assert "javascript" in ctype_js
        assert "/api/price" in js

    def test_samples_endpoint(self, web_base_url):
        status, ctype, raw = _request(f"{web_base_url}/api/samples")
        assert status == 200
        assert "application/json" in ctype
        data = json.loads(raw)
        assert len(data["bonds"]) == 5
        assert data["settlement_date"] == "2025-04-15"

    def test_price_matches_direct_engine_and_determinism(self, web_base_url):
        payload = {
            "issue_date": "2024-01-15",
            "maturity_date": "2029-01-15",
            "settlement_date": "2025-04-15",
            "coupon_rate": "0.075",
            "frequency": 2,
            "day_count": "30/360 US",
            "business_day_convention": "Modified Following",
            "face_value": "100",
            "yield": "0.0715",
        }
        body = json.dumps(payload).encode("utf-8")
        s1, _, raw1 = _request(f"{web_base_url}/api/price", method="POST", body=body)
        s2, _, raw2 = _request(f"{web_base_url}/api/price", method="POST", body=body)
        assert s1 == 200
        assert s2 == 200
        assert raw1 == raw2  # identical requests give identical responses

        res = json.loads(raw1)
        bond = BondTermSheet(
            issue_date=date(2024, 1, 15),
            maturity_date=date(2029, 1, 15),
            coupon_rate=Decimal("0.075"),
            frequency=2,
            day_count="30/360 US",
            business_day_convention="Modified Following",
            face_value=Decimal("100"),
        )
        direct_px = price_from_yield(bond, date(2025, 4, 15), Decimal("0.0715"))
        direct_risk = compute_risk_metrics(bond, date(2025, 4, 15), Decimal("0.0715"))

        assert Decimal(res["clean_price"]) == direct_px.clean_price
        assert Decimal(res["dirty_price"]) == direct_px.dirty_price
        assert Decimal(res["accrued_interest"]) == direct_px.accrued_interest
        assert Decimal(res["macaulay_duration"]) == direct_risk.macaulay_duration
        assert Decimal(res["modified_duration"]) == direct_risk.modified_duration
        assert Decimal(res["convexity"]) == direct_risk.convexity
        assert Decimal(res["dv01"]) == direct_risk.dv01
        assert len(res["cash_flows"]) == 8
        assert abs(Decimal(res["totals"]["present_value"]) - direct_px.dirty_price) < Decimal("1e-10")

    def test_yield_from_price_round_trip(self, web_base_url):
        base = {
            "issue_date": "2023-06-15",
            "maturity_date": "2028-06-15",
            "settlement_date": "2025-08-20",
            "coupon_rate": "0.06",
            "frequency": 2,
            "day_count": "ACT/ACT (ISDA)",
            "business_day_convention": "Following",
            "face_value": "100",
        }
        p_req = dict(base, **{"yield": "0.0685"})
        s1, _, raw1 = _request(f"{web_base_url}/api/price", method="POST", body=json.dumps(p_req).encode("utf-8"))
        assert s1 == 200
        clean_px = json.loads(raw1)["clean_price"]

        y_req = dict(base, **{"clean_price": clean_px})
        s2, _, raw2 = _request(f"{web_base_url}/api/price", method="POST", body=json.dumps(y_req).encode("utf-8"))
        assert s2 == 200
        solved = json.loads(raw2)
        assert abs(Decimal(solved["ytm"]) - Decimal("0.0685")) < Decimal("1e-10")

    def test_invalid_inputs_return_400_with_error_message(self, web_base_url):
        # Maturity <= settlement
        bad_dates = {
            "issue_date": "2024-01-15",
            "maturity_date": "2025-04-15",
            "settlement_date": "2025-04-15",
            "coupon_rate": "0.05",
            "frequency": 2,
            "day_count": "30/360 US",
            "yield": "0.05",
        }
        s1, _, r1 = _request(f"{web_base_url}/api/price", method="POST", body=json.dumps(bad_dates).encode("utf-8"))
        assert s1 == 400
        msg1 = json.loads(r1)["error"]
        assert "Maturity must be after settlement" in msg1

        # Both yield and clean_price provided
        both = dict(bad_dates, maturity_date="2028-01-15", clean_price="100")
        s2, _, r2 = _request(f"{web_base_url}/api/price", method="POST", body=json.dumps(both).encode("utf-8"))
        assert s2 == 400
        assert "error" in json.loads(r2)

        # Malformed JSON
        s3, _, r3 = _request(f"{web_base_url}/api/price", method="POST", body=b"{not-json")
        assert s3 == 400
        assert "Invalid JSON" in json.loads(r3)["error"]
