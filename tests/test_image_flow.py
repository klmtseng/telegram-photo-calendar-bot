import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot
import calendar_store as store
import nlu


# ---- parse_image (claude CLI mocked) ----------------------------------------
def test_parse_image_returns_events(monkeypatch):
    fake = ('[{"date":"2026-07-03","time":"19:00","title":"family dinner"},'
            '{"date":"2026-07-05","time":"","title":"camping"}]')
    monkeypatch.setattr(nlu, "_call_claude", lambda *a, **k: fake)
    evs = nlu.parse_image("/tmp/x.png", today=dt.date(2026, 6, 27))
    assert len(evs) == 2
    assert evs[0]["date"] == "2026-07-03" and evs[0]["time"] == "19:00"
    assert evs[1]["time"] == ""


def test_parse_image_drops_rows_without_date(monkeypatch):
    fake = '[{"date":"","title":"???"},{"date":"2026-07-05","title":"ok"}]'
    monkeypatch.setattr(nlu, "_call_claude", lambda *a, **k: fake)
    evs = nlu.parse_image("/tmp/x.png", today=dt.date(2026, 6, 27))
    assert len(evs) == 1 and evs[0]["title"] == "ok"


def test_parse_image_empty_on_error(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no vision")
    monkeypatch.setattr(nlu, "_call_claude", boom)
    assert nlu.parse_image("/tmp/x.png", today=dt.date(2026, 6, 27)) == []


# ---- pending store ----------------------------------------------------------
def test_pending_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "pending.json"))
    assert bot.get_pending(123) is None
    bot.set_pending(123, [{"date": "2026-07-03", "time": "", "title": "x"}])
    assert len(bot.get_pending(123)) == 1
    bot.clear_pending(123)
    assert bot.get_pending(123) is None


def test_confirm_cancel_words():
    assert bot.is_confirm("確認") and bot.is_confirm("OK")
    assert bot.is_cancel("取消") and bot.is_cancel("cancel")
    assert not bot.is_confirm("下週三聚餐")


# ---- end-to-end confirm flow (handle_update, no network) --------------------
def _photo_msg(uid, caption="/cal"):
    return {"update_id": uid, "message": {
        "chat": {"id": -100, "type": "group"}, "from": {"id": 1, "first_name": "爸"},
        "message_id": uid, "caption": caption,
        "photo": [{"file_id": "small"}, {"file_id": "big"}]}}


def _text_msg(uid, text):
    return {"update_id": uid, "message": {
        "chat": {"id": -100, "type": "group"}, "from": {"id": 1, "first_name": "爸"},
        "message_id": uid, "text": text,
        "reply_to_message": {"from": {"id": 555}}}}  # reply to bot


CFG = {"telegram": {"group_chat_id": -100}, "trigger": {"mode": "command", "command_prefix": "/cal"},
       "behavior": {"off_topic_mode": "decline", "decline_text": "x"}}


def test_photo_then_confirm_adds_events(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "pending.json"))
    monkeypatch.setattr(store, "DEFAULT_PATH", str(tmp_path / "events.jsonl"))
    # avoid real download + real vision (handle_photo calls parse_image_consensus)
    monkeypatch.setattr(bot.tg, "download_file", lambda *a, **k: True)
    monkeypatch.setattr(bot.nlu, "parse_image_consensus", lambda *a, **k: [
        {"date": "2026-07-03", "time": "19:00", "title": "聚餐", "remind_min": 1440},
        {"date": "2026-07-05", "time": "", "title": "露營", "remind_min": 1440}])

    # photo arrives -> pending set, nothing committed yet
    bot.handle_update(_photo_msg(1), CFG, "TOK", 555, "Bot", "m", 60, True)
    assert len(bot.get_pending(-100)) == 2
    assert store.current_events(str(tmp_path / "events.jsonl")) == []

    # user confirms -> committed
    bot.handle_update(_text_msg(2, "確認"), CFG, "TOK", 555, "Bot", "m", 60, True)
    evs = store.current_events(str(tmp_path / "events.jsonl"))
    assert len(evs) == 2
    assert bot.get_pending(-100) is None


