"""Provider interface: discover -> parse -> normalize, shared by every adapter.

A provider returns a ProviderResult. `complete=False` means some sources failed; the
comparison step then keeps last verified values for anything it could not see, so a
failed check never turns into a sale, removal or price change.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import EventConfig
from ..models import Offer


@dataclass
class ProviderResult:
    offers: list[Offer] = field(default_factory=list)
    complete: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sources_checked: list[str] = field(default_factory=list)


class Provider:
    name = "base"

    def __init__(self, event: EventConfig, settings: dict, http, secrets: dict):
        self.event = event
        self.settings = settings
        self.http = http
        self.secrets = secrets

    def fetch(self, observed_at: str) -> ProviderResult:  # pragma: no cover - interface
        raise NotImplementedError


def get_provider(event: EventConfig, settings: dict, http, secrets: dict) -> Provider:
    from .discovery_api import DiscoveryApiProvider
    from .generic_html import GenericHtmlProvider
    from .reference import ReferenceOnlyProvider

    providers = {
        "discovery_api": DiscoveryApiProvider,
        "generic_html": GenericHtmlProvider,
        "reference_only": ReferenceOnlyProvider,
    }
    return providers[event.provider](event, settings, http, secrets)
