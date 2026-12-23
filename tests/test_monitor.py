"""End-to-end runs with mocked sources, temp storage and fake senders."""
import json

from ticketwatch.comparison import compare, empty_state
from ticketwatch.main import run_event, send_test_notifications
from ticketwatch.models import Offer
from ticketwatch.storage import EventStore, safe_cell
from ticketwatch.http import FetchError
from conftest import (LATER, NOW, FakeHttp, Senders, discovery_payload, fx_payload,
                      load_fixture, tm_event)

KEY = {"TICKETMASTER_API_KEY": "k"}
BASE = load_fixture("discovery_baseline.json")["_embedded"]["events"][:3]


def run(fvded, settings, root, events=None, when=NOW, trigger="schedule", mode="check",
        senders=None, http=None, fx=None):
    senders = senders or Senders()
    http = http or FakeHttp({"discovery": discovery_payload(BASE if events is None else events),
                             "bankofcanada": fx or fx_payload()})
    out = []
    s = run_event(fvded, settings, root, mode, trigger, KEY, http, senders.as_dict(), when, out.append)
    return s, senders, out


def store(root):
    return EventStore(root / "data", "fvded_2027")


def test_first_run_baseline_no_release_alerts(fvded, settings, tmp_root):
    s, snd, out = run(fvded, settings, tmp_root)
    assert s["complete"] and s["changes"] == 0
    assert snd.tg == []                      # unchanged references: no Telegram
    assert len(snd.emails) == 1              # weekly report still sent
    subj, html, text, _ = snd.emails[0]
    assert subj == "TicketWatch | FVDED 2027 | Weekly Pricing Report"
    assert "Unlisted (not sold out)" in html and "430.27" in html
    assert any("matches reference" in o for o in out)
    assert len(store(tmp_root).history()) == 3


def test_first_run_reports_new_single_day(fvded, settings, tmp_root):
    sat = tm_event("FVDED 2027 - Saturday GA", "sat1", 149.99, date="2027-07-10")
    s, snd, _ = run(fvded, settings, tmp_root, events=BASE + [sat])
    assert s["changes"] == 1 and "New release" in snd.tg[0] and "Saturday, July 10" in snd.tg[0]
    assert "One CAD" in snd.tg[0] and "Two CAD" in snd.tg[0] and "USD" in snd.tg[0]


def test_baseline_discrepancy_reported(fvded, settings, tmp_root):
    ev = [dict(BASE[0], priceRanges=[{"type": "standard", "currency": "CAD", "min": 339.99, "max": 339.99}])] + BASE[1:]
    _, _, out = run(fvded, settings, tmp_root, events=ev)
    assert any("differs from reference" in o for o in out)


def test_price_increase_then_unchanged_week(fvded, settings, tmp_root):
    run(fvded, settings, tmp_root)
    up = [dict(BASE[0], priceRanges=[{"type": "standard", "currency": "CAD", "min": 349.99, "max": 349.99}])] + BASE[1:]
    s, snd, _ = run(fvded, settings, tmp_root, events=up, when=LATER)
    assert s["changes"] == 1 and "Price increase" in snd.tg[0] and "+20.00" in snd.tg[0]
    assert "Two people pay CAD 40.00 more" in snd.tg[0]
    s3, snd3, _ = run(fvded, settings, tmp_root, events=up, when="2027-01-18T09:15:00-08:00")
    assert s3["changes"] == 0 and snd3.tg == [] and len(snd3.emails) == 1


def test_fx_only_move_no_alert(fvded, settings, tmp_root):
    run(fvded, settings, tmp_root, fx=fx_payload("1.30"))
    s, snd, _ = run(fvded, settings, tmp_root, when=LATER, fx=fx_payload("1.45", "2027-01-08"))
    assert s["changes"] == 0 and snd.tg == []
    assert len(store(tmp_root).fx_history()) == 2


def test_legit_repeated_change_gets_new_id(fvded, settings, tmp_root):
    def priced(p):
        return [dict(BASE[0], priceRanges=[{"type": "standard", "currency": "CAD", "min": p, "max": p}])] + BASE[1:]
    run(fvded, settings, tmp_root)
    run(fvded, settings, tmp_root, events=priced(349.99), when=LATER)
    run(fvded, settings, tmp_root, events=priced(329.99), when="2027-01-18T09:15:00-08:00")
    _, snd, _ = run(fvded, settings, tmp_root, events=priced(349.99), when="2027-01-25T09:15:00-08:00")
    assert len(snd.tg) == 1
    ids = [c["id"] for c in store(tmp_root).changes() if c["kind"] == "PRICE_INCREASE"]
    assert len(ids) == 2 and len(set(ids)) == 2


