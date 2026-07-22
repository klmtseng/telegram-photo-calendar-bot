"""Append-only JSONL calendar ledger.

Single write path: every change is an op record appended to events.jsonl. Current
state is reconstructed by folding ops by event id. Mirrors the serenity_auto ledger
pattern + patrol-robot's single-write-path rule. No in-place edits, no deleted lines.

Op record schema (one JSON object per line):
  {"id": "<8-hex>", "op": "add|update|cancel", "ts": "<iso8601>", "by": "<name>",
   "date": "YYYY-MM-DD", "time": "HH:MM"|"", "title": "...", "remind_min": <int>}
For "update" only the changed fields need be present (merged onto prior state).
For "cancel" only id/op/ts/by are meaningful.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import uuid

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "events.jsonl")


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _new_id() -> str:
    return uuid.uuid4().hex[:8]


# ---------------------------------------------------------------------------
# the ONLY write path
# ---------------------------------------------------------------------------
def append(record: dict, path: str | None = None) -> dict:
    path = path or DEFAULT_PATH
    record.setdefault("ts", _now_iso())
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


# ---------------------------------------------------------------------------
# write helpers (all funnel through append)
# ---------------------------------------------------------------------------
def add_event(date: str, time: str, title: str, by: str = "",
              remind_min: int = 1440, end_time: str = "", path: str | None = None) -> dict:
    import zh
    return append({
        "id": _new_id(), "op": "add", "by": by,
        "date": date, "time": time or "", "end_time": end_time or "",
        "title": zh.to_traditional(title),  # storage is always Traditional Chinese
        "remind_min": int(remind_min),
    }, path)


def update_event(event_id: str, by: str = "", path: str | None = None, **fields) -> dict:
    rec = {"id": event_id, "op": "update", "by": by}
    for k in ("date", "time", "title", "remind_min"):
        if k in fields and fields[k] is not None:
            rec[k] = int(fields[k]) if k == "remind_min" else fields[k]
    return append(rec, path)


def cancel_event(event_id: str, by: str = "", path: str | None = None) -> dict:
    return append({"id": event_id, "op": "cancel", "by": by}, path)


# ---------------------------------------------------------------------------
# read / reconstruct
# ---------------------------------------------------------------------------
def _read_ops(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    ops = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ops.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # tolerate a corrupt line rather than crash the bot
    return ops


def current_events(path: str | None = None) -> list[dict]:
    """Fold the op log into live events, sorted by (date, time)."""
    path = path or DEFAULT_PATH
    state: dict[str, dict] = {}
    for op in _read_ops(path):
        eid = op.get("id")
        if not eid:
            continue
        kind = op.get("op")
        if kind == "add":
            state[eid] = {
                "id": eid, "date": op.get("date", ""), "time": op.get("time", ""),
                "end_time": op.get("end_time", ""),
                "title": op.get("title", ""), "remind_min": int(op.get("remind_min", 1440)),
                "by": op.get("by", ""),
            }
        elif kind == "update" and eid in state:
            for k in ("date", "time", "end_time", "title", "remind_min"):
                if k in op:
                    state[eid][k] = op[k]
        elif kind == "cancel":
            state.pop(eid, None)
    events = list(state.values())
    events.sort(key=lambda e: (e.get("date", ""), e.get("time", "") or "99:99"))
    return events


# ---------------------------------------------------------------------------
# queries
# ---------------------------------------------------------------------------
def _today() -> str:
    return dt.date.today().isoformat()


def list_upcoming(n: int = 10, from_date: str | None = None,
                  path: str | None = None) -> list[dict]:
    start = from_date or _today()
    return [e for e in current_events(path) if e.get("date", "") >= start][:n]


def events_on(date: str, path: str | None = None) -> list[dict]:
    return [e for e in current_events(path) if e.get("date") == date]


def events_between(start: str, end: str, path: str | None = None) -> list[dict]:
    return [e for e in current_events(path) if start <= e.get("date", "") <= end]


def find_by_title(query: str, path: str | None = None) -> list[dict]:
    q = (query or "").strip().lower()
    if not q:
        return []
    return [e for e in current_events(path) if q in e.get("title", "").lower()]
