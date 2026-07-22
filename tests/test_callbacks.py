import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot
import calendar_store as store

CFG = {"telegram": {"group_chat_id": -100}}


def _cb(data, chat=-100):
    return {"update_id": 1, "callback_query": {
        "id": "cbid", "data": data, "from": {"id": 1, "first_name": "爸"},
        "message": {"chat": {"id": chat}}}}


def _wire(monkeypatch, tmp_path):
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "p.json"))
    monkeypatch.setattr(store, "DEFAULT_PATH", str(tmp_path / "e.jsonl"))
    acks, msgs, docs = [], [], []
    monkeypatch.setattr(bot.tg, "answer_callback_query", lambda t, i, x="": acks.append(x) or True)
    monkeypatch.setattr(bot.tg, "send_message", lambda *a, **k: msgs.append(a[2]) or True)
    monkeypatch.setattr(bot.tg, "send_document", lambda *a, **k: docs.append(a[2]) or True)
    return acks, msgs, docs


def test_action_kb_includes_suggest_only_when_present():
    kb0 = bot.action_kb([{"title": "x", "suggest": ""}])
    flat0 = [b["callback_data"] for row in kb0["inline_keyboard"] for b in row]
    assert "apply_suggest" not in flat0 and "confirm" in flat0
    kb1 = bot.action_kb([{"title": "x", "suggest": "y"}])
    flat1 = [b["callback_data"] for row in kb1["inline_keyboard"] for b in row]
    assert "apply_suggest" in flat1


def test_callback_confirm_commits(tmp_path, monkeypatch):
    acks, msgs, _ = _wire(monkeypatch, tmp_path)
    bot.set_pending(-100, [{"date": "2026-07-03", "time": "19:00", "title": "聚餐",
                            "remind_min": 1440}])
    bot.handle_callback(_cb("confirm"), CFG, "TOK", False)
    assert bot.get_pending(-100) is None
    assert store.current_events(str(tmp_path / "e.jsonl"))[0]["title"] == "聚餐"
    assert any("已加入" in m for m in msgs)


def test_callback_cancel_discards(tmp_path, monkeypatch):
    _wire(monkeypatch, tmp_path)
    bot.set_pending(-100, [{"date": "2026-07-03", "time": "", "title": "x", "remind_min": 1440}])
    bot.handle_callback(_cb("cancel"), CFG, "TOK", False)
    assert bot.get_pending(-100) is None
    assert store.current_events(str(tmp_path / "e.jsonl")) == []


def test_callback_export_includes_pending_no_commit(tmp_path, monkeypatch):
    acks, msgs, docs = _wire(monkeypatch, tmp_path)
    captured = {}
    monkeypatch.setattr(bot, "export_files",
                        lambda extra=None: captured.update(n=len(extra or [])) or ("/tmp/a.ics", "/tmp/a.xlsx"))
    bot.set_pending(-100, [{"date": "2026-07-03", "time": "", "title": "x", "remind_min": 1440}])
    bot.handle_callback(_cb("exp_xlsx"), CFG, "TOK", False)
    assert docs == ["/tmp/a.xlsx"]              # only Excel
    assert captured["n"] == 1                    # pending included in file
    assert bot.get_pending(-100) is not None     # NOT committed


def test_callback_apply_suggest(tmp_path, monkeypatch):
    _wire(monkeypatch, tmp_path)
    bot.set_pending(-100, [{"date": "2026-06-23", "time": "", "title": "舊",
                            "suggest": "新", "remind_min": 1440}])
    bot.handle_callback(_cb("apply_suggest"), CFG, "TOK", False)
    p = bot.get_pending(-100)
    assert p[0]["title"] == "新" and p[0]["suggest"] == ""


def test_callback_wrong_chat_ignored(tmp_path, monkeypatch):
    acks, msgs, _ = _wire(monkeypatch, tmp_path)
    bot.set_pending(-100, [{"date": "2026-07-03", "time": "", "title": "x", "remind_min": 1440}])
    bot.handle_callback(_cb("confirm", chat=999), CFG, "TOK", False)
    assert bot.get_pending(-100) is not None  # untouched
    assert msgs == []