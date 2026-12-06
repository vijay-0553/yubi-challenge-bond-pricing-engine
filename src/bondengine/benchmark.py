"""Throughput and latency benchmark for single-bond Decimal and batch NumPy pricing."""

from __future__ import annotations

import argparse
import os
import platform
import time
from datetime import date
from decimal import Decimal

import numpy as np

from .batch import PreparedBatch, prepare_batch, price_batch_arrays
from .pricing import price_from_yield, yield_from_price
from .schedule import generate_schedule
from .termsheet import BondTermSheet


def _build_sample_universe(num_unique: int = 200) -> tuple[list[BondTermSheet], list[date]]:
    bonds: list[BondTermSheet] = []
    settlements: list[date] = []
    conventions = ["30/360 US", "30E/360", "ACT/360", "ACT/365F", "ACT/ACT (ISDA)"]
    freqs = [1, 2, 4, 12]
    for i in range(num_unique):
        years = 4 + (i % 15)
        freq = freqs[i % len(freqs)]
        dc = conventions[i % len(conventions)]
        issue = date(2022, 1 + (i % 12), 15)
        maturity = date(2022 + years, issue.month, 15)
        settle = date(2025, 3, 10)
        coupon = Decimal("0.03") + Decimal(i % 8) * Decimal("0.005")
        bonds.append(
            BondTermSheet(
                issue_date=issue,
                maturity_date=maturity,
                coupon_rate=coupon,
                frequency=freq,
                day_count=dc,
                face_value=Decimal("100"),
                bond_id=f"BENCH-{i:04d}",
            )
        )
        settlements.append(settle)
    return bonds, settlements


def run_benchmark(n_batch: int = 100_000, n_single: int = 1_000) -> dict[str, object]:
    """Run single-bond Decimal latency and 100k batch NumPy throughput benchmarks."""
    bonds, settlements = _build_sample_universe(num_unique=200)

    # 1. Single-bond Decimal pricing latency (uncached schedule vs pre-built schedule)
    bench_bond = bonds[0]
    bench_settle = settlements[0]
    bench_sched = generate_schedule(bench_bond)

    # Warm-up
    for _ in range(25):
        price_from_yield(bench_bond, bench_settle, Decimal("0.0525"))

    latencies_ms: list[float] = []
    for i in range(n_single):
        y = Decimal("0.04") + Decimal(i % 50) * Decimal("0.0005")
        t0 = time.perf_counter_ns()
        price_from_yield(bench_bond, bench_settle, y)
        t1 = time.perf_counter_ns()
        latencies_ms.append((t1 - t0) / 1e6)

    lat_arr = np.asarray(latencies_ms, dtype=np.float64)
    p50, p95, p99 = np.percentile(lat_arr, [50, 95, 99])
    single_mean_ms = float(np.mean(lat_arr))
    single_throughput = 1000.0 / single_mean_ms

    # Pre-scheduled Decimal pricing latency
    sched_lat_ms: list[float] = []
    for i in range(n_single):
        y = Decimal("0.04") + Decimal(i % 50) * Decimal("0.0005")
        t0 = time.perf_counter_ns()
        price_from_yield(bench_bond, bench_settle, y, schedule=bench_sched)
        t1 = time.perf_counter_ns()
        sched_lat_ms.append((t1 - t0) / 1e6)
    sched_p50, sched_p95, sched_p99 = np.percentile(sched_lat_ms, [50, 95, 99])

    # Single-bond YTM solver latency
    ytm_lat_ms: list[float] = []
    target_px = price_from_yield(bench_bond, bench_settle, Decimal("0.055"), schedule=bench_sched).clean_price
    for _ in range(min(200, n_single)):
        t0 = time.perf_counter_ns()
        yield_from_price(bench_bond, bench_settle, target_px, schedule=bench_sched)
        t1 = time.perf_counter_ns()
        ytm_lat_ms.append((t1 - t0) / 1e6)
    ytm_p50, ytm_p95, ytm_p99 = np.percentile(ytm_lat_ms, [50, 95, 99])

    # 2. Vectorized NumPy batch pricer (target: 100,000 bond-yield pricings)
    t_prep_start = time.perf_counter()
    base_prepared = prepare_batch(bonds, settlements)
    prep_elapsed_s = time.perf_counter() - t_prep_start

    reps = (n_batch + len(bonds) - 1) // len(bonds)
    prepared = PreparedBatch(
        cf_matrix=np.tile(base_prepared.cf_matrix, (reps, 1))[:n_batch],
        ft_matrix=np.tile(base_prepared.ft_matrix, (reps, 1))[:n_batch],
        freqs=np.tile(base_prepared.freqs, reps)[:n_batch],
        accrued=np.tile(base_prepared.accrued, reps)[:n_batch],
        simple_last_mask=np.tile(base_prepared.simple_last_mask, reps)[:n_batch],
    )
    rng = np.random.default_rng(42)
    yields = rng.uniform(0.01, 0.12, size=n_batch)

    # Warm-up kernel
    _ = price_batch_arrays(prepared, yields)

    t_batch_start = time.perf_counter()
    res = price_batch_arrays(prepared, yields)
    batch_elapsed_s = time.perf_counter() - t_batch_start
    batch_throughput = n_batch / batch_elapsed_s

    env = {
        "python_version": platform.python_version(),
        "numpy_version": np.__version__,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cpu_count": os.cpu_count(),
    }

    report = {
        "environment": env,
        "single_decimal_uncached": {
            "n": n_single,
            "p50_ms": float(p50),
            "p95_ms": float(p95),
            "p99_ms": float(p99),
            "throughput_bonds_per_sec": float(single_throughput),
        },
        "single_decimal_prescheduled": {
            "n": n_single,
            "p50_ms": float(sched_p50),
            "p95_ms": float(sched_p95),
            "p99_ms": float(sched_p99),
        },
        "single_ytm_solver": {
            "n": min(200, n_single),
            "p50_ms": float(ytm_p50),
            "p95_ms": float(ytm_p95),
            "p99_ms": float(ytm_p99),
        },
        "batch_numpy": {
            "n": n_batch,
            "max_cashflows_per_bond": int(prepared.cf_matrix.shape[1]),
            "schedule_prep_200_bonds_ms": float(prep_elapsed_s * 1000.0),
            "kernel_elapsed_ms": float(batch_elapsed_s * 1000.0),
            "throughput_bonds_per_sec": float(batch_throughput),
            "mean_clean_price": float(np.mean(res.clean_prices)),
        },
    }
    return report


