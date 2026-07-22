#!/usr/bin/env python3
"""One-shot setup: capture the bot's identity and the family group's chat_id.

Prereq (user does this): create the bot via @BotFather, put the token in secrets.yaml,
add the bot to the family group, then @mention the bot once in that group.

This script:
  1. calls getMe -> writes telegram.bot_id / bot_username into config.yaml
  2. reads recent updates -> finds the group chat the bot was addressed in
  3. writes telegram.group_chat_id into config.yaml

Run:  python3 setup_capture_chatid.py
"""
from __future__ import annotations

import os

import yaml

import telegram_io as tg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")


def main() -> int:
    cfg = yaml.safe_load(open(CONFIG_PATH, encoding="utf-8")) or {}
    token = tg.load_token(cfg, base_dir=BASE_DIR)
    if not token:
        print("ERROR: no token. Copy secrets.yaml.example -> secrets.yaml and fill it.")
        return 1

    me = tg.get_me(token)
    if not me:
        print("ERROR: getMe failed — is the token correct?")
        return 1
    cfg.setdefault("telegram", {})
    cfg["telegram"]["bot_id"] = me["id"]
    cfg["telegram"]["bot_username"] = me.get("username")
    print(f"bot: @{me.get('username')} (id={me['id']})")

    updates = tg.get_updates(token, timeout=0)
    groups: dict = {}
    for u in updates:
        chat = (u.get("message") or {}).get("chat", {})
        if chat.get("type") in ("group", "supergroup"):
            groups[chat["id"]] = chat.get("title", "")
    if not groups:
        print("\nNo group messages found yet.")
        print("→ Add the bot to your family group and @mention it once, then re-run this.")
        # still persist bot identity
        _save(cfg)
        return 2

    # pick the most recent group (last in update order)
    chat_id = list(groups.keys())[-1]
    cfg["telegram"]["group_chat_id"] = chat_id
    print(f"group chat_id: {chat_id}  ({groups[chat_id]})")
    if len(groups) > 1:
        print("note: multiple groups seen; picked the most recent. Others:",
              {k: v for k, v in groups.items() if k != chat_id})

    _save(cfg)
    print("\n✅ config.yaml updated. You can now run bot.py.")
    return 0


def _save(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)


if __name__ == "__main__":
    raise SystemExit(main())