def test_photo_then_cancel_discards(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "pending.json"))
    monkeypatch.setattr(store, "DEFAULT_PATH", str(tmp_path / "events.jsonl"))
    monkeypatch.setattr(bot.tg, "download_file", lambda *a, **k: True)
    monkeypatch.setattr(bot.nlu, "parse_image_consensus", lambda *a, **k: [
        {"date": "2026-07-03", "time": "", "title": "聚餐", "remind_min": 1440}])

    bot.handle_update(_photo_msg(1), CFG, "TOK", 555, "Bot", "m", 60, True)
    bot.handle_update(_text_msg(2, "取消"), CFG, "TOK", 555, "Bot", "m", 60, True)
    assert bot.get_pending(-100) is None
    assert store.current_events(str(tmp_path / "events.jsonl")) == []


def test_photo_caption_triggers():
    msg = _photo_msg(1)["message"]
    assert bot.is_triggered(msg, -100, 555, "Bot", {"mode": "command", "command_prefix": "/cal"})


# ---- bot-suggested corrections (確認 vs 依建議修改) --------------------------
def test_is_apply_suggest():
    assert bot.is_apply_suggest("依建議修改") and bot.is_apply_suggest("採用建議")
    assert not bot.is_apply_suggest("確認")


def test_apply_suggestions_swaps_titles(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "p.json"))
    bot.set_pending(-100, [
        {"date": "2026-06-23", "time": "", "title": "吳崇輝 2366訪間",
         "suggest": "吳崇輝 2306診間", "remind_min": 1440},
        {"date": "2026-06-18", "time": "08:00", "title": "畢業典禮",
         "suggest": "", "remind_min": 1440},
    ])
    bot.handle_update(_text_msg(7, "依建議修改"), CFG, "TOK", 555, "Bot", "m", 60, True)
    p = bot.get_pending(-100)
    assert p[0]["title"] == "吳崇輝 2306診間" and p[0]["suggest"] == ""
    assert p[1]["title"] == "畢業典禮"  # no suggestion -> unchanged


def test_confirm_keeps_original_despite_suggestion(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "p.json"))
    monkeypatch.setattr(store, "DEFAULT_PATH", str(tmp_path / "e.jsonl"))
    bot.set_pending(-100, [{"date": "2026-06-23", "time": "", "title": "原樣",
                            "suggest": "建議版", "remind_min": 1440}])
    bot.handle_update(_text_msg(8, "確認"), CFG, "TOK", 555, "Bot", "m", 60, True)
    evs = store.current_events(str(tmp_path / "e.jsonl"))
    assert evs[0]["title"] == "原樣"  # confirm = keep as-is, ignore suggestion


def test_traditional_chinese_enforced(tmp_path):
    import zh
    if zh._engine() is None:
        return  # opencc unavailable; conversion is best-effort
    # image/edit path (_norm_event)
    assert nlu._norm_event({"date": "2026-06-18", "title": "畢业典礼"})["title"] == "畢業典禮"
    # storage write path (add_event)
    store.add_event("2026-06-28", "", "寰宇放学", path=str(tmp_path / "e.jsonl"))
    assert store.current_events(str(tmp_path / "e.jsonl"))[0]["title"] == "寰宇放學"


def test_reply_to_bot_triggers_in_command_mode():
    msg = _text_msg(1, "確認")["message"]
    assert bot.is_triggered(msg, -100, 555, "Bot", {"mode": "command", "command_prefix": "/cal"})


# ---- export trigger ---------------------------------------------------------
def test_is_export_keywords_and_sentences():
    assert bot.is_export("匯出") and bot.is_export("export") and bot.is_export("下載")
    assert bot.is_export("好,我們把它匯出成 Excel 檔案")  # keyword inside a sentence
    assert not bot.is_export("確認") and not bot.is_export("第1筆改成小洋")


def test_is_export_homophone_typo():
    # 會出 (homophone of 匯出) counts only with a file/format word present
    assert bot.is_export("會出成 Excel 檔案")
    assert bot.is_export("会出 excel")
    assert not bot.is_export("我會出席畢業典禮")  # no file word -> not export
    assert bot.is_export("導出日曆") and bot.is_export("輸出表格")


def test_export_formats_detection():
    assert bot.export_formats("匯出成 Excel 檔案") == (True, False)
    assert bot.export_formats("匯出日曆提醒") == (False, True)
    assert bot.export_formats("匯出") == (True, True)


