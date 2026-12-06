"""Command-line interface for bondengine (demo, price, yield, benchmark)."""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from .benchmark import print_benchmark_report, run_benchmark
from .elasticity import estimate_elasticity, suggest_price_adjustment
from .pricing import (
    ZeroCurve,
    ZeroCurvePoint,
    price_from_curve,
    price_from_yield,
    yield_from_price,
)
from .risk import compute_risk_metrics
from .termsheet import BondTermSheet, BondValidationError
from .web import serve as serve_web


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, default=_json_default)
        fh.write("\n")


def _build_zero_curve(curve_cfg: dict[str, Any]) -> ZeroCurve:
    pts = [
        ZeroCurvePoint(tenor=pt["tenor"], rate=pt["rate"])
        for pt in curve_cfg["points"]
    ]
    return ZeroCurve(points=pts, compounding=curve_cfg.get("compounding", "continuous"))


def _cmd_demo(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    out_path = Path(args.out)

    bonds_raw = _load_json(data_dir / "sample_bonds.json")
    market = _load_json(data_dir / "sample_market.json")

    settlement = market["settlement_date"]
    simple_last = bool(market.get("simple_yield_last_period", False))
    yields_map: dict[str, str] = market["bond_yields"]
    curve = _build_zero_curve(market["zero_curve"]) if "zero_curve" in market else None

    rows: list[dict[str, Any]] = []
    for raw in bonds_raw:
        bond = BondTermSheet.from_dict(raw)
        y_input = Decimal(str(yields_map[bond.bond_id]))
        px = price_from_yield(bond, settlement, y_input, simple_yield_last_period=simple_last)
        y_roundtrip = yield_from_price(
            bond, settlement, px.clean_price, simple_yield_last_period=simple_last
        )
        rt_err = abs(y_roundtrip - y_input)
        risk = compute_risk_metrics(
            bond, settlement, y_input, simple_yield_last_period=simple_last
        )
        curve_px = price_from_curve(bond, settlement, curve) if curve is not None else None

        rows.append(
            {
                "bond_id": bond.bond_id,
                "settlement": settlement,
                "yield_input": str(y_input),
                "clean_price": f"{px.clean_price:.6f}",
                "dirty_price": f"{px.dirty_price:.6f}",
                "accrued_interest": f"{px.accrued_interest:.6f}",
                "ytm_roundtrip": f"{y_roundtrip:.12f}",
                "roundtrip_abs_error": f"{rt_err:.2e}",
                "macaulay_duration": f"{risk.macaulay_duration:.6f}",
                "modified_duration": f"{risk.modified_duration:.6f}",
                "convexity": f"{risk.convexity:.6f}",
                "dv01": f"{risk.dv01:.6f}",
                "curve_clean_price": f"{curve_px.clean_price:.6f}" if curve_px else None,
            }
        )

    header = (
        f"{'Bond ID':<22} {'Clean':>10} {'Dirty':>10} {'Accrued':>9} "
        f"{'YTM RT Err':>11} {'MacDur':>8} {'ModDur':>8} {'Conv':>9} {'DV01':>8} {'CurvePx':>10}"
    )
    print(f"Settlement Date: {settlement}")
    print(header)
    print("-" * len(header))
    for r in rows:
        cpx = r["curve_clean_price"] if r["curve_clean_price"] is not None else "N/A"
        print(
            f"{r['bond_id']:<22} {r['clean_price']:>10} {r['dirty_price']:>10} "
            f"{r['accrued_interest']:>9} {r['roundtrip_abs_error']:>11} "
            f"{r['macaulay_duration']:>8} {r['modified_duration']:>8} "
            f"{r['convexity']:>9} {r['dv01']:>8} {cpx:>10}"
        )

    elasticity_out: dict[str, Any] | None = None
    if "demand_series" in market:
        ds = market["demand_series"]
        el = estimate_elasticity(ds["prices"], ds["quantities"])
        adj = suggest_price_adjustment(
            current_price=ds["current_price"],
            elasticity=el.regression_elasticity,
            target_volume_change=ds["target_volume_change"],
        )
        elasticity_out = {
            "bond_id": ds.get("bond_id", ""),
            "note": "Demand-side overlay only; does not modify deterministic fair-value price.",
            "arc_elasticity": el.arc_elasticity,
            "regression_elasticity": el.regression_elasticity,
            "standard_error": el.standard_error,
            "r_squared": el.r_squared,
            "n_obs": el.n_obs,
            "price_adjustment_suggestion": {
                "current_price": adj.current_price,
                "suggested_price": adj.suggested_price,
                "pct_price_change": adj.pct_price_change,
                "target_volume_change": adj.target_volume_change,
            },
        }
        print("\nDemand Elasticity Overlay (non-valuation):")
        print(
            f"  Bond={elasticity_out['bond_id']} | Arc={el.arc_elasticity:.4f} | "
            f"Log-Log={el.regression_elasticity:.4f} (SE={el.standard_error:.4f}, R2={el.r_squared:.4f})"
        )
        print(
            f"  Target Volume Change={adj.target_volume_change:+.1%} -> "
            f"Suggested Price={adj.suggested_price:.4f} ({adj.pct_price_change:+.2%})"
        )

    output_payload = {
        "settlement_date": settlement,
        "bonds": rows,
        "elasticity_overlay": elasticity_out,
    }
    _write_json(out_path, output_payload)
    print(f"\nWrote results to {out_path}")
    return 0


def _price_single_payload(payload: dict[str, Any]) -> dict[str, Any]:
    bond = BondTermSheet.from_dict(payload["bond"])
    settlement = payload["settlement"]
    simple_last = bool(payload.get("simple_yield_last_period", False))

    if "zero_curve" in payload and "yield" not in payload:
        curve = _build_zero_curve(payload["zero_curve"])
        px = price_from_curve(bond, settlement, curve)
        return {
            "bond_id": bond.bond_id,
            "settlement": settlement,
            "clean_price": str(px.clean_price),
            "dirty_price": str(px.dirty_price),
            "accrued_interest": str(px.accrued_interest),
        }

    ytm = payload["yield"]
    px = price_from_yield(bond, settlement, ytm, simple_yield_last_period=simple_last)
    risk = compute_risk_metrics(bond, settlement, ytm, simple_yield_last_period=simple_last)
    return {
        "bond_id": bond.bond_id,
        "settlement": settlement,
        "yield": str(px.ytm),
        "clean_price": str(px.clean_price),
        "dirty_price": str(px.dirty_price),
        "accrued_interest": str(px.accrued_interest),
        "macaulay_duration": str(risk.macaulay_duration),
        "modified_duration": str(risk.modified_duration),
        "convexity": str(risk.convexity),
        "dv01": str(risk.dv01),
    }


def _cmd_price(args: argparse.Namespace) -> int:
    payload = _load_json(Path(args.input))
    if isinstance(payload, list):
        result: Any = [_price_single_payload(item) for item in payload]
    else:
        result = _price_single_payload(payload)
    if args.output:
        _write_json(Path(args.output), result)
    else:
        print(json.dumps(result, indent=2, default=_json_default))
    return 0


def _yield_single_payload(payload: dict[str, Any]) -> dict[str, Any]:
    bond = BondTermSheet.from_dict(payload["bond"])
    settlement = payload["settlement"]
    clean_price = payload["clean_price"]
    simple_last = bool(payload.get("simple_yield_last_period", False))
    ytm = yield_from_price(
        bond, settlement, clean_price, simple_yield_last_period=simple_last
    )
    px = price_from_yield(bond, settlement, ytm, simple_yield_last_period=simple_last)
    risk = compute_risk_metrics(bond, settlement, ytm, simple_yield_last_period=simple_last)
    return {
        "bond_id": bond.bond_id,
        "settlement": settlement,
        "input_clean_price": str(clean_price),
        "ytm": str(ytm),
        "dirty_price": str(px.dirty_price),
        "accrued_interest": str(px.accrued_interest),
        "macaulay_duration": str(risk.macaulay_duration),
        "modified_duration": str(risk.modified_duration),
        "convexity": str(risk.convexity),
        "dv01": str(risk.dv01),
    }


def _cmd_yield(args: argparse.Namespace) -> int:
    payload = _load_json(Path(args.input))
    if isinstance(payload, list):
        result: Any = [_yield_single_payload(item) for item in payload]
    else:
        result = _yield_single_payload(payload)
    if args.output:
        _write_json(Path(args.output), result)
    else:
        print(json.dumps(result, indent=2, default=_json_default))
    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    report = run_benchmark(n_batch=args.n_batch, n_single=args.n_single)
    print_benchmark_report(report)
    return 0


def _cmd_web(args: argparse.Namespace) -> int:
    serve_web(host=args.host, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bondengine",
        description="High-precision fixed-income bond pricing and risk engine.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="Run sample evaluation demo and write out/results.json.")
    p_demo.add_argument("--data-dir", default="data", help="Directory containing sample JSON files")
    p_demo.add_argument("--out", default="out/results.json", help="Output JSON file path")
    p_demo.set_defaults(func=_cmd_demo)

    p_price = sub.add_parser("price", help="Compute price and risk metrics from JSON input.")
    p_price.add_argument("--input", "-i", required=True, help="Input JSON file path")
    p_price.add_argument("--output", "-o", default=None, help="Optional output JSON file path")
    p_price.set_defaults(func=_cmd_price)

    p_yield = sub.add_parser("yield", help="Solve YTM from clean price using JSON input.")
    p_yield.add_argument("--input", "-i", required=True, help="Input JSON file path")
    p_yield.add_argument("--output", "-o", default=None, help="Optional output JSON file path")
    p_yield.set_defaults(func=_cmd_yield)

    p_bench = sub.add_parser("benchmark", help="Run throughput and latency benchmarks.")
    p_bench.add_argument("--n-batch", type=int, default=100_000, help="Number of batch pricings")
    p_bench.add_argument("--n-single", type=int, default=1_000, help="Number of single-bond samples")
    p_bench.set_defaults(func=_cmd_benchmark)

    p_web = sub.add_parser("web", help="Start the local HTTP web UI server.")
    p_web.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_web.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    p_web.set_defaults(func=_cmd_web)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (BondValidationError, ValueError, KeyError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
