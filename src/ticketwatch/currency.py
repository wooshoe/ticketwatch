"""Free exchange rates from the Bank of Canada Valet API, with history and stale labelling."""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from .http import FetchError

log = logging.getLogger("ticketwatch.fx")
FX_HOSTS = ["www.bankofcanada.ca", "bankofcanada.ca"]


@dataclass
class Rate:
    pair: str            # "CAD/USD" means 1 CAD = rate USD
    rate: Decimal
    source: str
    published: str       # YYYY-MM-DD
    retrieved_at: str
    stale: bool = False

    def label(self) -> str:
        tag = "last known rate" if self.stale else "rate"
        return f"USD estimate, {tag} {self.rate:.4f} USD/CAD ({self.source}, {self.published})"

    def to_row(self) -> dict:
        return {"pair": self.pair, "rate": str(self.rate), "source": self.source,
                "published": self.published, "retrieved_at": self.retrieved_at}


def fetch_cad_usd(http, settings: dict, retrieved_at: str) -> Rate:
    url = settings.get("fx", {}).get("url")
    resp = http.get(url, allowed_hosts=FX_HOSTS)
    data = resp.json()
    obs = (data.get("observations") or [])
    if not obs:
        raise FetchError("Bank of Canada returned no observations")
    last = obs[-1]
    usdcad = Decimal(str(last["FXUSDCAD"]["v"]))  # CAD per 1 USD
    if usdcad <= 0:
        raise FetchError("invalid FX value")
    return Rate(pair="CAD/USD", rate=(Decimal("1") / usdcad).quantize(Decimal("0.000001")),
                source="Bank of Canada FXUSDCAD", published=last["d"], retrieved_at=retrieved_at)


def resolve_rate(http, settings: dict, history: list[dict], retrieved_at: str,
                 offline: bool = False) -> tuple[Optional[Rate], Optional[str]]:
    """Return (rate, warning). Falls back to the last stored rate, labelled stale."""
    warning = None
    if not offline:
        try:
            return fetch_cad_usd(http, settings, retrieved_at), None
        except (FetchError, KeyError, ValueError, ArithmeticError) as e:
            warning = f"FX retrieval failed: {e}"
            log.warning(warning)
    if history:
        last = history[-1]
        rate = Rate(pair=last["pair"], rate=Decimal(last["rate"]), source=last["source"],
                    published=last["published"], retrieved_at=last["retrieved_at"], stale=True)
        stale_days = settings.get("fx", {}).get("stale_after_days", 7)
        try:
            age = (dt.date.fromisoformat(retrieved_at[:10]) - dt.date.fromisoformat(rate.published)).days
            if age > stale_days:
                warning = (warning or "") + f" (last rate is {age} days old)"
        except ValueError:
            pass
        return rate, warning
    return None, warning or "conversion unavailable"


def convert(amount: Optional[Decimal], src: str, dst: str, rate: Optional[Rate]) -> Optional[Decimal]:
    """Convert between CAD and USD using a CAD/USD rate (1 CAD = rate USD)."""
    if amount is None:
        return None
    if src == dst:
        return amount
    if rate is None or rate.rate == 0:
        return None
    if src == "CAD" and dst == "USD":
        return amount * rate.rate
    if src == "USD" and dst == "CAD":
        return amount / rate.rate
    return None


def to_usd(amount: Optional[Decimal], currency: str, rate: Optional[Rate]) -> Optional[Decimal]:
    return convert(amount, currency, "USD", rate)
