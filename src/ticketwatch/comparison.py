"""Compare a new observation with verified history and produce structured changes."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Optional
from urllib.parse import urlparse

from .models import Offer, offer_from_dict
from .pricing import change

ACTIONABLE = {
    "NEW_RELEASE", "ANNOUNCEMENT", "PRESALE", "NEW_TIER", "NOW_AVAILABLE", "PRICE_INCREASE",
    "PRICE_DECREASE", "FEE_CHANGE", "SOLD_OUT", "RESTOCK", "SALE_DATE_CHANGE", "PROMOTION",
    "PAYMENT_PLAN_CHANGE", "REMOVED", "PROVIDER_CHANGE", "LISTING_MISSING",
}
MISSING_RUNS_BEFORE_REPORT = 2


@dataclass
class Change:
    id: str
    seq: int
    observed_at: str
    event_id: str
    key: str
    kind: str
    name: str
    category: str
    date_set: str
    currency: str
    previous_price: Optional[str] = None
    current_price: Optional[str] = None
    previous_status: Optional[str] = None
    current_status: Optional[str] = None
    url: Optional[str] = None
    detail: str = ""

    def to_dict(self):
        return asdict(self)


@dataclass
class ComparisonResult:
    state: dict
    changes: list[Change] = field(default_factory=list)
    baseline_notes: list[str] = field(default_factory=list)
    first_run: bool = False


def empty_state(event_id: str) -> dict:
    return {"event_id": event_id, "initialized": False, "observation_seq": 0,
            "last_success": None, "offers": {}}


def _host(url):
    return (urlparse(url).hostname or "") if url else ""


def _components(o: Offer):
    return (o.base, tuple(sorted(o.fees.items())), o.tax, tuple(sorted(o.order_fees.items())))


def _plan_sig(o: Offer):
    if not o.payment_plan:
        return None
    p = o.payment_plan
    return (str(p.deposit), str(p.plan_fee), p.deposit_included_in_installments,
            tuple((str(i.get("amount")), i.get("due")) for i in p.installments))


def compare(state: dict, offers: list[Offer], complete: bool, observed_at: str,
            references: list[Offer]) -> ComparisonResult:
    state = {**state, "offers": dict(state.get("offers", {}))}
    seq = int(state.get("observation_seq", 0)) + 1
    state["observation_seq"] = seq
    first_run = not state.get("initialized")
    res = ComparisonResult(state=state, first_run=first_run)
    event_id = state["event_id"]

    def add(kind, offer: Offer, detail="", prev: Optional[Offer] = None):
        res.changes.append(Change(
            id=f"{event_id}|{offer.key}|{kind}|{seq}", seq=seq, observed_at=observed_at,
            event_id=event_id, key=offer.key, kind=kind, name=offer.name,
            category=offer.category, date_set=offer.date_set, currency=offer.currency,
            previous_price=str(prev.listed_price()) if prev and prev.listed_price() is not None else None,
            current_price=str(offer.listed_price()) if offer.listed_price() is not None else None,
            previous_status=prev.status if prev else None, current_status=offer.status,
            url=offer.url, detail=detail))

    seen_keys = set()
    comparable_seen = {offer_from_dict(v).comparable_key: k for k, v in state["offers"].items()}
    ref_by_comp = {r.comparable_key: r for r in references}

    for offer in offers:
        seen_keys.add(offer.key)
        stored = state["offers"].get(offer.key)
        if stored is None:
            if first_run and offer.comparable_key in ref_by_comp:
                ref = ref_by_comp[offer.comparable_key]
                live = offer.listed_price()
                ref_val = ref.total if offer.total is not None else ref.base
                if live is not None and ref_val is not None and live != ref_val:
                    res.baseline_notes.append(
                        f"{offer.name}: live {live} {offer.currency} differs from reference "
                        f"{ref_val} (reference {'total' if offer.total is not None else 'base'})")
                else:
                    res.baseline_notes.append(f"{offer.name}: matches reference")
            elif offer.comparable_key in comparable_seen:
                add("NEW_TIER", offer, f"new tier '{offer.tier or 'standard'}'")
            elif offer.status in ("ANNOUNCED", "COMING_SOON"):
                add("ANNOUNCEMENT", offer, f"sale starts {offer.sale_start or 'TBD'}")
            elif offer.status == "PRESALE":
                add("PRESALE", offer)
            elif offer.status == "AVAILABLE":
                add("NEW_RELEASE", offer)
            else:
                add("NEW_RELEASE", offer, f"listed with status {offer.status}")
            entry = offer.to_dict()
            entry.update(first_seen=observed_at, last_verified=observed_at, missing_runs=0)
            state["offers"][offer.key] = entry
            continue

        prev = offer_from_dict(stored)
        # Price change in native currency only (FX moves never trigger alerts).
        p_old, p_new = prev.listed_price(), offer.listed_price()
        if p_old is not None and p_new is not None and p_old != p_new:
            diff, _ = change(p_old, p_new)
            add("PRICE_INCREASE" if diff > 0 else "PRICE_DECREASE", offer, prev=prev)
        elif p_old == p_new and _components(prev) != _components(offer) and offer.base is not None:
            add("FEE_CHANGE", offer, "fee or tax components changed; total unchanged", prev=prev)
        # Status transitions.
        if prev.status != offer.status:
            if offer.status == "SOLD_OUT":
                add("SOLD_OUT", offer, prev=prev)
            elif prev.status == "SOLD_OUT" and offer.status == "AVAILABLE":
                add("RESTOCK", offer, prev=prev)
            elif offer.status == "AVAILABLE":
                add("NOW_AVAILABLE", offer, prev=prev)
            elif offer.status == "PRESALE":
                add("PRESALE", offer, prev=prev)
            elif offer.status == "REMOVED":
                add("REMOVED", offer, "source confirmed removal/cancellation", prev=prev)
            elif offer.status != "UNKNOWN":
                add("ANNOUNCEMENT", offer, f"status {prev.status} -> {offer.status}", prev=prev)
        if prev.sale_start != offer.sale_start and offer.sale_start:
            add("SALE_DATE_CHANGE", offer, f"sale start {prev.sale_start} -> {offer.sale_start}", prev=prev)
        old_pre = {p.get("name") for p in prev.presales}
        new_pre = [p.get("name") for p in offer.presales if p.get("name") not in old_pre]
        if new_pre:
            add("PROMOTION", offer, "new presale/promotion: " + ", ".join(map(str, new_pre)), prev=prev)
        if _plan_sig(prev) != _plan_sig(offer) and offer.payment_plan is not None:
            add("PAYMENT_PLAN_CHANGE", offer, prev=prev)
        if prev.url and offer.url and _host(prev.url) != _host(offer.url):
            add("PROVIDER_CHANGE", offer, f"{_host(prev.url)} -> {_host(offer.url)}", prev=prev)

        entry = offer.to_dict()
        entry.update(first_seen=stored.get("first_seen", observed_at), last_verified=observed_at,
                     missing_runs=0)
        state["offers"][offer.key] = entry

    # Offers not seen this run. Only a complete run counts; never infer removal.
    if complete:
        for key, stored in state["offers"].items():
            if key in seen_keys or stored.get("status") == "REMOVED":
                continue
            stored = dict(stored)
            stored["missing_runs"] = int(stored.get("missing_runs", 0)) + 1
            if stored["missing_runs"] == MISSING_RUNS_BEFORE_REPORT:
                prev = offer_from_dict(stored)
                add("LISTING_MISSING", prev,
                    f"not returned by the source for {MISSING_RUNS_BEFORE_REPORT} complete runs "
                    "(not confirmed removed or sold out)", prev=prev)
            state["offers"][key] = stored

    if complete or offers:
        state["initialized"] = True
    if complete:
        state["last_success"] = observed_at
    return res
