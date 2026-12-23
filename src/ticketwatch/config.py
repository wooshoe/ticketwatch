"""Load and validate global settings and per-event YAML before any network access."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

ROOT = Path(__file__).resolve().parents[2]
PROVIDERS = {"discovery_api", "generic_html", "reference_only"}
EVENT_ID_RE = re.compile(r"^[a-z0-9_]{3,64}$")


class ConfigError(ValueError):
    pass


@dataclass
class EventConfig:
    event_id: str
    event_name: str
    enabled: bool
    timezone: str
    start_date: dt.date
    end_date: dt.date
    monitoring_start: dt.date
    monitoring_end: dt.date
    provider: str
    source_currency: str
    display_currencies: list
    quantity: int
    approved_domains: list
    short_name: str = ""
    official_url: str = ""
    ticket_url: str = ""
    location: str = ""
    year: int = 0
    provider_options: dict = field(default_factory=dict)
    known_ticket_urls: list = field(default_factory=list)
    group_sizes: list = field(default_factory=lambda: [1, 2])
    categories: list = field(default_factory=list)
    target_prices: dict = field(default_factory=dict)
    reference_observations: dict = field(default_factory=dict)
    monitor: dict = field(default_factory=dict)
    notifications: dict = field(default_factory=dict)

    def is_active(self, today: dt.date) -> bool:
        return self.enabled and self.monitoring_start <= today <= self.monitoring_end

    def domain_approved(self, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in self.approved_domains)

    @property
    def days(self) -> int:
        return (self.end_date - self.start_date).days + 1


def _date(value, name, errors):
    try:
        return dt.date.fromisoformat(str(value))
    except Exception:
        errors.append(f"{name} must be YYYY-MM-DD, got {value!r}")
        return dt.date(1970, 1, 1)


def validate_event(raw: dict, source: str = "") -> EventConfig:
    errors: list[str] = []
    if not isinstance(raw, dict):
        raise ConfigError(f"{source}: event file must be a mapping")
    for req in ("event_id", "event_name", "timezone", "start_date", "end_date", "provider",
                "source_currency", "approved_domains"):
        if req not in raw:
            errors.append(f"missing required field '{req}'")
    if errors:
        raise ConfigError(f"{source}: " + "; ".join(errors))

    eid = str(raw["event_id"])
    if not EVENT_ID_RE.match(eid):
        errors.append("event_id must be lowercase letters, digits or underscores")
    try:
        ZoneInfo(raw["timezone"])
    except (ZoneInfoNotFoundError, ValueError):
        errors.append(f"unknown timezone {raw['timezone']!r}")
    start = _date(raw["start_date"], "start_date", errors)
    end = _date(raw["end_date"], "end_date", errors)
    if end < start:
        errors.append("end_date is before start_date")
    mstart = _date(raw.get("monitoring_start", raw["start_date"]), "monitoring_start", errors)
    mend = _date(raw.get("monitoring_end", raw["end_date"]), "monitoring_end", errors)
    if raw["provider"] not in PROVIDERS:
        errors.append(f"provider must be one of {sorted(PROVIDERS)}")
    cur = str(raw["source_currency"]).upper()
    if not re.match(r"^[A-Z]{3}$", cur):
        errors.append("source_currency must be a 3-letter code")
    domains = raw.get("approved_domains") or []
    if not domains:
        errors.append("approved_domains must not be empty")
    qty = raw.get("quantity", 2)
    if not isinstance(qty, int) or qty < 1 or qty > 20:
        errors.append("quantity must be an integer 1-20")

    cfg = EventConfig(
        event_id=eid, event_name=str(raw["event_name"]), enabled=bool(raw.get("enabled", False)),
        timezone=raw["timezone"], start_date=start, end_date=end,
        monitoring_start=mstart, monitoring_end=mend, provider=raw["provider"],
        source_currency=cur,
        display_currencies=[str(c).upper() for c in raw.get("display_currencies", [cur])],
        quantity=qty, approved_domains=[str(d).lower() for d in domains],
        short_name=str(raw.get("short_name") or raw["event_name"]),
        official_url=raw.get("official_url", ""), ticket_url=raw.get("ticket_url", ""),
        location=raw.get("location", ""), year=int(raw.get("year", start.year)),
        provider_options=raw.get("provider_options") or {},
        known_ticket_urls=raw.get("known_ticket_urls") or [],
        group_sizes=raw.get("group_sizes") or [1, 2],
        categories=raw.get("categories") or [],
        target_prices=raw.get("target_prices") or {},
        reference_observations=raw.get("reference_observations") or {},
        monitor=raw.get("monitor") or {},
        notifications=raw.get("notifications") or {"telegram": True, "email": True},
    )
    for url in [cfg.official_url, cfg.ticket_url, *cfg.known_ticket_urls]:
        if url and not url.startswith("https://"):
            errors.append(f"URL must use https: {url}")
        elif url and not cfg.domain_approved(url):
            errors.append(f"URL not on an approved domain: {url}")
    if cfg.provider == "generic_html" and cfg.provider_options.get("page_access_permitted"):
        if not cfg.provider_options.get("permission_note"):
            errors.append("generic_html with page_access_permitted needs a permission_note")
    if errors:
        raise ConfigError(f"{source}: " + "; ".join(errors))
    return cfg


def load_settings(root: Path = ROOT) -> dict:
    with open(root / "config" / "settings.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_events(root: Path = ROOT, event_filter: str | None = None) -> list[EventConfig]:
    events, seen = [], set()
    for path in sorted((root / "config" / "events").glob("*.yaml")):
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        cfg = validate_event(raw, path.name)
        if cfg.event_id in seen:
            raise ConfigError(f"duplicate event_id {cfg.event_id}")
        seen.add(cfg.event_id)
        if event_filter and cfg.event_id != event_filter:
            continue
        events.append(cfg)
    if event_filter and not events:
        raise ConfigError(f"no event with id {event_filter!r}")
    return events
