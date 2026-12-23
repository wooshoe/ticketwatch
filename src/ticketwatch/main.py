"""TicketWatch command line entry point.

Modes:
  check               live check: save history, send alerts and (scheduled) weekly report
  dry-run             fetch and compare, print results; never writes state or sends messages
  test-notifications  send a labelled test via Telegram and email; touches no history
  status              print monitoring health for each event
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from . import notifications as notify
from .comparison import ACTIONABLE, compare, empty_state
from .config import ROOT, ConfigError, load_events, load_settings
from .currency import resolve_rate
from .http import HttpClient, redact
from .models import offer_from_dict
from .notifications import email as email_mod
from .notifications import telegram as tg_mod
from .pricing import price_view
from .providers import get_provider
from .providers.reference import reference_offers
from .reporting import (failure_text, history_stats, make_charts, recovery_text,
                        telegram_text, weekly_report)
from .storage import EventStore

SECRET_NAMES = ["TICKETMASTER_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_HOST",
                "SMTP_PORT", "SMTP_USERNAME", "SMTP_APP_PASSWORD", "EMAIL_FROM", "EMAIL_TO"]
log = logging.getLogger("ticketwatch")


class RedactingFilter(logging.Filter):
    def __init__(self, secrets: dict):
        super().__init__()
        self.values = [v for k, v in secrets.items() if v and k not in ("SMTP_PORT", "SMTP_HOST")]

    def filter(self, record):
        msg = redact(record.getMessage())
        for v in self.values:
            msg = msg.replace(v, "***")
        record.msg, record.args = msg, ()
        return True


def read_secrets(env=os.environ) -> dict:
    return {k: env.get(k, "").strip() for k in SECRET_NAMES}


def now_iso(tz="America/Los_Angeles") -> str:
    return dt.datetime.now(ZoneInfo(tz)).replace(microsecond=0).isoformat()


def history_rows(offers, views, observed_at, seq):
    rows = []
    for o, v in zip(offers, views):
        d = o.to_dict()
        rows.append({
            "observed_at": observed_at, "seq": seq, "event_id": o.event_id, "key": o.key,
            "name": o.name, "category": o.category, "date_set": o.date_set, "tier": o.tier,
            "status": o.status, "currency": o.currency, "price_min": d["price_min"],
            "price_max": d["price_max"], "base": d["base"], "fees": json.dumps(d["fees"]) if d["fees"] else "",
            "tax": d["tax"], "total": d["total"], "total_kind": v.total_kind,
            "estimated_total": str(v.total) if v.total is not None else "",
            "url": o.url, "provider": o.provider,
        })
    return rows


def run_event(event, settings, root: Path, mode: str, trigger: str, secrets: dict, http,
              senders: dict, observed_at: str, out=print) -> dict:
    """Run one event in isolation. Returns a summary dict."""
    dry = mode == "dry-run"
    store = EventStore(root / settings.get("data_dir", "data"), event.event_id, read_only=dry)
    summary = {"event_id": event.event_id, "complete": False, "changes": 0, "errors": [], "sent": {}}
    today = dt.date.fromisoformat(observed_at[:10])
    if not event.is_active(today):
        out(f"[{event.event_id}] skipped: not enabled or outside monitoring window; history kept")
        summary.update(complete=True, skipped=True)
        return summary

    references = reference_offers(event)
    state = store.load_state(empty_state(event.event_id))
    provider = get_provider(event, settings, http, secrets)
    result = provider.fetch(observed_at)
    if result.complete and not result.offers:
        result.warnings.append(
            "source answered but returned no matching listings; confirm the provider_options "
            "keyword/source match how the event is listed (nothing is treated as removed)")
    for w in result.warnings:
        out(f"[{event.event_id}] review: {w}")
    summary["errors"] = list(result.errors)
    summary["complete"] = result.complete

    cmp = compare(state, result.offers, result.complete, observed_at, references)
    fx_hist = store.fx_history()
    rate, fx_warning = resolve_rate(http, settings, fx_hist, observed_at)

    current = [offer_from_dict(v) for v in cmp.state["offers"].values() if v.get("status") != "REMOVED"]
    views = {o.key: price_view(o, references, event.group_sizes) for o in current}
    seen = [o for o in result.offers]
    seen_views = [price_view(o, references, event.group_sizes) for o in seen]
    actionable = [c for c in cmp.changes if c.kind in ACTIONABLE]
    summary["changes"] = len(actionable)

    out(f"[{event.event_id}] {'complete' if result.complete else 'INCOMPLETE'}; "
        f"{len(result.offers)} offers seen; {len(actionable)} changes; "
        f"FX: {rate.label() if rate else 'unavailable'}")
    for n in cmp.baseline_notes:
        out(f"[{event.event_id}] baseline: {n}")
    for c in actionable:
        out(f"[{event.event_id}] change: {c.kind} {c.name} {c.previous_price or ''} -> {c.current_price or ''} {c.detail}")
    for err in result.errors:
        out(f"[{event.event_id}] error: {err}")

    # Health and failure/recovery alerts.
    health = store.load_health()
    health["last_attempt"] = observed_at
    messages = store.load_messages()
    tg_on = bool(event.notifications.get("telegram", True))
    em_on = bool(event.notifications.get("email", True))
    if not result.complete:
        health["consecutive_failures"] = int(health.get("consecutive_failures", 0)) + 1
        health["last_error"] = "; ".join(result.errors)[:500]
        if not health.get("failure_alerted"):
            text = failure_text(event, result.errors, health.get("last_success"))
            notify.enqueue(messages, notify.new_message(
                f"{event.event_id}|FAILURE|{observed_at}", "failure", observed_at,
                {"telegram_text": text, "subject": f"TicketWatch | {event.short_name} | Monitoring failure",
                 "html": f"<pre>{text}</pre>", "text": text},
                {"telegram": tg_on, "email": em_on}))
            health["failure_alerted"] = True
    else:
        if health.get("failure_alerted"):
            text = recovery_text(event, observed_at)
            notify.enqueue(messages, notify.new_message(
                f"{event.event_id}|RECOVERY|{observed_at}", "recovery", observed_at,
                {"telegram_text": text, "subject": f"TicketWatch | {event.short_name} | Monitoring recovered",
                 "html": f"<pre>{text}</pre>", "text": text},
                {"telegram": tg_on, "email": em_on}))
        health.update(consecutive_failures=0, failure_alerted=False, last_error=None,
                      last_success=observed_at)

    # Change alerts.
    offers_by_key = {o.key: o for o in [*current, *seen]}
    for c in actionable:
        offer = offers_by_key.get(c.key)
        if offer is None:
            continue
        view = views.get(c.key) or price_view(offer, references, event.group_sizes)
        text = telegram_text(event, c, offer, view, rate)
        notify.enqueue(messages, notify.new_message(
            c.id, "alert", observed_at, {"telegram_text": text, "change": c.to_dict()},
            {"telegram": tg_on, "email": em_on}))

    # Weekly report (scheduled runs only; manual checks never repeat the digest).
    report_dir = root / settings.get("reports_dir", "reports") / event.event_id
    all_history = store.history() + ([] if dry else [])
    new_hist = history_rows(seen, seen_views, observed_at, cmp.state["observation_seq"])
    combined_history = all_history + new_hist
    fx_rows = fx_hist + ([rate.to_row()] if rate and not rate.stale else [])
    stats = history_stats(combined_history)
    if trigger == "schedule" and event.notifications.get("weekly_summary", True) and em_on:
        charts, chart_notes = ([], ["Charts are not generated in dry runs."]) if dry else \
            make_charts(event, combined_history, fx_rows, report_dir)
        subject, html_body, text_body = weekly_report(
            event, [(o, views[o.key]) for o in current], actionable, stats, rate, fx_warning,
            health, references, [p.name for p in charts], chart_notes, observed_at)
        notify.enqueue(messages, notify.new_message(
            f"{event.event_id}|WEEKLY|{observed_at[:10]}", "weekly_report", observed_at,
            {"subject": subject, "html": html_body, "text": text_body,
             "images": [str(p.relative_to(root)) for p in charts]},
            {"telegram": False, "email": True}))

    if dry:
        pend = [m["id"] for m in messages if any(ch["status"] == "pending" for ch in m["channels"].values())]
        out(f"[{event.event_id}] dry run: would send {len(pend)} message(s); nothing written or sent")
        return summary

    # Persist BEFORE sending.
    store.save_state(cmp.state)
    store.append_history(new_hist)
    store.append_changes([c.to_dict() for c in cmp.changes])
    if rate and not rate.stale:
        store.append_fx(rate.to_row())
    store.save_health(health)
    store.save_messages(messages)

    summary["sent"] = deliver(messages, senders, observed_at, root, event, out)
    store.save_messages(messages)
    return summary


def deliver(messages, senders, now, root: Path, event, out=print) -> dict:
    sent = {"telegram": 0, "email": 0, "telegram_failed": 0, "email_failed": 0}
    tg = senders.get("telegram")
    if tg:
        s, f = notify.deliver_telegram(messages, tg, now)
        sent["telegram"], sent["telegram_failed"] = s, f
    elif notify.pending(messages, "telegram"):
        out(f"[{event.event_id}] Telegram not configured; messages stay pending")
    em = senders.get("email")
    pend_email = notify.pending(messages, "email")
    if pend_email and em:
        reports = [m for m in pend_email if m["kind"] == "weekly_report"]
        alerts = [m for m in pend_email if m["kind"] == "alert"]
        others = [m for m in pend_email if m["kind"] in ("failure", "recovery")]
        jobs = []
        if reports:
            r = reports[-1]
            extra = "".join(f"<hr>{m['payload']['telegram_text'].replace(chr(10), '<br>')}" for m in alerts)
            html_body = r["payload"]["html"].replace("</body>", f"{extra}</body>") if extra else r["payload"]["html"]
            jobs.append((r["payload"]["subject"], html_body, r["payload"]["text"],
                         r["payload"].get("images", []), [m["id"] for m in reports + alerts]))
        elif alerts:
            body = "<br><hr>".join(m["payload"]["telegram_text"].replace("\n", "<br>") for m in alerts)
            text = "\n\n".join(m["payload"]["telegram_text"] for m in alerts)
            jobs.append((f"TicketWatch | {event.short_name} | {len(alerts)} change alert(s)",
                         f"<html><body>{body}</body></html>", text, [], [m["id"] for m in alerts]))
        for m in others:
            jobs.append((m["payload"]["subject"], m["payload"]["html"], m["payload"]["text"], [], [m["id"]]))
        for subject, html_body, text, images, ids in jobs:
            paths = [root / p for p in images if (root / p).exists()]
            try:
                em(subject, html_body, text, paths)
                notify.mark_email(messages, ids, now, None)
                sent["email"] += 1
            except Exception as e:  # noqa: BLE001
                notify.mark_email(messages, ids, now, str(e))
                sent["email_failed"] += 1
                out(f"[{event.event_id}] email failed: {e}")
    elif pend_email:
        out(f"[{event.event_id}] Email not configured; messages stay pending")
    return sent


def send_test_notifications(events, secrets, senders, out=print) -> int:
    ok = True
    label = events[0].short_name if events else "TicketWatch"
    text = (f"🧪 <b>TicketWatch | TEST</b>\nNotification test for {label}. "
            f"Sent {now_iso()}. This is not a ticket alert.")
    if senders.get("telegram"):
        try:
            senders["telegram"](text)
            out("Telegram test: sent")
        except Exception as e:  # noqa: BLE001
            ok = False
            out(f"Telegram test: FAILED ({e})")
    else:
        ok = False
        out("Telegram test: not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID)")
    if senders.get("email"):
        try:
            senders["email"]("[TEST] TicketWatch notification test",
                             f"<html><body><p>{text.replace(chr(10), '<br>')}</p></body></html>",
                             "TicketWatch notification test. This is not a ticket alert.", [])
            out("Email test: sent")
        except Exception as e:  # noqa: BLE001
            ok = False
            out(f"Email test: FAILED ({e})")
    else:
        ok = False
        out("Email test: not configured (SMTP_* / EMAIL_* secrets)")
    return 0 if ok else 1


def status(events, settings, root: Path, out=print) -> int:
    for ev in events:
        store = EventStore(root / settings.get("data_dir", "data"), ev.event_id, read_only=True)
        h = store.load_health()
        st = store.load_state(empty_state(ev.event_id))
        pend = [m["id"] for m in store.load_messages()
                if any(c["status"] in ("pending", "failed") for c in m["channels"].values())]
        out(f"{ev.event_id}: enabled={ev.enabled} offers={len(st.get('offers', {}))} "
            f"last_success={h.get('last_success')} failures={h.get('consecutive_failures')} "
            f"undelivered={len(pend)} last_error={h.get('last_error')}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ticketwatch")
    p.add_argument("--mode", choices=["check", "dry-run", "test-notifications", "status"], default="dry-run")
    p.add_argument("--event", default="", help="optional event_id filter")
    p.add_argument("--trigger", choices=["schedule", "manual"], default="manual")
    p.add_argument("--root", default=str(ROOT))
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    secrets = read_secrets()
    for h in logging.getLogger().handlers:
        h.addFilter(RedactingFilter(secrets))
    root = Path(args.root)
    try:
        settings = load_settings(root)
        events = load_events(root, args.event or None)
    except (ConfigError, OSError) as e:
        print(f"configuration error: {e}")
        return 3

    senders = {
        "telegram": tg_mod.make_sender(secrets["TELEGRAM_BOT_TOKEN"], secrets["TELEGRAM_CHAT_ID"]),
        "email": email_mod.make_sender(secrets),
    }
    if args.mode == "status":
        return status(events, settings, root)
    if args.mode == "test-notifications":
        return send_test_notifications(events, secrets, senders)

    http = HttpClient(settings)
    observed_at = now_iso(settings.get("report_timezone", "America/Los_Angeles"))
    incomplete = False
    for ev in events:
        try:
            s = run_event(ev, settings, root, args.mode, args.trigger, secrets, http, senders, observed_at)
            incomplete |= not s["complete"] or bool(s["sent"].get("telegram_failed") or s["sent"].get("email_failed"))
        except Exception as e:  # noqa: BLE001 - isolate events from each other
            log.exception("event %s crashed: %s", ev.event_id, e)
            incomplete = True
    return 2 if incomplete else 0


if __name__ == "__main__":
    sys.exit(main())