def test_sold_out_restock_and_announcement(fvded, settings, tmp_root):
    soon = tm_event("FVDED 2027 - Sunday GA", "sun1", 149.99, date="2027-07-11",
                    public_start="2027-03-01T18:00:00Z")
    run(fvded, settings, tmp_root)
    _, snd, _ = run(fvded, settings, tmp_root, events=BASE + [soon], when=LATER)
    assert "Announcement" in snd.tg[0]
    live = dict(soon, sales={"public": {"startDateTime": "2026-12-01T18:00:00Z"}})
    _, snd, _ = run(fvded, settings, tmp_root, events=BASE + [live], when="2027-01-18T09:15:00-08:00")
    assert any("Now available" in t for t in snd.tg)


def test_compare_soldout_restock_directly():
    def o(status):
        return Offer(event_id="e", name="GA", category="GA", date_set="weekend", status=status,
                     currency="CAD", price_min=__import__("decimal").Decimal("10"))
    r1 = compare(empty_state("e"), [o("AVAILABLE")], True, NOW, [])
    r2 = compare(r1.state, [o("SOLD_OUT")], True, LATER, [])
    assert [c.kind for c in r2.changes] == ["SOLD_OUT"]
    r3 = compare(r2.state, [o("AVAILABLE")], True, "2027-01-18T09:15:00-08:00", [])
    assert [c.kind for c in r3.changes] == ["RESTOCK"]


def test_missing_listing_needs_two_complete_runs(fvded, settings, tmp_root):
    run(fvded, settings, tmp_root)
    s, snd, _ = run(fvded, settings, tmp_root, events=BASE[:2], when=LATER)
    assert s["changes"] == 0
    s, snd, _ = run(fvded, settings, tmp_root, events=BASE[:2], when="2027-01-18T09:15:00-08:00")
    assert s["changes"] == 1 and "Listing missing" in snd.tg[0] and "not confirmed" in snd.tg[0]
    assert store(tmp_root).load_state({})["offers"]["fvded_2027|weekend|VIP|standard"]["status"] == "AVAILABLE"


def test_failure_keeps_values_alerts_once_then_recovers(fvded, settings, tmp_root):
    run(fvded, settings, tmp_root)
    before = store(tmp_root).load_state({})
    bad = FakeHttp({"discovery": FetchError("HTTP 403"), "bankofcanada": fx_payload()})
    s, snd, _ = run(fvded, settings, tmp_root, http=bad, when=LATER)
    assert not s["complete"] and s["changes"] == 0
    assert "Monitoring failure" in snd.tg[0]
    after = store(tmp_root).load_state({})
    assert {k: v["price_min"] for k, v in after["offers"].items()} == \
           {k: v["price_min"] for k, v in before["offers"].items()}
    _, snd2, _ = run(fvded, settings, tmp_root, http=bad, when="2027-01-18T09:15:00-08:00")
    assert not any("Monitoring failure" in t for t in snd2.tg)   # alert only on first failure
    _, snd3, _ = run(fvded, settings, tmp_root, when="2027-01-25T09:15:00-08:00")
    assert any("recovered" in t for t in snd3.tg)
    assert store(tmp_root).load_health()["consecutive_failures"] == 0


def test_dry_run_is_side_effect_free(fvded, settings, tmp_root):
    sat = tm_event("FVDED 2027 - Saturday GA", "sat1", 149.99, date="2027-07-10")
    _, snd, out = run(fvded, settings, tmp_root, events=BASE + [sat], mode="dry-run")
    assert snd.tg == [] and snd.emails == []
    assert not (tmp_root / "data").exists() and not (tmp_root / "reports").exists()
    assert any("dry run: would send" in o for o in out)


def test_manual_check_sends_alerts_without_digest(fvded, settings, tmp_root):
    run(fvded, settings, tmp_root)
    sat = tm_event("FVDED 2027 - Saturday GA", "sat1", 149.99, date="2027-07-10")
    _, snd, _ = run(fvded, settings, tmp_root, events=BASE + [sat], when=LATER, trigger="manual")
    assert len(snd.tg) == 1
    assert len(snd.emails) == 1 and "change alert" in snd.emails[0][0]
    assert "Weekly" not in snd.emails[0][0]


