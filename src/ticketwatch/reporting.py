"""Telegram texts, weekly HTML/plain-text email reports and PNG charts."""
from __future__ import annotations

import datetime as dt
import html
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from .comparison import Change
from .config import EventConfig
from .currency import Rate, convert
from .models import Offer, fmt, money
from .pricing import PriceView, change, q

EMOJI = {
    "NEW_RELEASE": "🟢", "PRICE_DECREASE": "🟢", "RESTOCK": "🟢", "NOW_AVAILABLE": "🟢",
    "NEW_TIER": "🟢", "PRICE_INCREASE": "🔴", "SOLD_OUT": "🔴", "REMOVED": "🔴",
    "ANNOUNCEMENT": "🟡", "PRESALE": "🟡", "SALE_DATE_CHANGE": "🟡", "PROMOTION": "🟡",
    "FEE_CHANGE": "🔵", "PAYMENT_PLAN_CHANGE": "🔵", "PROVIDER_CHANGE": "🔵",
    "LISTING_MISSING": "🔵", "FAILURE": "⚠️", "RECOVERY": "🔵", "TEST": "🧪",
}
TITLES = {
    "NEW_RELEASE": "New release", "PRICE_DECREASE": "Price decrease", "RESTOCK": "Restock",
    "NOW_AVAILABLE": "Now available", "NEW_TIER": "New tier", "PRICE_INCREASE": "Price increase",
    "SOLD_OUT": "Sold out", "REMOVED": "Removed", "ANNOUNCEMENT": "Announcement",
    "PRESALE": "Presale", "SALE_DATE_CHANGE": "Sale date change", "PROMOTION": "Promotion",
    "FEE_CHANGE": "Fee change", "PAYMENT_PLAN_CHANGE": "Payment plan change",
    "PROVIDER_CHANGE": "Ticket provider change", "LISTING_MISSING": "Listing missing",
}
DAY_INDEX = {"fri": 0, "sat": 1, "sun": 2}
DATE_SET_LABEL = {"weekend": "Weekend", "fri": "Single-day", "sat": "Single-day", "sun": "Single-day",
                  "fri+sat": "Two-day", "sat+sun": "Two-day", "fri+sun": "Two-day"}


