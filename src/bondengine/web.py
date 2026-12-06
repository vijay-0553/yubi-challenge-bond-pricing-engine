"""Standard-library HTTP server and JSON API for the Bond Pricing Engine UI."""

from __future__ import annotations

import argparse
import json
import mimetypes
from decimal import Decimal, localcontext
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .daycount import DECIMAL_PRECISION
from .pricing import (
    build_pricing_vectors,
    price_from_yield,
    round_output,
    yield_from_price,
)
from .risk import compute_risk_metrics
from .schedule import generate_schedule
from .termsheet import BondTermSheet, BondValidationError, _to_decimal, validate_settlement

ENGINE_VERSION = "1.0.0"
STATIC_DIR = Path(__file__).resolve().parent / "static"


def _find_data_dir() -> Path:
    repo_data = Path(__file__).resolve().parents[2] / "data"
    if repo_data.is_dir():
        return repo_data
    cwd_data = Path.cwd() / "data"
    if cwd_data.is_dir():
        return cwd_data
    raise FileNotFoundError("Could not locate data directory containing sample_bonds.json")


def load_samples() -> dict[str, Any]:
    """Load sample bonds and default market inputs from ``data/``."""
    data_dir = _find_data_dir()
    with (data_dir / "sample_bonds.json").open("r", encoding="utf-8") as fh:
        bonds = json.load(fh)
    market: dict[str, Any] = {}
    market_path = data_dir / "sample_market.json"
    if market_path.is_file():
        with market_path.open("r", encoding="utf-8") as fh:
            market = json.load(fh)
    return {
        "settlement_date": market.get("settlement_date", "2025-04-15"),
        "bond_yields": market.get("bond_yields", {}),
        "bonds": bonds,
    }


def _build_term_sheet(payload: dict[str, Any]) -> BondTermSheet:
    required = ("issue_date", "maturity_date", "coupon_rate", "frequency", "day_count")
    missing = [field for field in required if field not in payload or payload[field] in (None, "")]
    if missing:
        raise BondValidationError(f"Missing required field(s): {', '.join(missing)}")

    term_dict: dict[str, Any] = {
        "bond_id": payload.get("bond_id", ""),
        "issue_date": payload["issue_date"],
        "maturity_date": payload["maturity_date"],
        "coupon_rate": payload["coupon_rate"],
        "frequency": payload["frequency"],
        "day_count": payload["day_count"],
        "business_day_convention": payload.get("business_day_convention", "Unadjusted"),
        "face_value": payload.get("face_value", "100"),
        "end_of_month": bool(payload.get("end_of_month", False)),
    }
    if payload.get("redemption_value") not in (None, ""):
        term_dict["redemption_value"] = payload["redemption_value"]
    if payload.get("first_coupon_date") not in (None, ""):
        term_dict["first_coupon_date"] = payload["first_coupon_date"]
    if payload.get("amortization_schedule") not in (None, ""):
        term_dict["amortization_schedule"] = payload["amortization_schedule"]
    if payload.get("holidays"):
        term_dict["holidays"] = payload["holidays"]

    return BondTermSheet.from_dict(term_dict)


def _format_human_error(exc: Exception) -> str:
    msg = str(exc)
    if "must be strictly after settlement" in msg:
        return f"Maturity must be after settlement ({msg})."
    return msg


