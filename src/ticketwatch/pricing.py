"""Native-currency price calculations with Decimal. Rounding happens for display only."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from .models import Offer, PaymentPlan

CENT = Decimal("0.01")
DATE_SET_DAYS = {"weekend": 3, "fri+sat": 2, "sat+sun": 2, "fri+sun": 2, "fri": 1, "sat": 1, "sun": 1}


def q(v: Optional[Decimal]) -> Optional[Decimal]:
    return None if v is None else v.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class FeeModel:
    """Fee structure learned from a verified checkout breakdown."""
    fixed_per_ticket: Decimal
    service_ratio: Decimal
    tax_rate: Decimal
    source: str

    def estimate_total(self, base: Decimal) -> Decimal:
        subtotal = base + self.fixed_per_ticket + base * self.service_ratio
        return subtotal * (Decimal("1") + self.tax_rate)


def fee_model_from(offer: Offer) -> Optional[FeeModel]:
    if offer.base is None or offer.tax is None or not offer.fees or offer.base == 0:
        return None
    if any(v is None for v in offer.fees.values()):
        return None
    service = sum((v for k, v in offer.fees.items() if "service" in k.lower()), Decimal("0"))
    fixed = sum((v for k, v in offer.fees.items() if "service" not in k.lower()), Decimal("0"))
    pre_tax = offer.base + service + fixed
    return FeeModel(fixed_per_ticket=fixed, service_ratio=service / offer.base,
                    tax_rate=offer.tax / pre_tax, source=f"reference {offer.name}")


def pick_fee_model(offer: Offer, references: list[Offer]) -> Optional[FeeModel]:
    """Same category+date set first, then same category, then any reference."""
    for match in (
        lambda r: r.category == offer.category and r.date_set == offer.date_set,
        lambda r: r.category == offer.category,
        lambda r: True,
    ):
        for r in references:
            if match(r) and r.currency == offer.currency:
                m = fee_model_from(r)
                if m:
                    return m
    return None


@dataclass
class PriceView:
    total: Optional[Decimal]          # per person, native currency
    total_kind: str                   # "verified", "estimated", "face_value_only", "unknown"
    base: Optional[Decimal]
    fees_and_tax: Optional[Decimal]
    per_day: Optional[Decimal]
    group_totals: dict = field(default_factory=dict)  # n -> Decimal
    note: str = ""
    plan_total: Optional[Decimal] = None
    plan_difference: Optional[Decimal] = None


def price_view(offer: Offer, references: list[Offer], group_sizes: list[int]) -> PriceView:
    order_fees = offer.order_fees or {}
    order_total = None
    if order_fees and all(v is not None for v in order_fees.values()):
        order_total = sum(order_fees.values(), Decimal("0"))
    incomplete_order_fees = bool(order_fees) and order_total is None

    if offer.total is not None:
        total, kind, base = offer.total, "verified", offer.base
        note = ""
    elif offer.price_min is not None:
        base = offer.price_min
        model = pick_fee_model(offer, references)
        if model:
            total, kind = model.estimate_total(base), "estimated"
            note = f"estimated: face value + fees/tax modelled from {model.source}"
        else:
            total, kind = None, "face_value_only"
            note = "face value only; fees and taxes unknown"
    else:
        total, kind, base, note = None, "unknown", None, "price not published"

    if incomplete_order_fees:
        note = (note + "; " if note else "") + "some order fees unknown"
    fees_and_tax = (total - base) if (total is not None and base is not None) else None
    days = DATE_SET_DAYS.get(offer.date_set)
    per_day = (total / days) if (total is not None and days) else None
    groups = {}
    for n in group_sizes:
        if total is None:
            groups[n] = None
        else:
            groups[n] = total * n + (order_total or Decimal("0"))
    plan_total = plan_diff = None
    if isinstance(offer.payment_plan, PaymentPlan):
        plan_total = offer.payment_plan.total_cost()
        if plan_total is not None and total is not None:
            plan_diff = plan_total - total
    return PriceView(total=total, total_kind=kind, base=base, fees_and_tax=fees_and_tax,
                     per_day=per_day, group_totals=groups, note=note,
                     plan_total=plan_total, plan_difference=plan_diff)


def change(previous: Optional[Decimal], current: Optional[Decimal]):
    """Absolute and percentage change. No percentage for missing or zero denominators."""
    if previous is None or current is None:
        return None, None
    diff = current - previous
    pct = None if previous == 0 else (diff / previous * 100)
    return diff, pct