def test_export_handler_sends_both(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "p.json"))
    monkeypatch.setattr(bot, "export_files", lambda *a, **k: ("/tmp/a.ics", "/tmp/a.xlsx"))
    sent = []
    monkeypatch.setattr(bot.tg, "send_document", lambda *a, **k: sent.append(a[2]) or True)
    monkeypatch.setattr(bot.tg, "send_message", lambda *a, **k: True)
    bot.handle_update(_text_msg(9, "匯出"), CFG, "TOK", 555, "Bot", "m", 60, False)
    assert set(sent) == {"/tmp/a.ics", "/tmp/a.xlsx"}


def test_export_excel_only_from_sentence(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "p.json"))
    monkeypatch.setattr(bot, "export_files", lambda *a, **k: ("/tmp/a.ics", "/tmp/a.xlsx"))
    sent = []
    monkeypatch.setattr(bot.tg, "send_document", lambda *a, **k: sent.append(a[2]) or True)
    monkeypatch.setattr(bot.tg, "send_message", lambda *a, **k: True)
    bot.handle_update(_text_msg(9, "好,我們把它匯出成 Excel 檔案"),
                      CFG, "TOK", 555, "Bot", "m", 60, False)
    assert sent == ["/tmp/a.xlsx"]  # only Excel


def test_export_while_pending_delivers_now_and_reminds(tmp_path, monkeypatch):
    # NEW behavior: export with a pending list delivers immediately (incl. pending),
    # does NOT gate on confirmation, and pending stays pending.
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "p.json"))
    monkeypatch.setattr(store, "DEFAULT_PATH", str(tmp_path / "e.jsonl"))
    captured = {}

    def fake_export_files(extra=None):
        captured["extra"] = extra
        return ("/tmp/a.ics", "/tmp/a.xlsx")
    monkeypatch.setattr(bot, "export_files", fake_export_files)
    sent, msgs = [], []
    monkeypatch.setattr(bot.tg, "send_document", lambda *a, **k: sent.append(a[2]) or True)
    monkeypatch.setattr(bot.tg, "send_message", lambda *a, **k: msgs.append(a[2]) or True)
    bot.set_pending(-100, [{"date": "2026-06-28", "time": "", "title": "小洋",
                            "remind_min": 1440}])
    bot.handle_update(_text_msg(9, "匯出成 excel"), CFG, "TOK", 555, "Bot", "m", 60, False)
    assert sent == ["/tmp/a.xlsx"]                 # delivered immediately
    assert len(captured["extra"]) == 1             # pending included in the file
    assert bot.get_pending(-100) is not None       # NOT committed, still pending
    assert any("還沒確認" in m for m in msgs)        # reminded


# ---- edit-before-confirm ----------------------------------------------------
def test_edit_pending_applies_instruction(monkeypatch):
    monkeypatch.setattr(nlu, "_call_claude", lambda *a, **k:
                        '[{"date":"2026-07-27","time":"07:30","end_time":"16:10","title":"幼華開學"}]')
    out = nlu.edit_pending([{"date": "2026-07-27", "time": "07:30", "title": "幼華闹学"}],
                           "第1筆改成幼華開學")
    assert out and out[0]["title"] == "幼華開學" and out[0]["end_time"] == "16:10"


def test_pending_edit_then_confirm(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "PENDING_PATH", str(tmp_path / "p.json"))
    monkeypatch.setattr(store, "DEFAULT_PATH", str(tmp_path / "e.jsonl"))
    monkeypatch.setattr(bot.nlu, "edit_pending", lambda events, instr, **k:
                        [{"date": "2026-07-27", "time": "07:30", "end_time": "16:10",
                          "title": "幼華開學", "remind_min": 1440}])
    bot.set_pending(-100, [{"date": "2026-07-27", "time": "07:30", "title": "幼華闹学",
                            "remind_min": 1440}])
    # edit (reply to bot, not confirm/cancel) -> pending updated
    bot.handle_update(_text_msg(5, "第1筆改成幼華開學"), CFG, "TOK", 555, "Bot", "m", 60, True)
    assert bot.get_pending(-100)[0]["title"] == "幼華開學"
    # confirm -> committed with edited content + end_time
    bot.handle_update(_text_msg(6, "確認"), CFG, "TOK", 555, "Bot", "m", 60, True)
    evs = store.current_events(str(tmp_path / "e.jsonl"))
    assert len(evs) == 1 and evs[0]["title"] == "幼華開學" and evs[0]["end_time"] == "16:10"