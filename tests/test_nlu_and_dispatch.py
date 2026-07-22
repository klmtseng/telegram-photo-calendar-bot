import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot
import calendar_store as store
import nlu


# ---- nlu parsing (claude CLI mocked) ----------------------------------------
def test_nlu_parses_add(monkeypatch):
    fake = ('{"is_calendar": true, "op": "add", "date": "2026-07-01", '
            '"end_date": "", "time": "19:00", "title": "全家聚餐", '
            '"remind_min": 1440, "query": ""}')
    monkeypatch.setattr(nlu, "_call_claude", lambda *a, **k: fake)
    out = nlu.parse("下週三晚上七點全家聚餐", today=dt.date(2026, 6, 27))
    assert out["is_calendar"] and out["op"] == "add"
    assert out["date"] == "2026-07-01" and out["time"] == "19:00"
    assert out["title"] == "全家聚餐"


def test_nlu_offtopic(monkeypatch):
    fake = '{"is_calendar": false, "op": "none"}'
    monkeypatch.setattr(nlu, "_call_claude", lambda *a, **k: fake)
    out = nlu.parse("今天天氣如何", today=dt.date(2026, 6, 27))
    assert out["is_calendar"] is False and out["op"] == "none"


def test_nlu_tolerates_fenced_json(monkeypatch):
    fake = '```json\n{"is_calendar": true, "op": "list"}\n```'
    monkeypatch.setattr(nlu, "_call_claude", lambda *a, **k: fake)
    out = nlu.parse("這週有什麼", today=dt.date(2026, 6, 27))
    assert out["op"] == "list"


def test_nlu_fails_safe_on_backend_error(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("cli down")
    monkeypatch.setattr(nlu, "_call_claude", boom)
    out = nlu.parse("聚餐", today=dt.date(2026, 6, 27))
    assert out["is_calendar"] is False and out["op"] == "none"
    assert "error" in out


def test_nlu_drops_malformed_date(monkeypatch):
    fake = '{"is_calendar": true, "op": "add", "date": "next week", "title": "x"}'
    monkeypatch.setattr(nlu, "_call_claude", lambda *a, **k: fake)
    out = nlu.parse("x", today=dt.date(2026, 6, 27))
    assert out["date"] == ""


# ---- dispatch (executes store ops) ------------------------------------------
CFG = {"behavior": {"off_topic_mode": "decline", "decline_text": "只管行事曆"}}


def test_dispatch_add_then_list(tmp_path):
    p = str(tmp_path / "e.jsonl")
    # 動態日期:寫死日期會過期被 list 濾掉(test-date-drift),用今天+7 天
    import datetime as _dt
    future = (_dt.date.today() + _dt.timedelta(days=7)).isoformat()
    add = {"is_calendar": True, "op": "add", "date": future,
           "time": "19:00", "title": "聚餐", "remind_min": 1440}
    r = bot.dispatch(add, cfg=CFG, store_path=p)
    assert r.startswith("✅")
    lst = bot.dispatch({"is_calendar": True, "op": "list"}, cfg=CFG, store_path=p)
    assert "聚餐" in lst


def test_dispatch_offtopic_decline():
    r = bot.dispatch({"is_calendar": False, "op": "none"}, cfg=CFG)
    assert r == "只管行事曆"


def test_dispatch_offtopic_silent():
    cfg = {"behavior": {"off_topic_mode": "silent"}}
    assert bot.dispatch({"is_calendar": False, "op": "none"}, cfg=cfg) is None


def test_dispatch_cancel(tmp_path):
    p = str(tmp_path / "e.jsonl")
    store.add_event("2026-07-03", "19:00", "聚餐", path=p)
    r = bot.dispatch({"is_calendar": True, "op": "cancel", "query": "聚餐"},
                     cfg=CFG, store_path=p)
    assert r.startswith("🗑️")
    assert store.current_events(p) == []


def test_dispatch_update(tmp_path):
    p = str(tmp_path / "e.jsonl")
    store.add_event("2026-07-03", "19:00", "聚餐", path=p)
    r = bot.dispatch({"is_calendar": True, "op": "update", "query": "聚餐",
                      "time": "20:00"}, cfg=CFG, store_path=p)
    assert r.startswith("✏️")
    assert store.current_events(p)[0]["time"] == "20:00"


def test_dispatch_add_missing_fields():
    r = bot.dispatch({"is_calendar": True, "op": "add", "date": "", "title": ""},
                     cfg=CFG)
    assert "需要" in r
