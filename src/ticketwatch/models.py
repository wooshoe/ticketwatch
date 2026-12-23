"""Normalized data models shared by providers, comparison, storage and reporting."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Optional

STATUSES = (
    "ANNOUNCED", "COMING_SOON", "PRESALE", "AVAILABLE",
    "WAITLIST", "SOLD_OUT", "REMOVED", "UNKNOWN",
)

DATE_SETS = ("weekend", "fri", "sat", "sun", "fri+sat", "sat+sun", "fri+sun", "unknown")
CATEGORIES = ("GA", "GA+", "VIP", "OTHER")


def money(value) -> Optional[Decimal]:
    """Parse a money value to Decimal, or None when missing. Never assumes zero."""
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    text = re.sub(r"[^\d.\-]", "", str(value))
    if not text or text in {"-", "."}:
        return None
    return Decimal(text).quantize(Decimal("0.01"))


def fmt(value: Optional[Decimal], currency: str = "") -> str:
    if value is None:
        return "n/a"
    s = f"{value:,.2f}"
    return f"{currency} {s}".strip()


@dataclass
class PaymentPlan:
    deposit: Optional[Decimal] = None
    installments: list = field(default_factory=list)  # [{"amount": Decimal, "due": "YYYY-MM-DD"}]
    deposit_included_in_installments: bool = False
    plan_fee: Optional[Decimal] = None

    def total_cost(self) -> Optional[Decimal]:
        if not self.installments and self.deposit is None:
            return None
        amounts = [money(i.get("amount")) for i in self.installments]
        if any(a is None for a in amounts):
            return None
        total = sum(amounts, Decimal("0"))
        if self.deposit is not None and not self.deposit_included_in_installments:
            total += self.deposit
        if self.plan_fee is not None:
            total += self.plan_fee
        return total


@dataclass
class Offer:
    """One admission offer as observed from a source."""
    event_id: str
    name: str
    category: str
    date_set: str
    status: str
    currency: str
    url: Optional[str] = None
    provider: str = ""
    provider_id: Optional[str] = None
    tier: Optional[str] = None
    price_min: Optional[Decimal] = None      # face value range from the source
    price_max: Optional[Decimal] = None
    base: Optional[Decimal] = None           # full breakdown when the source provides it
    fees: dict = field(default_factory=dict)  # name -> Decimal (per ticket)
    order_fees: dict = field(default_factory=dict)  # name -> Decimal (per order, counted once)
    tax: Optional[Decimal] = None
    total: Optional[Decimal] = None
    sale_start: Optional[str] = None
    presales: list = field(default_factory=list)
    payment_plan: Optional[PaymentPlan] = None
    promotions: list = field(default_factory=list)
    observed_at: Optional[str] = None

    @property
    def key(self) -> str:
        """Stable identity across runs: event + date set + category + tier."""
        tier = (self.tier or "standard").lower()
        return f"{self.event_id}|{self.date_set}|{self.category}|{tier}"

    @property
    def comparable_key(self) -> str:
        """Identity that survives tier transitions (early bird -> tier 2)."""
        return f"{self.event_id}|{self.date_set}|{self.category}"

    def listed_price(self) -> Optional[Decimal]:
        """The single comparable native-currency price for change detection."""
        if self.total is not None:
            return self.total
        if self.price_min is not None:
            return self.price_min
        return None

    def to_dict(self) -> dict:
        d = asdict(self)
        return _jsonable(d)


def _jsonable(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    return obj


def offer_from_dict(d: dict) -> Offer:
    plan = d.get("payment_plan")
    pp = None
    if plan:
        pp = PaymentPlan(
            deposit=money(plan.get("deposit")),
            installments=plan.get("installments") or [],
            deposit_included_in_installments=bool(plan.get("deposit_included_in_installments")),
            plan_fee=money(plan.get("plan_fee")),
        )
    return Offer(
        event_id=d["event_id"], name=d["name"], category=d["category"],
        date_set=d["date_set"], status=d["status"], currency=d["currency"],
        url=d.get("url"), provider=d.get("provider", ""), provider_id=d.get("provider_id"),
        tier=d.get("tier"), price_min=money(d.get("price_min")), price_max=money(d.get("price_max")),
        base=money(d.get("base")),
        fees={k: money(v) for k, v in (d.get("fees") or {}).items()},
        order_fees={k: money(v) for k, v in (d.get("order_fees") or {}).items()},
        tax=money(d.get("tax")), total=money(d.get("total")),
        sale_start=d.get("sale_start"), presales=d.get("presales") or [],
        payment_plan=pp, promotions=d.get("promotions") or [],
        observed_at=d.get("observed_at"),
    )


def classify_category(text: str) -> str:
    t = text.upper()
    if "VIP" in t:
        return "VIP"
    if re.search(r"GA\s*\+|GA PLUS|GENERAL ADMISSION\s*\+|GENERAL ADMISSION PLUS", t):
        return "GA+"
    if re.search(r"\bGA\b|GENERAL ADMISSION", t):
        return "GA"
    return "OTHER"


def classify_date_set(text: str) -> str:
    t = text.lower()
    if "weekend" in t or "3-day" in t or "3 day" in t or "three day" in t:
        return "weekend"
    days = [d for d, pat in (("fri", r"\bfri(day)?\b"), ("sat", r"\bsat(urday)?\b"), ("sun", r"\bsun(day)?\b"))
            if re.search(pat, t)]
    if len(days) == 3:
        return "weekend"
    if len(days) == 2:
        return "+".join(days)
    if len(days) == 1:
        return days[0]
    if "2-day" in t or "two day" in t or "2 day" in t:
        return "unknown"
    return "unknown"


def classify_tier(text: str) -> Optional[str]:
    t = text.lower()
    if "early bird" in t:
        return "early bird"
    m = re.search(r"tier\s*(\d+)", t)
    if m:
        return f"tier {m.group(1)}"
    if "presale" in t:
        return "presale"
    if "group" in t or "4-pack" in t or "4 pack" in t:
        return "group"
    if "resale" in t:
        return "resale"
    return None
