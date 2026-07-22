import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot

GID = -1001234567890
BOT_ID = 555
BOT_USER = "FamilyCalBot"


def _mention_msg(text):
    # entity covers the leading "@FamilyCalBot"
    handle = "@" + BOT_USER
    return {
        "chat": {"id": GID, "type": "supergroup"},
        "from": {"id": 1, "first_name": "爸"},
        "message_id": 10,
        "text": text,
        "entities": [{"type": "mention", "offset": 0, "length": len(handle)}],
    }


def test_mention_in_group_triggers():
    msg = _mention_msg(f"@{BOT_USER} 下週三聚餐")
    assert bot.is_triggered(msg, GID, BOT_ID, BOT_USER) is True


def test_reply_to_bot_triggers():
    msg = {
        "chat": {"id": GID, "type": "supergroup"},
        "from": {"id": 1},
        "message_id": 11,
        "text": "改到八點",
        "reply_to_message": {"from": {"id": BOT_ID}},
    }
    assert bot.is_triggered(msg, GID, BOT_ID, BOT_USER) is True


def test_plain_group_message_ignored():
    msg = {
        "chat": {"id": GID, "type": "supergroup"},
        "from": {"id": 1},
        "message_id": 12,
        "text": "今天好熱",
    }
    assert bot.is_triggered(msg, GID, BOT_ID, BOT_USER) is False


def test_wrong_chat_ignored():
    msg = _mention_msg(f"@{BOT_USER} 聚餐")
    msg["chat"]["id"] = 999  # not the family group
    assert bot.is_triggered(msg, GID, BOT_ID, BOT_USER) is False


def test_reply_to_other_user_ignored():
    msg = {
        "chat": {"id": GID, "type": "supergroup"},
        "from": {"id": 1},
        "message_id": 13,
        "text": "好",
        "reply_to_message": {"from": {"id": 42}},  # not the bot
    }
    assert bot.is_triggered(msg, GID, BOT_ID, BOT_USER) is False


def test_strip_mention():
    assert bot.strip_mention(f"@{BOT_USER} 下週三聚餐", BOT_USER) == "下週三聚餐"


# ---- trigger mode seam (config-driven) --------------------------------------
def _plain(text):
    return {"chat": {"id": GID, "type": "supergroup"},
            "from": {"id": 1}, "message_id": 20, "text": text}


def test_mode_all_triggers_any_group_message():
    cfg = {"mode": "all"}
    assert bot.is_triggered(_plain("今天好熱"), GID, BOT_ID, BOT_USER, cfg) is True
    # still bound to the family group
    wrong = _plain("今天好熱"); wrong["chat"]["id"] = 999
    assert bot.is_triggered(wrong, GID, BOT_ID, BOT_USER, cfg) is False


def test_mode_command_requires_prefix():
    cfg = {"mode": "command", "command_prefix": "/cal"}
    assert bot.is_triggered(_plain("/cal 下週三聚餐"), GID, BOT_ID, BOT_USER, cfg) is True
    assert bot.is_triggered(_plain("下週三聚餐"), GID, BOT_ID, BOT_USER, cfg) is False


def test_clean_text_per_mode():
    assert bot.clean_text(f"@{BOT_USER} 聚餐", BOT_USER, {"mode": "mention_or_reply"}) == "聚餐"
    assert bot.clean_text("/cal 聚餐", BOT_USER, {"mode": "command", "command_prefix": "/cal"}) == "聚餐"
    assert bot.clean_text("今天好熱", BOT_USER, {"mode": "all"}) == "今天好熱"
