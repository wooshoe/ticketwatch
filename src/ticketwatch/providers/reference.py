"""Manually verified reference observations (from config), kept separate from live data."""
from __future__ import annotations

from ..config import EventConfig
from ..models import Offer, money
from .base import Provider, ProviderResult


def reference_offers(event: EventConfig) -> list[Offer]:
    ref = event.reference_observations or {}
    offers = []
    for o in ref.get("offers", []):
        offers.append(Offer(
            event_id=event.event_id, name=o["name"], category=o["category"],
            date_set=o.get("date_set", "weekend"), tier=o.get("tier"),
            status="AVAILABLE", currency=event.source_currency, url=o.get("url"),
            provider="reference", base=money(o.get("base")),
            fees={k: money(v) for k, v in (o.get("fees") or {}).items()},
            tax=money(o.get("tax")), total=money(o.get("total")),
            observed_at=ref.get("observed_at"),
        ))
    return offers


class ReferenceOnlyProvider(Provider):
    """Offline provider: reports only the configured reference observations."""
    name = "reference_only"

    def fetch(self, observed_at: str) -> ProviderResult:
        return ProviderResult(offers=reference_offers(self.event), complete=True,
                              sources_checked=["reference_observations"])
