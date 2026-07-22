#!/usr/bin/env python3
"""Proactive reminders — cron entry point.

Scans live events and pushes a nudge to the family group when an event's reminder
window is due. Dedups via data/.reminded so a given (event, schedule) only fires once.

Run from cron, e.g.:
  0 8 * * *  cd /path/to/telegram-photo-calendar-bot && python3 reminders.py
  0 * * * *  cd /path/to/telegram-photo-calendar-bot && python3 reminders.py
"""
from __future__ import annotations

import datetime as dt
import os

import yaml

import calendar_store as store
import telegram_io as tg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")
REMINDED_PATH = os.path.join(BASE_DIR, "data", ".reminded")

_WD = ["一", "二", "三", "四", "五", "六", "日"]


def _load_reminded() -> set[str]:
    if not os.path.exists(REMINDED_PATH):
        return set()
    return {ln.strip() for ln in open(REMINDED_PATH) if ln.strip()}


def _mark_reminded(key: str) -> None:
    os.makedirs(os.path.dirname(REMINDED_PATH), exist_ok=True)
    with open(REMINDED_PATH, "a") as f:
        f.write(key + "\n")


def _anchor(event: dict) -> dt.datetime | None:
    """Datetime the reminder counts back from. Timed events anchor on start;
    all-day events anchor on midnight of the day."""
    try:
        d = dt.date.fromisoformat(event["date"])
    except (ValueError, KeyError):
        return None
    t = event.get("time", "")
    if t:
        try:
            hh, mm = map(int, t.split(":"))
            return dt.datetime.combine(d, dt.time(hh, mm))
        except ValueError:
            pass
    return dt.datetime.combine(d, dt.time(0, 0))


def due_reminders(now: dt.datetime, events: list[dict],
                  already: set[str]) -> list[tuple[str, dict]]:
    """Return (dedup_key, event) pairs whose reminder window is open and unsent."""
    out = []
    for e in events:
        anchor = _anchor(e)
        if anchor is None:
            continue
        remind_at = anchor - dt.timedelta(minutes=int(e.get("remind_min", 1440)))
        key = f"{e['id']}|{e.get('date')}|{e.get('time')}|{e.get('remind_min')}"
        if remind_at <= now <= anchor and key not in already:
            out.append((key, e))
    return out


def _fmt(e: dict) -> str:
    d = dt.date.fromisoformat(e["date"])
    return f"{d.month}/{d.day} ({_WD[d.weekday()]}) {e.get('time','')} {e.get('title','')}".strip()


def run_once(token: str, chat_id, dry_run: bool = False,
             now: "dt.datetime | None" = None) -> int:
    """Scan the calendar and push any reminders now due (deduped). Returns count sent.
    Called both by main() (cron entry) and by the bot's loop (periodic)."""
    now = now or dt.datetime.now()
    already = _load_reminded()
    due = due_reminders(now, store.current_events(), already)
    for key, e in due:
        msg = "⏰ 提醒：" + _fmt(e)
        if not dry_run:
            tg.send_message(token, chat_id, msg)
        _mark_reminded(key)
    return len(due)


DIGEST_PATH = os.path.join(BASE_DIR, "data", ".digest_sent")


def daily_digest(token: str, chat_id, dry_run: bool = False, hour: int = 21,
                 now: "dt.datetime | None" = None) -> bool:
    """Once per day at/after `hour`, push tomorrow's schedule so the family can
    confirm the next day's plans. Fires once per day (state in data/.digest_sent)."""
    now = now or dt.datetime.now()
    if now.hour < hour:
        return False
    today = now.date().isoformat()
    try:
        if open(DIGEST_PATH).read().strip() == today:
            return False  # already sent today
    except OSError:
        pass
    tomorrow = (now.date() + dt.timedelta(days=1))
    evs = store.events_on(tomorrow.isoformat())
    head = f"🌙 明天 {tomorrow.month}/{tomorrow.day} ({_WD[tomorrow.weekday()]}) 的行程:"
    if evs:
        body = "\n".join("• " + _fmt(e) for e in evs)
    else:
        body = "（明天沒有排定的行程 🎉）"
    if not dry_run:
        tg.send_message(token, chat_id, head + "\n" + body)
    os.makedirs(os.path.dirname(DIGEST_PATH), exist_ok=True)
    with open(DIGEST_PATH, "w") as f:
        f.write(today)
    return True


def main() -> int:
    cfg = yaml.safe_load(open(CONFIG_PATH, encoding="utf-8")) or {}
    tcfg = cfg.get("telegram", {})
    token = tg.load_token(cfg, base_dir=BASE_DIR)
    chat_id = tcfg.get("group_chat_id")
    dry_run = bool(tcfg.get("dry_run"))
    if not token or not chat_id:
        print("reminders: not configured (token / group_chat_id missing)")
        return 1
    n = run_once(token, chat_id, dry_run)
    print(f"reminders: {n} sent" + (" (dry-run)" if dry_run else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