def print_benchmark_report(report: dict[str, object]) -> None:
    env = report["environment"]  # type: ignore[index]
    s_unc = report["single_decimal_uncached"]  # type: ignore[index]
    s_pre = report["single_decimal_prescheduled"]  # type: ignore[index]
    ytm = report["single_ytm_solver"]  # type: ignore[index]
    b = report["batch_numpy"]  # type: ignore[index]

    print("=== Bond Pricing Engine Benchmark ===")
    print(
        f"Environment: Python {env['python_version']} | NumPy {env['numpy_version']} | "
        f"CPUs={env['cpu_count']} | {env['platform']}"
    )
    print(f"Processor: {env['processor']}")
    print(
        f"Single-bond Decimal (uncached, n={s_unc['n']}): "
        f"p50={s_unc['p50_ms']:.4f} ms, p95={s_unc['p95_ms']:.4f} ms, p99={s_unc['p99_ms']:.4f} ms | "
        f"throughput={s_unc['throughput_bonds_per_sec']:,.0f} bonds/sec"
    )
    print(
        f"Single-bond Decimal (cached schedule, n={s_pre['n']}): "
        f"p50={s_pre['p50_ms']:.4f} ms, p95={s_pre['p95_ms']:.4f} ms, p99={s_pre['p99_ms']:.4f} ms"
    )
    print(
        f"Single-bond YTM Solver (n={ytm['n']}): "
        f"p50={ytm['p50_ms']:.4f} ms, p95={ytm['p95_ms']:.4f} ms, p99={ytm['p99_ms']:.4f} ms"
    )
    print(
        f"Batch NumPy float64 (n={b['n']:,}, max_cf={b['max_cashflows_per_bond']}): "
        f"kernel={b['kernel_elapsed_ms']:.2f} ms | "
        f"throughput={b['throughput_bonds_per_sec']:,.0f} bonds/sec "
        f"(200-bond schedule prep: {b['schedule_prep_200_bonds_ms']:.2f} ms)"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark bond pricing throughput and latency.")
    parser.add_argument("--n-batch", type=int, default=100_000, help="Number of batch pricings")
    parser.add_argument("--n-single", type=int, default=1_000, help="Number of single-bond samples")
    args = parser.parse_args()
    report = run_benchmark(n_batch=args.n_batch, n_single=args.n_single)
    print_benchmark_report(report)


if __name__ == "__main__":
    main()
