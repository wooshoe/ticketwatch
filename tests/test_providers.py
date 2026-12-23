import datetime as dt

import pytest

from ticketwatch.http import FetchError, HttpClient
from ticketwatch.providers.discovery_api import DiscoveryApiProvider, normalize_status
from ticketwatch.providers.generic_html import GenericHtmlProvider, parse_html
from conftest import FIX, NOW, FakeHttp, discovery_payload, load_fixture, tm_event

KEY = {"TICKETMASTER_API_KEY": "k"}


def test_discovery_parses_and_filters(fvded, settings):
    http = FakeHttp({"discovery": load_fixture("discovery_baseline.json")})
    res = DiscoveryApiProvider(fvded, settings, http, KEY).fetch(NOW)
    assert res.complete
    names = {o.name: o for o in res.offers}
    assert len(names) == 3  # other festival filtered out by date window
    ga = names["FVDED In The Park 2027 - Weekend General Admission"]
    assert (ga.category, ga.date_set, ga.status, str(ga.price_min)) == ("GA", "weekend", "AVAILABLE", "329.99")
    assert http.calls[0][1]["source"] == "frontgate"


def test_missing_key_is_incomplete(fvded, settings):
    res = DiscoveryApiProvider(fvded, settings, FakeHttp({}), {}).fetch(NOW)
    assert not res.complete and "TICKETMASTER_API_KEY" in res.errors[0]


def test_blocked_or_malformed_is_incomplete(fvded, settings):
    for val in (FetchError("HTTP 403"), "<html>not json</html>"):
        res = DiscoveryApiProvider(fvded, settings, FakeHttp({"discovery": val}), KEY).fetch(NOW)
        assert not res.complete and res.offers == []


def test_unapproved_link_withheld(fvded, settings):
    ev = tm_event("Weekend GA", "x", 1, url="https://scam.example.net/buy")
    res = DiscoveryApiProvider(fvded, settings, FakeHttp({"discovery": discovery_payload([ev])}), KEY).fetch(NOW)
    assert res.offers[0].url is None and "unapproved" in res.warnings[0]


@pytest.mark.parametrize("item,expected", [
    (tm_event("a", "1", code="onsale"), "AVAILABLE"),
    (tm_event("a", "1", code="offsale"), "UNKNOWN"),          # not proof of sell-out
    (tm_event("a", "1", code="canceled"), "REMOVED"),
    (tm_event("a", "1", public_start="2027-03-01T18:00:00Z"), "COMING_SOON"),
    (tm_event("a", "1", presales=[{"name": "Fan presale", "startDateTime": "2027-01-01T00:00:00Z",
                                   "endDateTime": "2027-01-10T00:00:00Z"}]), "PRESALE"),
])
def test_status_normalization(item, expected):
    now = dt.datetime.fromisoformat(NOW)
    assert normalize_status(item, now)[0] == expected


def test_generic_html_refuses_without_permission(fvded, settings):
    fvded.provider = "generic_html"
    http = FakeHttp({})
    res = GenericHtmlProvider(fvded, settings, http, {}).fetch(NOW)
    assert not res.complete and "not permitted" in res.errors[0] and http.calls == []


def test_generic_html_parse(fvded):
    html = (FIX / "generic_page.html").read_text()
    offers = parse_html(html, fvded, {}, NOW, "https://fvdedinthepark.frontgatetickets.com/")
    by = {o.name: o for o in offers}
    assert by["Saturday GA"].status == "AVAILABLE" and by["Saturday GA"].date_set == "sat"
    assert by["Saturday GA"].url.endswith("/event/sat-ga")
    assert by["Weekend VIP"].status == "SOLD_OUT" and by["Weekend VIP"].url is None
    assert by["Sunday GA+"].price_min is None and by["Sunday GA+"].status == "COMING_SOON"
    assert len(offers) == 3


def test_generic_html_invalid_html_is_safe(fvded):
    assert parse_html("<div class='ticket'><<<>>", fvded, {}, NOW, "https://fvdedinthepark.com/") == []


class _Resp:
    def __init__(self, status, headers=None, url="https://app.ticketmaster.com/x"):
        self.status_code, self.headers, self.url = status, headers or {}, url


class _Session:
    def __init__(self, seq):
        self.seq, self.headers, self.calls = list(seq), {}, 0

    def get(self, url, **kw):
        self.calls += 1
        item = self.seq.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_http_retries_then_succeeds(settings):
    import requests
    sess = _Session([requests.Timeout(), _Resp(503), _Resp(200)])
    delays = []
    c = HttpClient(settings, session=sess, sleep=delays.append)
    assert c.get("https://app.ticketmaster.com/x", allowed_hosts=["app.ticketmaster.com"]).status_code == 200
    assert delays == [2, 4]


def test_http_redirect_to_unapproved_host_blocked(settings):
    sess = _Session([_Resp(302, {"Location": "https://evil.example.net/"})] * 4)
    c = HttpClient(settings, session=sess, sleep=lambda s: None)
    with pytest.raises(FetchError, match="unapproved"):
        c.get("https://app.ticketmaster.com/x", allowed_hosts=["app.ticketmaster.com"])


def test_http_4xx_not_retried_and_key_redacted(settings):
    sess = _Session([_Resp(401, url="https://app.ticketmaster.com/x?apikey=SECRET123")])
    c = HttpClient(settings, session=sess, sleep=lambda s: None)
    with pytest.raises(FetchError) as ei:
        c.get("https://app.ticketmaster.com/x")
    assert "SECRET123" not in str(ei.value) and sess.calls == 1
