import copy
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ticketwatch.http import FetchError  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
NOW = "2027-01-04T09:15:00-08:00"
LATER = "2027-01-11T09:15:00-08:00"


def load_fixture(name):
    return json.loads((FIX / name).read_text())


class FakeResponse:
    def __init__(self, data=None, text="", status=200, url=""):
        self._data, self.text, self.status_code, self.url = data, text, status, url

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


class FakeHttp:
    """Routes GETs by URL substring. Values: dict/list (JSON), str (HTML) or Exception."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None, allowed_hosts=None, **kw):
        self.calls.append((url, params))
        for frag, val in self.routes.items():
            if frag in url:
                if isinstance(val, Exception):
                    raise val
                if isinstance(val, str):
                    return FakeResponse(text=val, url=url)
                return FakeResponse(data=copy.deepcopy(val), url=url)
        raise FetchError(f"no route for {url}")


@pytest.fixture
def tmp_root(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    return tmp_path


@pytest.fixture
def settings(tmp_root):
    from ticketwatch.config import load_settings
    return load_settings(tmp_root)


@pytest.fixture
def fvded(tmp_root):
    from ticketwatch.config import load_events
    return load_events(tmp_root, "fvded_2027")[0]


def fx_payload(v="1.3700", d="2027-01-01"):
    return {"observations": [{"d": d, "FXUSDCAD": {"v": v}}]}


def discovery_payload(events):
    return {"_embedded": {"events": events}, "page": {"totalPages": 1, "number": 0}}


def tm_event(name, eid, price=None, code="onsale", date="2027-07-09", url=None,
             presales=None, public_start="2026-11-01T18:00:00Z", currency="CAD"):
    ev = {
        "name": name, "id": eid,
        "url": url or f"https://fvdedinthepark.frontgatetickets.com/event/{eid}",
        "dates": {"start": {"localDate": date}, "status": {"code": code}},
        "sales": {"public": {"startDateTime": public_start}, "presales": presales or []},
    }
    if price is not None:
        ev["priceRanges"] = [{"type": "standard", "currency": currency, "min": price, "max": price}]
    return ev


class Senders:
    def __init__(self, fail_tg=False, fail_email=False):
        self.tg, self.emails = [], []
        self.fail_tg, self.fail_email = fail_tg, fail_email

    def telegram(self, text):
        if self.fail_tg:
            raise RuntimeError("telegram down")
        self.tg.append(text)

    def email(self, subject, html, text, images=()):
        if self.fail_email:
            raise RuntimeError("smtp down")
        self.emails.append((subject, html, text, list(images)))

    def as_dict(self):
        return {"telegram": self.telegram, "email": self.email}
