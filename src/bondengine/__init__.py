"""High-precision fixed-income bond pricing, risk, batch, and demand elasticity engine."""

from .calendar import (
    BusinessDayConvention,
    add_months,
    adjust_date,
    is_business_day,
    is_end_of_month,
    normalize_business_day_convention,
)
from .daycount import DayCountConvention, normalize_day_count, year_fraction
from .elasticity import (
    ElasticityError,
    ElasticityResult,
    PriceAdjustmentSuggestion,
    arc_elasticity,
    estimate_elasticity,
    log_log_elasticity,
    suggest_price_adjustment,
)
from .pricing import (
    PriceResult,
    ZeroCurve,
    ZeroCurvePoint,
    accrued_interest,
    price_from_curve,
    price_from_yield,
    yield_from_price,
)
from .risk import RiskMetrics, compute_risk_metrics
from .schedule import CashFlow, Schedule, generate_schedule
from .termsheet import BondTermSheet, BondValidationError, validate_settlement

__all__ = [
    "BondTermSheet",
    "BondValidationError",
    "BusinessDayConvention",
    "CashFlow",
    "DayCountConvention",
    "ElasticityError",
    "ElasticityResult",
    "PriceAdjustmentSuggestion",
    "PriceResult",
    "RiskMetrics",
    "Schedule",
    "ZeroCurve",
    "ZeroCurvePoint",
    "accrued_interest",
    "add_months",
    "adjust_date",
    "arc_elasticity",
    "compute_risk_metrics",
    "estimate_elasticity",
    "generate_schedule",
    "is_business_day",
    "is_end_of_month",
    "log_log_elasticity",
    "normalize_business_day_convention",
    "normalize_day_count",
    "price_from_curve",
    "price_from_yield",
    "suggest_price_adjustment",
    "validate_settlement",
    "year_fraction",
    "yield_from_price",
]
