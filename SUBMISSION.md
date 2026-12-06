Submission Header: Problem 1 – High-Precision Bond Pricing Engine
Candidate Name: Doddaka Vijay Kumar
Roll Number : 23BCE7578
GitHub Repository Link: https://github.com/vijay-0553/yubi-challenge-bond-pricing-engine
Target Commit Hash: ceb786e2d98de143584f2d273bd5eabe809120de

1. Problem Definition
Institutional debt platforms require deterministic, auditable bond valuation across heterogeneous term sheets (bullet, zero-coupon, stubbed, and amortizing), exact day-count and calendar rules, sub-`1e-10` YTM inversion, analytic sensitivities, and high-throughput batching, alongside a separate demand-side elasticity overlay that never alters fair value.

2. Solution Approach with usecase
Users pass a term sheet, settlement date, yield or zero curve, and optional demand series via Python API or CLI (`demo`, `price`, `yield`, `benchmark`):
1. `BondTermSheet` validates dates, frequencies, conventions, and amortization sums.
2. `generate_schedule` builds strictly increasing cash flows backward from maturity with business-day rolls and EOM stepping.
3. `price_from_yield` / `price_from_curve` compute dirty/clean prices and accrued interest in 28-digit `Decimal` with explicit `ROUND_HALF_UP` (`1e-12`).
4. `yield_from_price` solves YTM within `1e-12`; `compute_risk_metrics` returns analytic duration, convexity, and DV01.
5. `price_batch` evaluates `float64` NumPy portfolios; `estimate_elasticity` runs a standalone demand overlay.
Trade-off: `Decimal` prevents float drift at `~0.63 ms` latency, while isolating `float64` to `batch.py` reaches `>114k` bonds/sec within `<1e-9` relative parity.

3. User Interface Design
An offline stdlib `http.server` UI (`python -m bondengine web`) uses a two-column layout. The left panel holds a validated term-sheet form with sample dropdown and price/yield mode toggle. The right panel displays valuation/risk metrics, a collapsible inline SVG price-vs-yield convexity curve, and a sticky cash-flow table (date, coupon, principal, total, year fraction, discount factor, PV, totals row).

4. System Architecture & Technical Approach
- Data Structures: Frozen dataclasses (`BondTermSheet`, `CashFlow`, `Schedule`, `PriceResult`, `RiskMetrics`) enforce immutability; `PreparedBatch` packs padded `(N, M_max)` contiguous `float64` arrays for SIMD evaluation.
- Pricing Math: Street-convention $PV = \sum_i CF_i (1 + y/f)^{-f t_i}$, where $f \in \{1,2,4,12\}$, $f t_i = w + (i - 1)$, and $w = \text{yf}(t_{\text{settle}}, d_{\text{next}}) / \text{yf}(d_{\text{prev}}, d_{\text{next}})$ (or $f \cdot \text{yf}$ for stubs/zeros; $PV = CF_1 / (1 + y t_1)$ for optional last-period simple yield).
- Accrued Interest: $\text{AI} = C_{\text{period}} \cdot \text{yf}(d_{\text{prev}}, t_{\text{settle}}) / \text{yf}(d_{\text{prev}}, d_{\text{next}})$, ensuring $\text{AI}=0$ on coupon dates and $0 \le \text{AI} \le C_{\text{period}}$; $\text{Clean} = \text{Dirty} - \text{AI}$.
- Solver: Safeguarded Newton-Raphson inside a dynamically expanded bracket $[a, b] \subset (-f, \infty)$, falling back to Brent's method on stalls or out-of-bracket steps.
- Risk Formulas: $D_{\text{Mac}} = \frac{1}{P}\sum_i t_i PV_i$, $D_{\text{Mod}} = \frac{D_{\text{Mac}}}{1+y/f}$, $\text{Conv} = \frac{1}{P(1+y/f)^2}\sum_i t_i(t_i + \frac{1}{f}) PV_i$, $\text{DV01} = P \cdot D_{\text{Mod}} \cdot 10^{-4}$.

5. Invariants, Concurrency & Edge Conditions
`pytest` (69 tests, 1,050 seeded random unseen bonds) proves: YTM round-trip `<1e-10`, par `==100` when `y==c` on coupon dates, yield monotonicity, exact zero-coupon discounting, `Dirty==Clean+AI`, principal sum `==face`, strictly increasing dates, `float64` parity `<1e-9` relative, cross-process determinism, finite-difference risk parity, and elasticity guards (`<3` points, zero variance, non-positive inputs). Stateless `localcontext()` keeps `Decimal` concurrency-safe.

6. Empirical Benchmarks & Performance Metrics
Actual output from `python -m bondengine.benchmark`:
- Environment: Python 3.11.9 | NumPy 1.26.4 | CPUs=8 | Windows-10-10.0.26300-SP0 (`Intel64 Family 6 Model 140 Stepping 2, GenuineIntel`)
- Single-bond Decimal (uncached, `n=1000`): `p50=0.6280 ms`, `p95=0.9405 ms`, `p99=1.5384 ms` | `1,612 bonds/sec`
- Single-bond Decimal (cached schedule, `n=1000`): `p50=0.1965 ms`, `p95=0.3207 ms`, `p99=0.5822 ms`
- Single-bond YTM Solver (`n=200`): `p50=0.6532 ms`, `p95=1.9538 ms`, `p99=2.7267 ms`
- Batch NumPy `float64` (`n=100,000`, `max_cf=190`): `kernel=876.97 ms` | `114,029 bonds/sec` (200-bond prep: `860.16 ms`)

7. Trade-Off Analysis & Scalability Limits
- `Decimal` vs `float64`: `Decimal` prevents rounding drift in accruals/solvers but is ~3.2x slower uncached and ~70x slower than vectorized `float64`.
- Python vs Compiled: Python `date` + `relativedelta` schedule prep takes `~4.3 ms/bond`, bottlenecking 10x unique-bond batches (`1M` schedules) and consuming `2.88 GB` for dense `(1M, 360)` `float64` matrices.
- 10x Remediation: Cache immutable `Schedule` objects per bond ID, replace dense padding with CSR ragged arrays (`np.bincount` / Numba or Rust/PyO3 kernel), and shard across worker processes.

8. AI Assistance Audit Log
- Tools Used: [AI Tool Name & Version]
- Real Bug Encountered & Fixed: In the 1,050-case property test (`RAND-496`), an EOM quarterly bond (`issue=2023-01-31`, `maturity=2025-01-31`, `Preceding`) with synthetic `first_coupon_date=2023-04-28` collided with the backward regular date `2023-04-30` (Sunday), which `Preceding` rolled back onto `2023-04-28`, raising `Non-increasing payment dates after adjustment`. Diagnosis: random stub generation placed a first coupon 2 days before a month-end weekend roll. Fix: preserved strict schedule collision rejection in `schedule.py` and constrained synthetic stubs in tests to `>=7` days from EOM boundaries.
