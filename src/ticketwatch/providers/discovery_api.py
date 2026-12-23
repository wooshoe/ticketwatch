"""Ticketmaster Discovery API adapter (authorized, free key).

The Discovery API covers Ticketmaster, Front Gate, Universe and Ticketmaster Resale.
It returns listings, on-sale and presale windows and face-value price ranges. It does
NOT return fee/tax breakdowns or layaway terms; those come from the reference model and
are labelled as estimates downstream.
"""
from __future__ import annotations

import datetime as dt
import logging

from ..http import FetchError
from ..models import Offer, classify_category, classify_date_set, classify_tier, money
from .base import Provider, ProviderResult

log = logging.getLogger("ticketwatch.discovery")

API_HOSTS = ["app.ticketmaster.com"]


def _parse_time(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def normalize_status(item: dict, now: dt.datetime) -> tuple[str, list[str]]:
    notes: list[str] = []
    code = ((item.get("dates") or {}).get("status") or {}).get("code", "")
    sales = item.get("sales") or {}
    public = sales.get("public") or {}
    pub_start = _parse_time(public.get("startDateTime"))
    tbd = bool(public.get("startTBD") or public.get("startTBA"))
    active_presale = None
    for p in sales.get("presales") or []:
        ps, pe = _parse_time(p.get("startDateTime")), _parse_time(p.get("endDateTime"))
        if ps and pe and ps <= now <= pe:
            active_presale = p.get("name") or "presale"

    if code == "canceled":
        return "REMOVED", ["event marked canceled by source"]
    if code in ("postponed", "rescheduled"):
        notes.append(f"source status: {code}")
    if active_presale:
        return "PRESALE", notes + [f"active presale: {active_presale}"]
    if pub_start and pub_start > now:
        return "COMING_SOON", notes
    if tbd:
        return "ANNOUNCED", notes + ["public sale date TBD"]
    if code == "onsale":
        return "AVAILABLE", notes
    if code == "offsale":
        # Off sale is not proof of sell-out: it can also mean sales ended or paused.
        return "UNKNOWN", notes + ["source reports off sale (not confirmed sold out)"]
    return "UNKNOWN", notes + [f"unrecognized source status {code!r}"]


class DiscoveryApiProvider(Provider):
    name = "discovery_api"

    def fetch(self, observed_at: str) -> ProviderResult:
        result = ProviderResult()
        api_key = self.secrets.get("TICKETMASTER_API_KEY")
        if not api_key:
            result.complete = False
            result.errors.append("TICKETMASTER_API_KEY is not configured")
            return result
        conf = self.settings.get("discovery_api", {})
        opts = self.event.provider_options
        params = {
            "apikey": api_key,
            "keyword": opts.get("keyword", self.event.event_name),
            "size": conf.get("page_size", 50),
            "sort": "date,asc",
        }
        if opts.get("country_code"):
            params["countryCode"] = opts["country_code"]
        if opts.get("source"):
            params["source"] = opts["source"]
        now = dt.datetime.fromisoformat(observed_at)
        page, total_pages, items = 0, 1, []
        while page < total_pages and page < 10:
            params["page"] = page
            try:
                resp = self.http.get(conf.get("base_url"), params=params, allowed_hosts=API_HOSTS)
                data = resp.json()
            except (FetchError, ValueError) as e:
                result.complete = False
                result.errors.append(f"Discovery API page {page}: {e}")
                return result
            result.sources_checked.append(f"discovery_api page {page}")
            items.extend((data.get("_embedded") or {}).get("events") or [])
            total_pages = int((data.get("page") or {}).get("totalPages") or 1)
            page += 1

        for item in items:
            offer = self._to_offer(item, observed_at, now, result)
            if offer:
                result.offers.append(offer)
        return result

    def _in_window(self, item: dict) -> bool:
        local = ((item.get("dates") or {}).get("start") or {}).get("localDate")
        if not local:
            return True  # undated listings are kept and flagged downstream
        try:
            d = dt.date.fromisoformat(local)
        except ValueError:
            return True
        return self.event.start_date <= d <= self.event.end_date

    def _to_offer(self, item: dict, observed_at: str, now, result: ProviderResult):
        if not self._in_window(item):
            return None
        name = item.get("name") or "Unnamed listing"
        status, notes = normalize_status(item, now)
        url = item.get("url")
        if url and not self.event.domain_approved(url):
            result.warnings.append(f"unapproved destination for '{name}': {url} (link withheld)")
            url = None
        ranges = item.get("priceRanges") or []
        std = next((r for r in ranges if r.get("type") == "standard"), ranges[0] if ranges else None)
        currency = (std or {}).get("currency", self.event.source_currency).upper()
        sales = item.get("sales") or {}
        presales = [
            {"name": p.get("name"), "start": p.get("startDateTime"), "end": p.get("endDateTime")}
            for p in sales.get("presales") or []
        ]
        return Offer(
            event_id=self.event.event_id, name=name,
            category=classify_category(name), date_set=classify_date_set(name),
            tier=classify_tier(name), status=status, currency=currency, url=url,
            provider=self.name, provider_id=item.get("id"),
            price_min=money((std or {}).get("min")), price_max=money((std or {}).get("max")),
            sale_start=(sales.get("public") or {}).get("startDateTime"),
            presales=presales, promotions=notes, observed_at=observed_at,
        )