def compute_price_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate JSON request and compute valuation, risk, cash flows, and curve points."""
    if not isinstance(payload, dict):
        raise BondValidationError("Request body must be a JSON object")

    settlement_raw = payload.get("settlement_date") or payload.get("settlement")
    if not settlement_raw:
        raise BondValidationError("Missing required field: settlement_date")

    has_yield = payload.get("yield") not in (None, "")
    has_price = payload.get("clean_price") not in (None, "")
    if has_yield == has_price:
        raise BondValidationError(
            "Provide either 'yield' or 'clean_price' (not both and not neither)"
        )

    bond = _build_term_sheet(payload)
    settle = validate_settlement(bond, settlement_raw)
    simple_last = bool(payload.get("simple_yield_last_period", False))
    sched = generate_schedule(bond)

    if has_yield:
        ytm_dec = _to_decimal(payload["yield"], "yield")
        px = price_from_yield(
            bond,
            settle,
            ytm_dec,
            simple_yield_last_period=simple_last,
            schedule=sched,
        )
        solved_ytm = round_output(ytm_dec)
    else:
        clean_in = _to_decimal(payload["clean_price"], "clean_price")
        solved_ytm = yield_from_price(
            bond,
            settle,
            clean_in,
            simple_yield_last_period=simple_last,
            schedule=sched,
        )
        px = price_from_yield(
            bond,
            settle,
            solved_ytm,
            simple_yield_last_period=simple_last,
            schedule=sched,
        )

    risk = compute_risk_metrics(
        bond,
        settle,
        solved_ytm,
        simple_yield_last_period=simple_last,
        schedule=sched,
    )
    vectors = build_pricing_vectors(bond, settle, schedule=sched)

    cash_flows_out: list[dict[str, str]] = []
    total_coupon = Decimal("0")
    total_principal = Decimal("0")
    total_cash = Decimal("0")
    total_pv = Decimal("0")

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        freq_dec = Decimal(bond.frequency)
        base = Decimal("1") + solved_ytm / freq_dec
        ln_base = base.ln()

        for cf, ft, t in zip(vectors.future_flows, vectors.ft_exponents, vectors.years_to_payment):
            if simple_last and vectors.is_single_period:
                df = Decimal("1") / (Decimal("1") + solved_ytm * t)
            else:
                df = (-ft * ln_base).exp()
            pv = cf.total * df

            total_coupon += cf.coupon
            total_principal += cf.principal + cf.redemption_premium
            total_cash += cf.total
            total_pv += pv

            cash_flows_out.append(
                {
                    "date": cf.payment_date.isoformat(),
                    "accrual_start": cf.accrual_start.isoformat(),
                    "accrual_end": cf.accrual_end.isoformat(),
                    "coupon": str(round_output(cf.coupon)),
                    "principal": str(round_output(cf.principal + cf.redemption_premium)),
                    "total": str(round_output(cf.total)),
                    "year_fraction": str(round_output(t)),
                    "discount_factor": str(round_output(df)),
                    "present_value": str(round_output(pv)),
                    "is_stub": "true" if cf.is_stub else "false",
                }
            )

    # Price-vs-yield curve points around solved_ytm using existing price_from_yield
    curve_points: list[dict[str, str]] = []
    y_min_allowed = -Decimal(bond.frequency) * Decimal("0.90")
    y_low = max(y_min_allowed, solved_ytm - Decimal("0.04"))
    y_high = solved_ytm + Decimal("0.04")
    if simple_last and vectors.is_single_period:
        t0 = vectors.years_to_payment[0]
        if t0 > Decimal("0"):
            y_low = max(y_low, -(Decimal("0.90") / t0))
    steps = 16
    span = y_high - y_low
    for i in range(steps + 1):
        y_pt = y_low + (span * Decimal(i) / Decimal(steps))
        px_pt = price_from_yield(
            bond,
            settle,
            y_pt,
            simple_yield_last_period=simple_last,
            schedule=sched,
        )
        curve_points.append(
            {
                "yield": str(round_output(y_pt)),
                "clean_price": str(px_pt.clean_price),
            }
        )

    return {
        "mode": "price_from_yield" if has_yield else "yield_from_price",
        "settlement_date": settle.isoformat(),
        "clean_price": str(px.clean_price),
        "dirty_price": str(px.dirty_price),
        "accrued_interest": str(px.accrued_interest),
        "ytm": str(solved_ytm),
        "macaulay_duration": str(risk.macaulay_duration),
        "modified_duration": str(risk.modified_duration),
        "convexity": str(risk.convexity),
        "dv01": str(risk.dv01),
        "cash_flows": cash_flows_out,
        "totals": {
            "coupon": str(round_output(total_coupon)),
            "principal": str(round_output(total_principal)),
            "total": str(round_output(total_cash)),
            "present_value": str(round_output(total_pv)),
        },
        "price_yield_curve": curve_points,
        "engine_version": ENGINE_VERSION,
    }


class BondEngineHTTPHandler(BaseHTTPRequestHandler):
    """HTTP request handler serving static UI assets and JSON valuation APIs."""

    server_version = f"BondEngineHTTP/{ENGINE_VERSION}"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        body: bytes,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]

        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return

        if path == "/api/samples":
            try:
                self._send_json(HTTPStatus.OK, load_samples())
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"status": "ok", "version": ENGINE_VERSION})
            return

        rel = "index.html" if path == "/" else path.lstrip("/")
        if "/" in rel or "\\" in rel or ".." in rel:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        target = STATIC_DIR / rel
        if not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        mime, _ = mimetypes.guess_type(target.name)
        if target.suffix == ".js":
            mime = "application/javascript"
        content_type = f"{mime or 'application/octet-stream'}; charset=utf-8"
        self._send_bytes(HTTPStatus.OK, content_type, target.read_bytes())

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path != "/api/price":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length header"})
            return

        if length <= 0 or length > 1_048_576:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Request body must be non-empty JSON (<1 MB)"})
            return

        raw_body = self.rfile.read(length)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON payload: {exc}"})
            return

        try:
            result = compute_price_payload(payload)
        except (BondValidationError, ValueError, KeyError, TypeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": _format_human_error(exc)})
            return
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.OK, result)


def create_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    """Create a configured ``ThreadingHTTPServer`` instance."""
    return ThreadingHTTPServer((host, port), BondEngineHTTPHandler)


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Run the Bond Pricing Engine web server until interrupted."""
    server = create_server(host=host, port=port)
    actual_port = server.server_address[1]
    print(f"Bond Pricing Engine web UI listening on http://{host}:{actual_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down web server.")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Bond Pricing Engine stdlib web server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    args = parser.parse_args()
    serve(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