def test_per_channel_retry_no_duplicates(fvded, settings, tmp_root):
    run(fvded, settings, tmp_root)
    sat = tm_event("FVDED 2027 - Saturday GA", "sat1", 149.99, date="2027-07-10")
    snd = Senders(fail_tg=True)
    s, snd, _ = run(fvded, settings, tmp_root, events=BASE + [sat], when=LATER, senders=snd)
    assert snd.tg == [] and len(snd.emails) == 1 and s["sent"]["telegram_failed"] == 1
    # Fresh runner: state restored from disk; Telegram retried, email not re-sent for the alert.
    snd2 = Senders()
    _, snd2, _ = run(fvded, settings, tmp_root, events=BASE + [sat], when="2027-01-18T09:15:00-08:00",
                     senders=snd2, trigger="manual")
    assert len(snd2.tg) == 1 and "Saturday" in snd2.tg[0]
    assert snd2.emails == []
    msgs = store(tmp_root).load_messages()
    assert all(c["status"] in ("sent", "skipped") for m in msgs for c in m["channels"].values())


def test_email_failure_retried_next_run(fvded, settings, tmp_root):
    s, snd, _ = run(fvded, settings, tmp_root, senders=Senders(fail_email=True))
    assert s["sent"]["email_failed"] == 1
    _, snd2, _ = run(fvded, settings, tmp_root, when=LATER, trigger="manual")
    assert len(snd2.emails) == 1 and "Weekly Pricing Report" in snd2.emails[0][0]


def test_multiple_events_isolated(tmp_root, settings):
    import yaml
    from ticketwatch.config import load_events
    p = tmp_root / "config/events/example_event.yaml"
    raw = yaml.safe_load(p.read_text())
    raw.update(enabled=True, monitoring_start="2026-12-01")
    p.write_text(yaml.safe_dump(raw))
    events = {e.event_id: e for e in load_events(tmp_root)}
    run(events["fvded_2027"], settings, tmp_root)
    other = tm_event("Example Festival 2027 GA", "ex1", 99, date="2027-08-14",
                     url="https://example.com/tickets/ex1", currency="USD")
    run(events["example_festival_2027"], settings, tmp_root, events=[other])
    a = EventStore(tmp_root / "data", "fvded_2027").load_state({})
    b = EventStore(tmp_root / "data", "example_festival_2027").load_state({})
    assert len(a["offers"]) == 3 and len(b["offers"]) == 1
    assert all(k.startswith("example_festival_2027") for k in b["offers"])


def test_expired_event_skipped_history_kept(fvded, settings, tmp_root):
    run(fvded, settings, tmp_root)
    s, snd, out = run(fvded, settings, tmp_root, when="2027-08-01T09:15:00-07:00")
    assert s.get("skipped") and snd.emails == [] and len(store(tmp_root).history()) == 3


def test_charts_after_two_observations(fvded, settings, tmp_root):
    _, snd, _ = run(fvded, settings, tmp_root)
    assert "Insufficient history" in snd.emails[0][1]
    run(fvded, settings, tmp_root, when=LATER, fx=fx_payload("1.38", "2027-01-08"))
    pngs = sorted(p.name for p in (tmp_root / "reports/fvded_2027").glob("*.png"))
    assert pngs == ["fx.png", "prices.png", "two_person.png"]


def test_csv_formula_injection_neutralized():
    assert safe_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert safe_cell("-12.50") == "-12.50"


def test_html_escaping_in_alerts(fvded, settings, tmp_root):
    run(fvded, settings, tmp_root)
    evil = tm_event("FVDED 2027 - Saturday <script>x</script> GA", "sat1", 149.99, date="2027-07-10")
    _, snd, _ = run(fvded, settings, tmp_root, events=BASE + [evil], when=LATER)
    assert "<script>" not in snd.tg[0] and "&lt;script&gt;" in snd.tg[0]


def test_notification_test_mode():
    out = []
    snd = Senders()
    assert send_test_notifications([], {}, snd.as_dict(), out.append) == 0
    assert "TEST" in snd.tg[0] and snd.emails[0][0].startswith("[TEST]")
    assert send_test_notifications([], {}, {"telegram": None, "email": None}, out.append) == 1


def test_no_secrets_in_committed_data(fvded, settings, tmp_root):
    run(fvded, settings, tmp_root)
    blob = "".join(p.read_text() for p in (tmp_root / "data").rglob("*") if p.is_file())
    assert "apikey" not in blob.lower() and "password" not in blob.lower()