def e(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def date_label(event: EventConfig, date_set: str) -> str:
    start = event.start_date
    if date_set == "weekend" or date_set == "unknown":
        end = event.end_date
        if start.month == end.month:
            return f"{start:%B} {start.day}–{end.day}"
        return f"{start:%B} {start.day} – {end:%B} {end.day}"
    days = [start + dt.timedelta(days=DAY_INDEX[d]) for d in date_set.split("+") if d in DAY_INDEX]
    return " + ".join(f"{d:%A, %B} {d.day}" for d in days)


def pacific(ts: Optional[str], tz: str = "America/Los_Angeles") -> str:
    if not ts:
        return "n/a"
    try:
        d = dt.datetime.fromisoformat(ts).astimezone(ZoneInfo(tz))
    except ValueError:
        return ts
    return d.strftime("%b %d, %Y %I:%M %p %Z")


def money_pair(amount: Optional[Decimal], currency: str, rate: Optional[Rate]) -> str:
    if amount is None:
        return "unknown"
    other = "USD" if currency == "CAD" else "CAD"
    conv = convert(amount, currency, other, rate)
    s = f"{currency} {q(amount):,.2f}"
    if conv is not None:
        s += f" ≈ {other} {q(conv):,.2f}"
    return s


def telegram_text(event: EventConfig, ch: Change, offer: Offer, view: PriceView,
                  rate: Optional[Rate], label: str = "") -> str:
    kind_title = TITLES.get(ch.kind, ch.kind.title())
    head = f"{EMOJI.get(ch.kind, '🔵')} <b>TicketWatch | {e(label + kind_title)}</b>"
    tier = f" ({e(offer.tier)})" if offer.tier else ""
    line2 = (f"{e(event.short_name)} · {e(date_label(event, offer.date_set))} · "
             f"{e(offer.name)}{tier} · {e(offer.status.replace('_', ' ').title())}")
    lines = [head, line2]
    cur = offer.currency
    if ch.kind in ("PRICE_INCREASE", "PRICE_DECREASE") and ch.previous_price and ch.current_price:
        prev, now = money(ch.previous_price), money(ch.current_price)
        diff, pct = change(prev, now)
        pct_s = f" ({pct:+.2f}%)" if pct is not None else ""
        lines.append(f"{cur} {prev:,.2f} → {now:,.2f} · {diff:+,.2f}{pct_s}")
        lines.append(f"Two people pay {cur} {abs(diff) * 2:,.2f} {'more' if diff > 0 else 'less'}"
                     + (" (face value)" if offer.total is None else "") + ".")
    if view.base is not None and view.fees_and_tax is not None:
        lines.append(f"{cur} {q(view.base):,.2f} base + {q(view.fees_and_tax):,.2f} fees and taxes"
                     + (" (est.)" if view.total_kind == "estimated" else ""))
    elif view.base is not None:
        lines.append(f"{cur} {q(view.base):,.2f} face value; fees and taxes unknown")
    for n, word in ((1, "One"), (2, "Two")):
        amt = view.group_totals.get(n)
        if amt is not None:
            lines.append(f"{word} {e(money_pair(amt, cur, rate))}")
    if view.total_kind == "estimated":
        lines.append("<i>Totals estimated from the verified fee model.</i>")
    if ch.detail and ch.kind not in ("PRICE_INCREASE", "PRICE_DECREASE"):
        lines.append(e(ch.detail))
    lines.append(f"Observed {e(pacific(ch.observed_at))} (release time may be earlier)")
    if offer.url:
        lines.append(f'<a href="{e(offer.url)}">Official tickets</a>')
    elif event.ticket_url:
        lines.append(f'<a href="{e(event.ticket_url)}">Official tickets</a>')
    return "\n".join(lines)


def failure_text(event: EventConfig, errors: list[str], last_verified: Optional[str]) -> str:
    errs = "\n".join(f"• {e(x)}" for x in errors[:5])
    return (f"⚠️ <b>TicketWatch | Monitoring failure</b>\n{e(event.short_name)}\n{errs}\n"
            f"Last verified: {e(pacific(last_verified))}\n"
            "Previous values are kept; nothing was treated as a sale or price change.\n"
            "Fix: check the GitHub Actions log and the TICKETMASTER_API_KEY secret, then run "
            "the workflow manually with mode=check.")


def recovery_text(event: EventConfig, observed_at: str) -> str:
    return (f"🔵 <b>TicketWatch | Monitoring recovered</b>\n{e(event.short_name)}\n"
            f"Successful check at {e(pacific(observed_at))}.")


# ---------------- Statistics ----------------

def history_stats(history: list[dict]) -> dict:
    """Per comparable admission: original, previous, current, low, high, average."""
    series = defaultdict(list)
    for r in history:
        price = money(r.get("total")) or money(r.get("price_min"))
        if price is None:
            continue
        comp = "|".join(r["key"].split("|")[:3])
        series[comp].append((r["observed_at"], price))
    out = {}
    for comp, pts in series.items():
        pts.sort()
        vals = [p for _, p in pts]
        out[comp] = {
            "original": vals[0], "previous": vals[-2] if len(vals) > 1 else None,
            "current": vals[-1], "low": min(vals), "high": max(vals),
            "average": q(sum(vals, Decimal("0")) / len(vals)), "points": len(vals),
        }
    return out


# ---------------- Charts ----------------

def make_charts(event: EventConfig, history: list[dict], fx_history: list[dict],
                out_dir: Path) -> tuple[list[Path], list[str]]:
    """Return (png paths, notes). One observation -> 'insufficient history' note only."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out_dir.mkdir(parents=True, exist_ok=True)
    paths, notes = [], []
    series = defaultdict(list)
    two = defaultdict(list)
    for r in history:
        price = money(r.get("total")) or money(r.get("price_min"))
        est = money(r.get("estimated_total")) or money(r.get("total"))
        if price is None:
            continue
        t = dt.datetime.fromisoformat(r["observed_at"])
        series[r["name"]].append((t, float(price)))
        if est is not None:
            two[r["name"]].append((t, float(est * 2)))
    obs_times = {r["observed_at"] for r in history}
    if len(obs_times) < 2:
        notes.append("Insufficient history for a trend (fewer than two observations).")
    else:
        for data, title, fname, ylabel in (
            (series, "Listed price over time", "prices.png", f"{event.source_currency} per ticket"),
            (two, "Two-person total over time", "two_person.png", f"{event.source_currency} for two"),
        ):
            if not data:
                continue
            fig, ax = plt.subplots(figsize=(7, 3.4), dpi=110)
            for name, pts in sorted(data.items()):
                pts.sort()
                ax.plot([p[0] for p in pts], [p[1] for p in pts], marker="o", linewidth=1.6, label=name)
            ax.set_title(f"{event.short_name}: {title}", fontsize=11)
            ax.set_ylabel(ylabel)
            ax.grid(alpha=0.3)
            ax.legend(fontsize=8, frameon=False)
            fig.autofmt_xdate()
            fig.tight_layout()
            p = out_dir / fname
            fig.savefig(p)
            plt.close(fig)
            paths.append(p)
    if len(fx_history) >= 2:
        fig, ax = plt.subplots(figsize=(7, 2.6), dpi=110)
        xs = [dt.date.fromisoformat(r["published"]) for r in fx_history]
        ax.plot(xs, [float(r["rate"]) for r in fx_history], marker=".", color="#555")
        ax.set_title("USD per CAD (Bank of Canada)", fontsize=11)
        ax.grid(alpha=0.3)
        fig.autofmt_xdate()
        fig.tight_layout()
        p = out_dir / "fx.png"
        fig.savefig(p)
        plt.close(fig)
        paths.append(p)
    return paths, notes


# ---------------- Weekly email ----------------

def weekly_report(event: EventConfig, offers: list[tuple[Offer, PriceView]], changes: list[Change],
                  stats: dict, rate: Optional[Rate], fx_warning: Optional[str], health: dict,
                  references: list[Offer], chart_names: list[str], chart_notes: list[str],
                  observed_at: str, label: str = "") -> tuple[str, str, str]:
    subject = f"{label}TicketWatch | {event.short_name} | Weekly Pricing Report"
    cur = event.source_currency
    rows_html, rows_txt = [], []
    for offer, view in sorted(offers, key=lambda x: (x[0].date_set, x[0].category, x[0].name)):
        st = stats.get(offer.comparable_key, {})
        prev = st.get("previous")
        now = offer.listed_price()
        diff, pct = change(prev, now)
        chg = "—" if not diff else f"{diff:+,.2f}" + (f" ({pct:+.2f}%)" if pct is not None else "")
        two = view.group_totals.get(2)
        kind = {"verified": "", "estimated": " (est.)", "face_value_only": " (face value)"}.get(view.total_kind, "")
        link = f'<a href="{e(offer.url)}">Buy</a>' if offer.url else ""
        rows_html.append(
            f"<tr><td>{e(offer.name)}</td><td>{e(date_label(event, offer.date_set))}</td>"
            f"<td>{e(offer.status.replace('_', ' ').title())}</td>"
            f"<td align=right>{e(fmt(q(view.base)))}</td><td align=right>{e(fmt(q(view.fees_and_tax)))}</td>"
            f"<td align=right><b>{e(fmt(q(view.total)))}</b>{e(kind)}</td>"
            f"<td align=right>{e(money_pair(two, cur, rate) if two is not None else 'unknown')}</td>"
            f"<td align=right>{e(fmt(q(view.per_day)))}</td><td align=right>{e(chg)}</td>"
            f"<td align=right>{e(fmt(st.get('low')))}</td><td>{link}</td></tr>")
        rows_txt.append(
            f"- {offer.name} [{offer.status}] total {fmt(q(view.total), cur)}{kind}; "
            f"two {money_pair(two, cur, rate) if two is not None else 'unknown'}; change {chg}; "
            f"low {fmt(st.get('low'))}" + (f"; {offer.url}" if offer.url else ""))
    seen_sets = {o.date_set for o, _ in offers}
    for ds, lbl in (("single-day", "Single-day"), ("two-day", "Two-day")):
        has = any(DATE_SET_LABEL.get(s) == lbl for s in seen_sets)
        if not has:
            rows_html.append(f"<tr><td>{lbl}</td><td colspan=10>Unlisted (not sold out)</td></tr>")
            rows_txt.append(f"- {lbl}: Unlisted (not sold out)")

    ch_html = "".join(
        f"<li>{EMOJI.get(c.kind, '')} <b>{e(TITLES.get(c.kind, c.kind))}</b>: {e(c.name)}"
        + (f" {e(c.previous_price)} → {e(c.current_price)}" if c.kind.startswith("PRICE") else "")
        + (f" — {e(c.detail)}" if c.detail else "") + "</li>" for c in changes) or "<li>No changes this week.</li>"
    ch_txt = "\n".join(f"* {TITLES.get(c.kind, c.kind)}: {c.name} {c.detail}".rstrip() for c in changes) or "* No changes this week."

    ref_html = "".join(
        f"<tr><td>{e(r.name)}</td><td align=right>{e(fmt(r.base))}</td>"
        f"<td align=right>{e(fmt(sum((v for v in r.fees.values() if v is not None), Decimal('0'))))}</td>"
        f"<td align=right>{e(fmt(r.tax))}</td><td align=right>{e(fmt(r.total))}</td>"
        f"<td align=right>{e(fmt(r.total * 2 if r.total else None))}</td></tr>" for r in references)
    fx_line = rate.label() if rate else "USD conversion unavailable"
    if fx_warning:
        fx_line += f" — {fx_warning}"
    health_line = (f"Last successful check: {pacific(health.get('last_success'))}. "
                   f"Consecutive failures: {health.get('consecutive_failures', 0)}.")
    charts_html = "".join(f'<p><img src="cid:{e(n)}" alt="{e(n)}" style="max-width:100%"></p>' for n in chart_names)
    notes_html = "".join(f"<p><i>{e(n)}</i></p>" for n in chart_notes)
    html_body = f"""<html><body style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#222">
<h2>{e(event.event_name)} — weekly pricing report</h2>
<p>{e(event.location)} · {e(date_label(event, 'weekend'))}, {event.start_date.year}<br>
Observed {e(pacific(observed_at))}. Weekly sampling can miss short sales; observation time is not release time.</p>
<h3>Changes</h3><ul>{ch_html}</ul>
<h3>Current tickets ({e(cur)}, per person unless noted)</h3>
<table border=1 cellpadding=4 cellspacing=0 style="border-collapse:collapse;font-size:13px">
<tr><th>Ticket</th><th>Dates</th><th>Status</th><th>Base</th><th>Fees+tax</th><th>Total</th>
<th>Two people</th><th>Per day</th><th>Change</th><th>Low</th><th></th></tr>
{''.join(rows_html)}</table>
<p style="font-size:12px">(est.) = face value from the Ticketmaster Discovery API plus fees and tax modelled
from the last manually verified checkout. Verify the exact total at checkout.</p>
<h3>Verified reference ({e(event.reference_observations.get('observed_at', ''))})</h3>
<table border=1 cellpadding=4 cellspacing=0 style="border-collapse:collapse;font-size:13px">
<tr><th>Ticket</th><th>Base</th><th>Fees</th><th>Tax</th><th>Total</th><th>Two people</th></tr>{ref_html}</table>
<h3>Charts</h3>{charts_html}{notes_html}
<h3>Monitoring health</h3><p>{e(health_line)}<br>{e(fx_line)}</p>
<p><a href="{e(event.ticket_url)}">Official tickets</a></p>
</body></html>"""
    text_body = (f"{event.event_name} — weekly pricing report\nObserved {pacific(observed_at)}\n\n"
                 f"CHANGES\n{ch_txt}\n\nCURRENT TICKETS ({cur})\n" + "\n".join(rows_txt) +
                 f"\n\n{chr(10).join(chart_notes)}\nHEALTH\n{health_line}\n{fx_line}\n"
                 f"Official tickets: {event.ticket_url}\n")
    return subject, html_body, text_body
