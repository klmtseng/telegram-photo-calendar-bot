import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import calendar_store as store
import reminders


def test_due_reminders_window():
    # event at 2026-07-03 19:00, remind 60 min before -> due between 18:00 and 19:00
    e = {"id": "x", "date": "2026-07-03", "time": "19:00", "remind_min": 60}
    before = dt.datetime(2026, 7, 3, 17, 0)
    inwin = dt.datetime(2026, 7, 3, 18, 30)
    after = dt.datetime(2026, 7, 3, 19, 30)  # event passed
    assert reminders.due_reminders(before, [e], set()) == []
    assert len(reminders.due_reminders(inwin, [e], set())) == 1
    assert reminders.due_reminders(after, [e], set()) == []


def test_due_reminders_dedup():
    e = {"id": "x", "date": "2026-07-03", "time": "19:00", "remind_min": 60}
    now = dt.datetime(2026, 7, 3, 18, 30)
    due = reminders.due_reminders(now, [e], set())
    key = due[0][0]
    # once that key is marked, it won't fire again
    assert reminders.due_reminders(now, [e], {key}) == []


def test_daily_digest_once_per_day(tmp_path, monkeypatch):
    import datetime as dt
    monkeypatch.setattr(store, "DEFAULT_PATH", str(tmp_path / "e.jsonl"))
    monkeypatch.setattr(reminders, "DIGEST_PATH", str(tmp_path / ".digest"))
    sent = []
    monkeypatch.setattr(reminders.tg, "send_message",
                        lambda tok, cid, msg, **k: sent.append(msg) or True)
    store.add_event("2026-07-03", "19:00", "聚餐", path=str(tmp_path / "e.jsonl"))
    before = dt.datetime(2026, 7, 2, 20, 0)   # before digest hour -> no send
    assert reminders.daily_digest("TOK", -100, hour=21, now=before) is False
    at = dt.datetime(2026, 7, 2, 21, 30)      # tomorrow (7/3) has 聚餐
    assert reminders.daily_digest("TOK", -100, hour=21, now=at) is True
    assert "聚餐" in sent[0] and "明天" in sent[0]
    # same day again -> deduped
    assert reminders.daily_digest("TOK", -100, hour=21, now=at) is False
    assert len(sent) == 1


def test_run_once_sends_and_marks(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DEFAULT_PATH", str(tmp_path / "e.jsonl"))
    monkeypatch.setattr(reminders, "REMINDED_PATH", str(tmp_path / ".reminded"))
    store.add_event("2026-07-03", "19:00", "聚餐", remind_min=60,
                    path=str(tmp_path / "e.jsonl"))
    sent = []
    monkeypatch.setattr(reminders.tg, "send_message",
                        lambda tok, cid, msg, **k: sent.append(msg) or True)
    now = dt.datetime(2026, 7, 3, 18, 30)
    n1 = reminders.run_once("TOK", -100, dry_run=False, now=now)
    assert n1 == 1 and "聚餐" in sent[0]
    # second scan at same time -> deduped, nothing sent
    n2 = reminders.run_once("TOK", -100, dry_run=False, now=now)
    assert n2 == 0 and len(sent) == 1
