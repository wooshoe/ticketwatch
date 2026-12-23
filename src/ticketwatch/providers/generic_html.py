"""Configurable generic HTML adapter, for sites whose terms permit automated reading.

It refuses to fetch unless the event config sets `page_access_permitted: true` with a
`permission_note`. Selectors come from config, so a new site on a simple layout needs
configuration only. Sites with JavaScript-only pricing or unusual layouts need code.
"""
from __future__ import annotations

from bs4 import BeautifulSoup

from ..http import FetchError
from ..models import Offer, classify_category, classify_date_set, classify_tier, money
from .base import Provider, ProviderResult

STATUS_WORDS = [
    ("sold out", "SOLD_OUT"), ("waitlist", "WAITLIST"), ("presale", "PRESALE"),
    ("coming soon", "COMING_SOON"), ("on sale soon", "COMING_SOON"),
    ("buy", "AVAILABLE"), ("available", "AVAILABLE"), ("select tickets", "AVAILABLE"),
]


def status_from_text(text: str) -> str:
    t = (text or "").lower()
    for word, status in STATUS_WORDS:
        if word in t:
            return status
    return "UNKNOWN"


def parse_html(html: str, event, opts: dict, observed_at: str, base_url: str) -> list[Offer]:
    soup = BeautifulSoup(html, "html.parser")
    offers = []
    for node in soup.select(opts.get("offer_selector", ".ticket")):
        name_el = node.select_one(opts.get("name_selector", ".ticket-name"))
        if not name_el:
            continue
        name = name_el.get_text(" ", strip=True)
        price_el = node.select_one(opts.get("price_selector", ".ticket-price"))
        status_el = node.select_one(opts.get("status_selector", ".ticket-status"))
        link_el = node.select_one(opts.get("link_selector", "a"))
        url = None
        if link_el and link_el.get("href"):
            from urllib.parse import urljoin
            candidate = urljoin(base_url, link_el["href"])
            url = candidate if event.domain_approved(candidate) else None
        price = money(price_el.get_text(strip=True)) if price_el else None
        offers.append(Offer(
            event_id=event.event_id, name=name, category=classify_category(name),
            date_set=classify_date_set(name), tier=classify_tier(name),
            status=status_from_text(status_el.get_text(" ", strip=True) if status_el else ""),
            currency=event.source_currency, url=url, provider="generic_html",
            price_min=price, price_max=price, observed_at=observed_at,
        ))
    return offers


class GenericHtmlProvider(Provider):
    name = "generic_html"

    def fetch(self, observed_at: str) -> ProviderResult:
        result = ProviderResult()
        opts = self.event.provider_options
        if not opts.get("page_access_permitted"):
            result.complete = False
            result.errors.append(
                "page access not permitted for this event; set page_access_permitted with a "
                "permission_note only after confirming the site's terms allow automated reading")
            return result
        for url in [self.event.ticket_url, *self.event.known_ticket_urls]:
            if not url:
                continue
            try:
                resp = self.http.get(url, allowed_hosts=self.event.approved_domains)
            except FetchError as e:
                result.complete = False
                result.errors.append(str(e))
                continue
            result.sources_checked.append(url)
            result.offers.extend(parse_html(resp.text, self.event, opts, observed_at, url))
        return result
