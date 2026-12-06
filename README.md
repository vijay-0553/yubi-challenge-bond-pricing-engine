# High-Precision Bond Pricing Engine (`bondengine`)

Production-style fixed-income valuation, risk analytics, vectorized batch pricing, and demand-elasticity engine in Python 3.11.

## Quick Start (One Command)

Build the pinned Docker image (`python:3.11.9-slim`), run the full `pytest` suite during build, and execute the end-to-end demo in under 3 minutes:

```bash
make run
```

## Local Fallback Commands

Install the pinned dependencies and editable package offline-safe from the repo root:

### (a) Linux / macOS (bash / zsh)

```bash
pip install -r requirements.txt
pip install --no-build-isolation --no-deps -e .
```

- **Demo**: `PYTHONPATH=src python -m bondengine demo` (or `python -m bondengine demo` after `pip install -e .`)
- **Tests**: `PYTHONPATH=src python -m pytest -q` (or `make test`)
- **Web UI**: `PYTHONPATH=src python -m bondengine web` (or `make web`)
- **Benchmark**: `PYTHONPATH=src python -m bondengine.benchmark` (or `make bench`)

### (b) Windows PowerShell

```powershell
pip install -r requirements.txt
pip install --no-build-isolation --no-deps -e .
```

- **Demo**: `$env:PYTHONPATH="src"; python -m bondengine demo` (or `python -m bondengine demo` after `pip install -e .`)
- **Tests**: `$env:PYTHONPATH="src"; python -m pytest -q` (or `make test`)
- **Web UI**: `$env:PYTHONPATH="src"; python -m bondengine web` (or `make web`)
- **Benchmark**: `$env:PYTHONPATH="src"; python -m bondengine.benchmark` (or `make bench`)

## Web UI (Standard Library `http.server`)

Start the offline web UI on `http://127.0.0.1:8000`:

```bash
make web
```

Inside Docker:

```bash
docker run --rm -p 8000:8000 yubi-bond python -m bondengine web --host 0.0.0.0
```

Features: term-sheet form with sample bond presets (`GET /api/samples`), price-from-yield and yield-from-price calculation modes (`POST /api/price`), valuation and rate-risk summary, sticky cash-flow schedule with totals row, and a collapsible inline SVG price-vs-yield convexity curve.

## CLI Subcommands

- `python -m bondengine demo` — loads `data/sample_bonds.json` and `data/sample_market.json`, prints valuation/risk/elasticity results, and writes `out/results.json`.
- `python -m bondengine price -i input.json [-o output.json]` — prices bond(s) from yield or zero curve.
- `python -m bondengine yield -i input.json [-o output.json]` — solves YTM from clean price via safeguarded Newton-Raphson + Brent fallback.
- `python -m bondengine web [--host 127.0.0.1] [--port 8000]` — serves the stdlib web UI and JSON API.
- `python -m bondengine.benchmark` — reports single-bond Decimal latency percentiles (`p50`/`p95`/`p99`) and 100,000-bond vectorized NumPy throughput.

## Architecture & Execution Flow

1. **Term Sheet & Validation (`termsheet.py`)**: Immutable `BondTermSheet` dataclass validating dates, frequencies (`1/2/4/12`), conventions, face/redemption values, and amortization sums.
2. **Day-Count & Calendars (`daycount.py`, `calendar.py`)**: Pure `Decimal` `year_fraction` (`30/360 US`, `30E/360`, `ACT/360`, `ACT/365F`, `ACT/ACT (ISDA)`) and pluggable business-day adjustment (`Following`, `Modified Following`, `Preceding`, `Unadjusted`) with EOM stepping.
3. **Schedule Generation (`schedule.py`)**: Backward coupon generation from maturity with short/long first stubs, zero-coupon, bullet, and amortizing schedules.
4. **Deterministic Pricing & Risk (`pricing.py`, `risk.py`)**: Full 28-digit `Decimal` internal math with explicit `ROUND_HALF_UP` at `1e-12` output precision; safeguarded Newton + Brent YTM solver; linear-interpolated `ZeroCurve`; analytic Macaulay/modified duration, convexity, and DV01.
5. **Vectorized Batch, Demand Overlay & Web (`batch.py`, `elasticity.py`, `web.py`)**: Contiguous `float64` NumPy matrix kernel matching `Decimal` within `1e-9` relative error, a non-valuation NumPy log-log/arc demand elasticity module, and a stdlib `http.server` UI.
