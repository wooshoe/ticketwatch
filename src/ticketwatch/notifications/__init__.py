"""Pending-message queue with independent per-channel delivery tracking.

Messages are saved as pending BEFORE sending and marked sent AFTER, so a crash or a
restart retries only what is unsent and never re-sends a delivered channel.
"""
from __future__ import annotations

import logging
from typing import Callable

log = logging.getLogger("ticketwatch.notify")


def new_message(msg_id: str, kind: str, created_at: str, payload: dict, channels: dict) -> dict:
    return {
        "id": msg_id, "kind": kind, "created_at": created_at, "payload": payload,
        "channels": {name: {"status": "pending" if enabled else "skipped", "attempts": 0,
                            "sent_at": None, "last_error": None}
                     for name, enabled in channels.items()},
    }


def enqueue(messages: list, msg: dict) -> bool:
    """Add a message unless one with the same id exists (duplicate suppression)."""
    if any(m["id"] == msg["id"] for m in messages):
        return False
    messages.append(msg)
    return True


def pending(messages: list, channel: str) -> list:
    return [m for m in messages if m["channels"].get(channel, {}).get("status") in ("pending", "failed")]


def deliver_telegram(messages: list, send: Callable[[str], None], now: str, max_attempts: int = 10):
    sent = failed = 0
    for m in pending(messages, "telegram"):
        ch = m["channels"]["telegram"]
        if ch["attempts"] >= max_attempts:
            continue
        ch["attempts"] += 1
        try:
            send(m["payload"]["telegram_text"])
            ch.update(status="sent", sent_at=now, last_error=None)
            sent += 1
        except Exception as e:  # noqa: BLE001 - each failure recorded per message
            ch.update(status="failed", last_error=str(e)[:300])
            failed += 1
            log.warning("telegram delivery failed for %s: %s", m["id"], e)
    return sent, failed


def mark_email(messages: list, ids: list, now: str, error: str | None):
    for m in messages:
        if m["id"] in ids and "email" in m["channels"]:
            ch = m["channels"]["email"]
            ch["attempts"] += 1
            if error:
                ch.update(status="failed", last_error=error[:300])
            else:
                ch.update(status="sent", sent_at=now, last_error=None)
