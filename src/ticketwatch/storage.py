"""Durable per-event storage in JSON and Excel-compatible CSV, written atomically."""
from __future__ import annotations

import csv
import json
import os
import tempfile
from pathlib import Path
from typing import Iterable

HISTORY_FIELDS = [
    "observed_at", "seq", "event_id", "key", "name", "category", "date_set", "tier", "status",
    "currency", "price_min", "price_max", "base", "fees", "tax", "total", "total_kind",
    "estimated_total", "url", "provider",
]
CHANGE_FIELDS = [
    "id", "seq", "observed_at", "event_id", "key", "kind", "name", "category", "date_set",
    "currency", "previous_price", "current_price", "previous_status", "current_status", "url",
    "detail",
]
FX_FIELDS = ["pair", "rate", "source", "published", "retrieved_at"]
MAX_MESSAGES = 500


def safe_cell(value) -> str:
    """Neutralize spreadsheet formula injection in CSV exports."""
    s = "" if value is None else str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r") and not _is_number(s):
        return "'" + s
    return s


def _is_number(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def atomic_write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class EventStore:
    def __init__(self, data_dir: Path, event_id: str, read_only: bool = False):
        self.dir = Path(data_dir) / event_id
        self.event_id = event_id
        self.read_only = read_only

    # ---- JSON ----
    def _read_json(self, name: str, default):
        p = self.dir / name
        if not p.exists():
            return default
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def _write_json(self, name: str, data):
        if self.read_only:
            return
        atomic_write_text(self.dir / name, json.dumps(data, indent=2, sort_keys=True) + "\n")

    def load_state(self, default):
        return self._read_json("latest.json", default)

    def save_state(self, state):
        self._write_json("latest.json", state)

    def load_health(self):
        return self._read_json("health.json", {"consecutive_failures": 0, "failure_alerted": False,
                                               "last_success": None, "last_attempt": None,
                                               "last_error": None, "missed_sources": []})

    def save_health(self, health):
        self._write_json("health.json", health)

    def load_messages(self) -> list:
        return self._read_json("notifications.json", {"messages": []})["messages"]

    def save_messages(self, messages: list):
        # Keep every unsent message; trim only the oldest fully-delivered ones.
        pending = [m for m in messages if not _fully_done(m)]
        done = [m for m in messages if _fully_done(m)]
        keep = done[-max(0, MAX_MESSAGES - len(pending)):] if len(done) else []
        merged = sorted(pending + keep, key=lambda m: m.get("created_at", ""))
        self._write_json("notifications.json", {"messages": merged})

    # ---- CSV ----
    def _read_csv(self, name: str) -> list[dict]:
        p = self.dir / name
        if not p.exists():
            return []
        with open(p, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def _append_csv(self, name: str, fields: list, rows: Iterable[dict]):
        if self.read_only:
            return
        existing = self._read_csv(name)
        seen_ids = {r.get("id") for r in existing if r.get("id")}
        rows = [r for r in rows if not r.get("id") or r["id"] not in seen_ids]
        if not rows:
            return
        all_rows = existing + [{k: safe_cell(r.get(k)) for k in fields} for r in rows]
        import io
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in all_rows:
            w.writerow({k: r.get(k, "") for k in fields})
        atomic_write_text(self.dir / name, "\ufeff" + buf.getvalue())

    def history(self) -> list[dict]:
        return self._read_csv("history.csv")

    def append_history(self, rows):
        self._append_csv("history.csv", HISTORY_FIELDS, rows)

    def changes(self) -> list[dict]:
        return self._read_csv("changes.csv")

    def append_changes(self, rows):
        self._append_csv("changes.csv", CHANGE_FIELDS, rows)

    def fx_history(self) -> list[dict]:
        return self._read_csv("exchange_rates.csv")

    def append_fx(self, row: dict):
        hist = self.fx_history()
        if hist and hist[-1].get("published") == row.get("published") and hist[-1].get("rate") == row.get("rate"):
            return
        self._append_csv("exchange_rates.csv", FX_FIELDS, [row])


def _fully_done(m: dict) -> bool:
    return all(c.get("status") in ("sent", "skipped") for c in m.get("channels", {}).values())
