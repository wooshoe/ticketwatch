import datetime as dt

import pytest
import yaml

from ticketwatch.config import ConfigError, load_events, validate_event


def base_raw():
    return yaml.safe_load(open(__import__("conftest").ROOT / "config/events/fvded_2027.yaml"))


def test_loads_both_events(tmp_root):
    events = load_events(tmp_root)
    ids = {e.event_id: e for e in events}
    assert ids["fvded_2027"].enabled and not ids["example_festival_2027"].enabled
    assert ids["fvded_2027"].quantity == 2 and ids["fvded_2027"].days == 3


def test_expired_and_disabled_events_inactive(fvded, tmp_root):
    assert fvded.is_active(dt.date(2027, 1, 4))
    assert not fvded.is_active(dt.date(2027, 7, 12))
    example = load_events(tmp_root, "example_festival_2027")[0]
    assert not example.is_active(dt.date(2027, 3, 1))


@pytest.mark.parametrize("mutate,msg", [
    (lambda r: r.pop("timezone"), "missing required field"),
    (lambda r: r.update(timezone="Mars/Base"), "unknown timezone"),
    (lambda r: r.update(end_date="2027-07-01"), "end_date is before"),
    (lambda r: r.update(provider="scrapeit"), "provider must be"),
    (lambda r: r.update(event_id="Bad Id!"), "event_id"),
    (lambda r: r.update(known_ticket_urls=["https://evil.example.net/x"]), "approved domain"),
    (lambda r: r.update(ticket_url="http://fvdedinthepark.frontgatetickets.com/"), "https"),
    (lambda r: r.update(quantity=0), "quantity"),
])
def test_validation_errors(mutate, msg):
    raw = base_raw()
    mutate(raw)
    with pytest.raises(ConfigError, match=msg):
        validate_event(raw, "test")


def test_generic_html_requires_permission_note():
    raw = base_raw()
    raw.update(provider="generic_html", provider_options={"page_access_permitted": True})
    with pytest.raises(ConfigError, match="permission_note"):
        validate_event(raw, "test")


def test_duplicate_event_ids_rejected(tmp_root):
    src = tmp_root / "config/events/fvded_2027.yaml"
    (tmp_root / "config/events/copy.yaml").write_text(src.read_text())
    with pytest.raises(ConfigError, match="duplicate"):
        load_events(tmp_root)


def test_unknown_filter(tmp_root):
    with pytest.raises(ConfigError):
        load_events(tmp_root, "nope")
