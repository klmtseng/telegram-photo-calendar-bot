#!/usr/bin/env python3
"""Family Calendar Telegram bot — long-poll loop.

Scope is the feature: the bot acts ONLY on messages in the configured family group
that either @mention the bot or reply to one of the bot's messages, AND that the NLU
judges to be calendar-related. Everything else is ignored (or gets one boundary line).

Run:  python3 bot.py        (uses config.yaml; dry_run flag honored)
"""
from __future__ import annotations

import datetime as dt
import os
import sys
import time

import yaml

import calendar_store as store
import nlu
import telegram_io as tg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")
OFFSET_PATH = os.path.join(BASE_DIR, "data", ".offset")

_WD = ["一", "二", "三", "四", "五", "六", "日"]


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------
def load_config(path: str = CONFIG_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# ---------------------------------------------------------------------------
# trigger gate (pure, unit-tested)
# ---------------------------------------------------------------------------
def _msg_text(msg: dict) -> str:
    """Text of a message — uses caption for photo/media messages."""
    return (msg.get("text") or msg.get("caption") or "") if msg else ""


def is_triggered(msg: dict, group_chat_id, bot_id, bot_username: str,
                 trigger_cfg: dict | None = None) -> bool:
    """True iff the message is in the family group AND addresses the bot, per
    trigger_cfg.mode. This is the single seam for changing how the bot is invoked
    (mention_or_reply | command | all) — flip it in config, no other code changes."""
    if not msg:
        return False
    if str(msg.get("chat", {}).get("id")) != str(group_chat_id):
        return False

    tcfg = trigger_cfg or {}
    mode = tcfg.get("mode", "mention_or_reply")
    text = _msg_text(msg)
    rep = msg.get("reply_to_message") or {}
    is_reply_to_bot = bool(rep.get("from", {}).get("id")
                           and str(rep["from"]["id"]) == str(bot_id))

    if mode == "all":
        return bool(text or msg.get("photo"))
    if mode == "command":
        # /cal prefix OR a reply to the bot (lets photo captions + confirmations through)
        return text.lstrip().startswith(tcfg.get("command_prefix", "/cal")) or is_reply_to_bot

    # default: mention_or_reply
    if is_reply_to_bot:
        return True
    handle = ("@" + (bot_username or "")).lower()
    for ent in (msg.get("entities") or []) + (msg.get("caption_entities") or []):
        if ent.get("type") in ("mention", "bot_command"):
            frag = text[ent["offset"]:ent["offset"] + ent["length"]].lower()
            if handle and handle in frag:
                return True
    return False


def strip_mention(text: str, bot_username: str) -> str:
    if not text:
        return ""
    return text.replace("@" + (bot_username or ""), "").strip()


def clean_text(text: str, bot_username: str, trigger_cfg: dict | None = None) -> str:
    """Strip the invocation marker (mention or command prefix) before NLU."""
    tcfg = trigger_cfg or {}
    if tcfg.get("mode") == "command":
        prefix = tcfg.get("command_prefix", "/cal")
        t = text.lstrip()
        if not t.startswith(prefix):
            return t.strip()
        t = t[len(prefix):].strip()
        # also drop a "@botusername" suffix on the command (e.g. "/cal@YourBot ...")
        return strip_mention(t, bot_username)
    return strip_mention(text, bot_username)


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------
def _fmt_date(date: str) -> str:
    try:
        d = dt.date.fromisoformat(date)
        return f"{d.month}/{d.day} ({_WD[d.weekday()]})"
    except ValueError:
        return date


def fmt_event(e: dict) -> str:
    when = _fmt_date(e.get("date", ""))
    t = e.get("time", "")
    if t and e.get("end_time"):
        t = f"{t}~{e['end_time']}"
    return f"{when} {t} {e.get('title','')}".replace("  ", " ").strip()


def fmt_list(events: list[dict], header: str) -> str:
    if not events:
        return "目前沒有任何安排 🗓️"
    lines = [header] + [f"• {fmt_event(e)}" for e in events]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# pending image events (confirm-before-commit)
# ---------------------------------------------------------------------------
PENDING_PATH = os.path.join(BASE_DIR, "data", "pending.json")
CONFIRM_WORDS = {"確認", "確定", "對", "好", "ok", "okay", "yes", "y", "加入"}
CANCEL_WORDS = {"取消", "不要", "算了", "cancel", "no", "n"}
EXPORT_WORDS = {"匯出", "匯出行事曆", "匯出日曆", "下載", "export", "匯出檔案"}
SUGGEST_WORDS = {"依建議修改", "採用建議", "用你的建議", "照建議改", "依你建議",
                 "用建議", "依建議", "套用建議"}

DEBUG = False  # set from config.debug in main(); gates verbose logs + keeping photos
EXPORT_HINT = "（想要日曆檔(.ics,iPhone/Google 可匯入)或 Excel?回我「匯出」就好 📎）"
CONFIRM_FOOTER = "用下面的按鈕,或直接打字告訴我要改什麼 👇"


def action_kb(events: list | None = None) -> dict:
    """Inline keyboard for a pending draft — button callbacks always reach the bot,
    regardless of privacy mode (no keywords/typos/reply-tripwire needed)."""
    rows = [
        [{"text": "✅ 確認加入", "callback_data": "confirm"},
         {"text": "🗑 取消", "callback_data": "cancel"}],
        [{"text": "📤 Excel", "callback_data": "exp_xlsx"},
         {"text": "📅 日曆檔", "callback_data": "exp_ics"}],
    ]
    if events and any(e.get("suggest") and e["suggest"] != e.get("title") for e in events):
        rows.append([{"text": "💡 套用建議", "callback_data": "apply_suggest"}])
    return {"inline_keyboard": rows}


def _load_pending() -> dict:
    try:
        import json
        return json.load(open(PENDING_PATH, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_pending(d: dict) -> None:
    import json
    os.makedirs(os.path.dirname(PENDING_PATH), exist_ok=True)
    with open(PENDING_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)


def set_pending(chat_id, events: list[dict]) -> None:
    d = _load_pending()
    d[str(chat_id)] = {"events": events}
    _save_pending(d)


def get_pending(chat_id) -> list[dict] | None:
    p = _load_pending().get(str(chat_id))
    return p["events"] if p else None


def clear_pending(chat_id) -> None:
    d = _load_pending()
    if d.pop(str(chat_id), None) is not None:
        _save_pending(d)




def is_confirm(text: str) -> bool:
    return text.strip().lower() in CONFIRM_WORDS


def is_cancel(text: str) -> bool:
    return text.strip().lower() in CANCEL_WORDS


_FILE_WORDS = ["excel", "xlsx", "ics", "csv", "calendar"]
_FILE_WORDS_ZH = ["檔", "档", "表格", "日曆", "日历", "行事曆", "行事历", "試算表"]


def is_export(text: str) -> bool:
    """Intent match — true if the message asks to export. Tolerant of homophone typos
    (會出/会出 for 匯出, both 'huì') but only when a file/format word is also present,
    so "我會出席" doesn't falsely trigger."""
    t = text.lower()
    if any(k in text for k in ["匯出", "滙出", "導出", "导出", "輸出", "输出"]) \
            or ("export" in t) or (text.strip() in {"下載", "下载"}):
        return True
    if any(k in text for k in ["會出", "会出"]) and \
            (any(k in t for k in _FILE_WORDS) or any(k in text for k in _FILE_WORDS_ZH)):
        return True
    return False


def is_apply_suggest(text: str) -> bool:
    return text.strip() in SUGGEST_WORDS


def export_formats(text: str) -> tuple[bool, bool]:
    """(want_xlsx, want_ics) from the request. If neither named, return both."""
    t = text.lower()
    want_xlsx = any(k in t for k in ["excel", "xlsx", "spreadsheet"]) or \
        any(k in text for k in ["表格", "試算表"])
    want_ics = any(k in t for k in ["ics", "ical", "calendar", "iphone", "google"]) or \
        any(k in text for k in ["日曆檔", "行事曆檔", "提醒", "日曆提醒"])
    if not want_xlsx and not want_ics:
        return True, True
    return want_xlsx, want_ics


def export_files(extra_events: list | None = None) -> tuple[str, str] | None:
    """Generate .ics + .xlsx into media/. Includes the confirmed calendar plus any
    extra_events (e.g. a still-pending list) so the file is useful right away.
    Returns (ics, xlsx) or None if there is nothing at all to export."""
    import export
    events = store.current_events() + list(extra_events or [])
    if not events:
        return None
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    outdir = os.path.join(BASE_DIR, "media")
    os.makedirs(outdir, exist_ok=True)
    ics = os.path.join(outdir, f"family_calendar_{stamp}.ics")
    xlsx = os.path.join(outdir, f"family_calendar_{stamp}.xlsx")
    export.to_ics(events, ics)
    export.to_xlsx(events, xlsx)
    return ics, xlsx


def _fmt_label(want_xlsx: bool, want_ics: bool) -> str:
    if want_xlsx and not want_ics:
        return "Excel"
    if want_ics and not want_xlsx:
        return "日曆檔(.ics)"
    return "Excel + 日曆檔"


def deliver_export(token, chat_id, want_xlsx: bool, want_ics: bool,
                   dry_run: bool, extra_events: list | None = None) -> tuple[bool, bool]:
    """Generate and send the requested export file(s).
    Returns (had_content, all_sent_ok)."""
    files = export_files(extra_events)
    if not files:
        return False, False
    ics, xlsx = files
    ok = True
    if not dry_run:
        if want_xlsx:
            ok = tg.send_document(token, chat_id, xlsx, "家庭行事曆 (Excel 月曆表)") and ok
        if want_ics:
            ok = tg.send_document(token, chat_id, ics,
                                  "家庭行事曆 (.ics — iPhone / Google Calendar 可直接匯入)") and ok
    return True, ok


# ---------------------------------------------------------------------------
# dispatch (executes store ops, returns reply text or None for silence)
# ---------------------------------------------------------------------------
def dispatch(parsed: dict, by: str = "", cfg: dict | None = None,
             store_path: str | None = None) -> str | None:
    cfg = cfg or {}
    store_path = store_path or store.DEFAULT_PATH
    if not parsed.get("is_calendar"):
        mode = cfg.get("behavior", {}).get("off_topic_mode", "decline")
        if mode == "silent":
            return None
        return cfg.get("behavior", {}).get("decline_text",
                                           "我只負責家庭行事曆喔 🗓️")

    op = parsed.get("op")
    if op == "add":
        if not parsed.get("date") or not parsed.get("title"):
            return "我需要日期和事件名稱才能新增，例如：「下週三晚上七點全家聚餐」🙏"
        e = store.add_event(parsed["date"], parsed.get("time", ""), parsed["title"],
                            by=by, remind_min=parsed.get("remind_min", 1440),
                            path=store_path)
        return "✅ 已加入：" + fmt_event(e)

    if op == "list":
        if parsed.get("date") and parsed.get("end_date"):
            evs = store.events_between(parsed["date"], parsed["end_date"], path=store_path)
            body = fmt_list(evs, f"{_fmt_date(parsed['date'])} ~ {_fmt_date(parsed['end_date'])} 的安排：")
        elif parsed.get("date"):
            evs = store.events_on(parsed["date"], path=store_path)
            body = fmt_list(evs, f"{_fmt_date(parsed['date'])} 的安排：")
        else:
            evs = store.list_upcoming(10, path=store_path)
            body = fmt_list(evs, "接下來的安排：")
        return body + ("\n" + EXPORT_HINT if evs else "")

    if op in ("update", "cancel"):
        matches = store.find_by_title(parsed.get("query") or parsed.get("title", ""),
                                      path=store_path)
        if not matches:
            return "找不到對應的事件，可以說得更具體一點嗎？🤔"
        if len(matches) > 1:
            return ("找到多筆相符的事件，請說明是哪一個：\n" +
                    "\n".join(f"• {fmt_event(m)}" for m in matches))
        target = matches[0]
        if op == "cancel":
            store.cancel_event(target["id"], by=by, path=store_path)
            return "🗑️ 已取消：" + fmt_event(target)
        # update
        store.update_event(target["id"], by=by, path=store_path,
                           date=parsed.get("date") or None,
                           time=parsed.get("time") or None,
                           title=None,
                           remind_min=parsed.get("remind_min"))
        updated = next((e for e in store.current_events(store_path)
                        if e["id"] == target["id"]), target)
        return "✏️ 已更新：" + fmt_event(updated)

    return None


# ---------------------------------------------------------------------------
# loop
# ---------------------------------------------------------------------------
def _read_offset() -> int | None:
    try:
        return int(open(OFFSET_PATH).read().strip())
    except (OSError, ValueError):
        return None


def _write_offset(v: int) -> None:
    os.makedirs(os.path.dirname(OFFSET_PATH), exist_ok=True)
    with open(OFFSET_PATH, "w") as f:
        f.write(str(v))


def _sender_name(msg: dict) -> str:
    frm = msg.get("from", {})
    return frm.get("first_name") or frm.get("username") or ""


def handle_photo(msg: dict, token: str, by: str, img_model: str, img_timeout: int,
                 dry_run: bool, update_id, use_vision: bool = False,
                 known_terms: list | None = None, passes: int = 3) -> str | None:
    """Download the photo, parse it into events, stash as pending, return a preview."""
    chat_id = msg["chat"]["id"]
    photos = msg.get("photo") or []
    file_id = photos[-1]["file_id"]  # largest size is last
    # store the photo under data/debug only when DEBUG; otherwise a temp file we delete
    imgdir = os.path.join(BASE_DIR, "data", "debug" if DEBUG else "tmp")
    os.makedirs(imgdir, exist_ok=True)
    dest = os.path.join(imgdir, f"img_{update_id}.jpg")
    if not (dry_run or tg.download_file(token, file_id, dest)):
        return "圖片下載失敗了 😅 再傳一次試試?"
    try:
        try:  # auto-correct EXIF orientation (common with phone photos)
            from PIL import Image, ImageOps
            ImageOps.exif_transpose(Image.open(dest)).save(dest)
        except Exception as e:
            print(f"[img] exif fix skipped: {e}", file=sys.stderr)
        try:
            import ocr
            angle, scores = ocr.auto_orient(dest)  # rotate upright in place
            if DEBUG:
                print(f"[img] auto-orient angle={angle} "
                      f"scores={ {a: round(s) for a, s in scores.items()} }", file=sys.stderr)
                print(f"[img] OCR lines: {ocr.ocr_lines(dest)!r}", file=sys.stderr)
        except Exception as e:
            print(f"[img] OCR failed: {e}", file=sys.stderr)
        events = nlu.parse_image_consensus(dest, model=img_model, timeout=img_timeout,
                                           use_vision=use_vision, known_terms=known_terms,
                                           passes=passes)
    finally:
        if not DEBUG:  # don't hoard family schedule photos on disk
            try:
                os.remove(dest)
            except OSError:
                pass
    if DEBUG:
        print(f"[img] {by!r}: parsed {len(events)} events", file=sys.stderr)
    if not events:
        return "我看不出圖片裡的行程 😅 換清楚一點的照片、或直接打字告訴我也行。"
    set_pending(chat_id, events)
    lines = [f"{i+1}. {fmt_event(e)}" + ("  ❓需確認" if e.get("uncertain") else "")
             for i, e in enumerate(events)]
    n_unsure = sum(1 for e in events if e.get("uncertain"))
    hint = (f"\n\n(標 ❓ 的是多次辨識不一致、建議你特別確認的 {n_unsure} 筆)"
            if n_unsure else "")
    sugg = [(i + 1, e) for i, e in enumerate(events)
            if e.get("suggest") and e["suggest"] != e["title"]]
    if sugg:
        block = "\n\n💡 這幾筆我覺得用詞怪怪的,建議:\n" + "\n".join(
            f"第{i}筆「{e['title']}」→ 建議「{e['suggest']}」" for i, e in sugg)
        footer = ("回「確認」照原樣加入;回「依建議修改」採用我上面的建議;"
                  "或自己說怎麼改;回「取消」放棄。也可回「匯出」。")
    else:
        block, footer = "", CONFIRM_FOOTER
    return ("我從圖片讀到這些行程,請核對 👇\n" + "\n".join(lines) + hint + block +
            "\n\n" + footer)


def handle_callback(update: dict, cfg: dict, token: str, dry_run: bool) -> None:
    """Handle an inline-button press (confirm/cancel/export/apply-suggest)."""
    cb = update["callback_query"]
    data = cb.get("data", "")
    cb_id = cb["id"]
    chat_id = (cb.get("message") or {}).get("chat", {}).get("id")
    frm = cb.get("from") or {}
    by = frm.get("first_name") or frm.get("username") or ""
    gid = cfg.get("telegram", {}).get("group_chat_id")

    def ack(t=""):
        if not dry_run:
            tg.answer_callback_query(token, cb_id, t)

    def say(t, markup=None):
        if not dry_run:
            tg.send_message(token, chat_id, t, reply_markup=markup)

    if str(chat_id) != str(gid):
        ack()
        return
    pending = get_pending(chat_id)

    if data == "confirm":
        if not pending:
            ack("沒有待確認的清單")
            return
        n = len(pending)
        for e in pending:
            store.add_event(e["date"], e["time"], e["title"], by=by,
                            remind_min=e.get("remind_min", 1440),
                            end_time=e.get("end_time", ""))
        clear_pending(chat_id)
        ack(f"已加入 {n} 筆")
        say(f"✅ 已加入 {n} 筆行程!\n{EXPORT_HINT}")
        print(f"[cb] {by!r}: confirm +{n}")
    elif data == "cancel":
        clear_pending(chat_id)
        ack("已取消")
        say("已取消,沒有加入任何行程。")
        print(f"[cb] {by!r}: cancel")
    elif data in ("exp_xlsx", "exp_ics"):
        want_xlsx, want_ics = (data == "exp_xlsx"), (data == "exp_ics")
        pend = pending or []
        had, sent = deliver_export(token, chat_id, want_xlsx, want_ics, dry_run,
                                   extra_events=pend)
        ack("匯出中…" if had else "目前沒有可匯出的內容")
        if had:
            note = (f"\n📌 檔案含 {len(pend)} 筆尚未確認的項目;要正式存入請按「✅ 確認加入」。"
                    if pend else "")
            say("已匯出 📎" + note if sent else "匯出傳檔失敗 😣 請再按一次。")
        print(f"[cb] {by!r}: {data} had={had} sent={sent}")
    elif data == "apply_suggest":
        if not pending:
            ack("沒有待確認的清單")
            return
        changed, new = 0, []
        for e in pending:
            if e.get("suggest") and e["suggest"] != e["title"]:
                e = {**e, "title": e["suggest"], "suggest": ""}
                changed += 1
            new.append(e)
        set_pending(chat_id, new)
        ack(f"已套用 {changed} 筆建議")
        lines = [f"{i+1}. {fmt_event(e)}" for i, e in enumerate(new)]
        say("已套用建議 👇\n" + "\n".join(lines) + "\n\n" + CONFIRM_FOOTER,
            markup=action_kb(new))
        print(f"[cb] {by!r}: apply_suggest {changed}")
    else:
        ack()


def handle_update(update: dict, cfg: dict, token: str, bot_id, bot_username: str,
                  model: str, timeout: int, dry_run: bool) -> None:
    msg = update.get("message")
    gid = cfg.get("telegram", {}).get("group_chat_id")
    trigger_cfg = cfg.get("trigger", {})
    if DEBUG and msg:  # incoming-message trace (helps diagnose triggering)
        c = msg.get("chat", {})
        print(f"[recv] chat={c.get('id')}({c.get('type')}) photo={bool(msg.get('photo'))} "
              f"text={msg.get('text')!r} caption={msg.get('caption')!r}")
    if not is_triggered(msg, gid, bot_id, bot_username, trigger_cfg):
        return
    chat_id = msg["chat"]["id"]
    by = _sender_name(msg)

    def emit(reply: str | None, logline: str, reply_markup: dict | None = None) -> None:
        if reply is None:
            print(logline + " -> (silent)")
            return
        print(logline + f" -> reply={reply!r}" + (" [dry-run]" if dry_run else ""))
        if not dry_run:
            tg.send_message(token, chat_id, reply, reply_to=msg.get("message_id"),
                            reply_markup=reply_markup)

    # 1) photo → read schedule, stash as pending (confirm-before-commit)
    if msg.get("photo"):
        ncfg = cfg.get("nlu", {})
        use_vision = bool(ncfg.get("image_use_vision", False))
        # vision cross-check uses the strong image_model; fast path reuses the text model
        img_model = (ncfg.get("image_model", "claude-sonnet-4-6") if use_vision
                     else ncfg.get("model", "claude-haiku-4-5-20251001"))
        img_timeout = int(ncfg.get("image_timeout", 120))
        reply = handle_photo(msg, token, by, img_model, img_timeout, dry_run,
                             update["update_id"], use_vision=use_vision,
                             known_terms=ncfg.get("known_terms"),
                             passes=int(ncfg.get("image_passes", 3)))
        emit(reply, f"[img] {by!r}: photo", reply_markup=action_kb(get_pending(chat_id)))
        return

    clean = clean_text(_msg_text(msg), bot_username, trigger_cfg).strip()
    if not clean:
        return

    # 2) export — deliver the file(s) immediately. If a list is still pending, include
    #    it in the file and just REMIND (don't gate on confirmation → no confirm loop).
    if is_export(clean):
        want_xlsx, want_ics = export_formats(clean)
        pend = get_pending(chat_id) or []
        had, sent = deliver_export(token, chat_id, want_xlsx, want_ics, dry_run,
                                   extra_events=pend)
        print(f"[export] {by!r}: {_fmt_label(want_xlsx, want_ics)} "
              f"pending={len(pend)} had={had} sent={sent}"
              + (" [dry-run]" if dry_run else ""))
        if not had:
            emit("行事曆目前是空的,還沒有東西可以匯出。", f"[export] {by!r}: empty")
        elif not dry_run:
            if sent:
                txt = "已匯出 📎"
                if pend:
                    txt += (f"\n📌 提醒:檔案裡有 {len(pend)} 筆「還沒確認」的項目也一併放進去了。"
                            f"若要正式存進行事曆(才會自動提醒),回「確認」即可。")
                tg.send_message(token, chat_id, txt)
            else:
                tg.send_message(token, chat_id, "匯出時傳檔失敗了 😣 請再回一次「匯出」試試。")
        return

    # 3) pending image events awaiting confirmation
    pending = get_pending(chat_id)
    if pending:
        if is_confirm(clean):
            n = len(pending)
            for e in pending:
                store.add_event(e["date"], e["time"], e["title"], by=by,
                                remind_min=e.get("remind_min", 1440),
                                end_time=e.get("end_time", ""))
            clear_pending(chat_id)
            emit(f"✅ 已加入 {n} 筆行程!\n{EXPORT_HINT}", f"[confirm] {by!r}: +{n}")
            return
        if is_cancel(clean):
            clear_pending(chat_id)
            emit("已取消,沒有加入任何行程。", f"[cancel] {by!r}")
            return
        if is_apply_suggest(clean):
            changed, new = 0, []
            for e in pending:
                if e.get("suggest") and e["suggest"] != e["title"]:
                    e = {**e, "title": e["suggest"], "suggest": ""}
                    changed += 1
                new.append(e)
            set_pending(chat_id, new)
            lines = [f"{i+1}. {fmt_event(e)}" for i, e in enumerate(new)]
            emit(f"已套用建議({changed} 筆)👇\n" + "\n".join(lines) + "\n\n" + CONFIRM_FOOTER,
                 f"[suggest-apply] {by!r}: {changed}", reply_markup=action_kb(new))
            return
        # otherwise treat the message as an edit instruction on the pending list
        edit_timeout = int(cfg.get("nlu", {}).get("edit_timeout", 180))
        updated = nlu.edit_pending(pending, clean, model=model, timeout=edit_timeout)
        if updated:
            set_pending(chat_id, updated)
            lines = [f"{i+1}. {fmt_event(e)}" for i, e in enumerate(updated)]
            emit("改好了,請再核對 👇\n" + "\n".join(lines) + "\n\n" + CONFIRM_FOOTER,
                 f"[edit] {by!r}: {clean!r} -> {len(updated)} 筆", reply_markup=action_kb(updated))
        else:
            emit("我沒看懂要怎麼改 😅 可以說「第1筆改成…」「把週三改成早上6點」「刪掉第2筆」,"
                 "或回「確認」/「取消」。", f"[edit] {by!r}: unparsed {clean!r}")
        return

    # 3) normal text intent
    parsed = nlu.parse(clean, model=model, timeout=timeout)
    reply = dispatch(parsed, by=by, cfg=cfg)
    log = (f"[msg] {by!r}: {clean!r} -> is_cal={parsed.get('is_calendar')} "
           f"op={parsed.get('op')}"
           + (f" err={parsed['error']!r}" if parsed.get("error") else ""))
    emit(reply, log)


def main() -> int:
    global DEBUG
    cfg = load_config()
    DEBUG = bool(cfg.get("debug", False))
    token = tg.load_token(cfg, base_dir=BASE_DIR)
    tcfg = cfg.get("telegram", {})
    dry_run = bool(tcfg.get("dry_run"))
    model = cfg.get("nlu", {}).get("model", "claude-haiku-4-5-20251001")
    timeout = int(cfg.get("nlu", {}).get("timeout", 60))
    bot_id, bot_username = tcfg.get("bot_id"), tcfg.get("bot_username")

    if not token:
        print("ERROR: no telegram token (fill secrets.yaml). See secrets.yaml.example.")
        return 1
    if not tcfg.get("group_chat_id") or not bot_id:
        print("ERROR: config not initialized. Run setup_capture_chatid.py first.")
        return 1

    import reminders
    group_chat_id = tcfg["group_chat_id"]
    rcfg = cfg.get("reminders", {})
    reminder_every = int(rcfg.get("check_seconds", 60))
    digest_on = bool(rcfg.get("daily_digest", True))
    digest_hour = int(rcfg.get("daily_digest_hour", 21))
    print(f"family-calendar-bot up · group={group_chat_id} · bot=@{bot_username} · "
          f"dry_run={dry_run} · debug={DEBUG} · reminders every {reminder_every}s · "
          f"digest {'@'+str(digest_hour) if digest_on else 'off'}")
    offset = _read_offset()
    last_reminder = 0.0
    while True:
        try:
            updates = tg.get_updates(token, offset=offset, timeout=0)
            for u in updates:
                offset = u["update_id"] + 1
                _write_offset(offset)
                try:
                    if "callback_query" in u:
                        handle_callback(u, cfg, token, dry_run)
                    else:
                        handle_update(u, cfg, token, bot_id, bot_username,
                                      model, timeout, dry_run)
                except Exception as e:  # never let one bad message kill the loop
                    print(f"[warn] update failed: {e}", file=sys.stderr)
        except Exception as e:
            print(f"[warn] poll failed: {e}", file=sys.stderr)
        # periodic reminder scan — auto-push events whose reminder time has arrived
        if time.time() - last_reminder >= reminder_every:
            last_reminder = time.time()
            try:
                n = reminders.run_once(token, group_chat_id, dry_run)
                if n:
                    print(f"[reminder] sent {n}")
            except Exception as e:
                print(f"[warn] reminder scan failed: {e}", file=sys.stderr)
            if digest_on:
                try:
                    if reminders.daily_digest(token, group_chat_id, dry_run, hour=digest_hour):
                        print("[reminder] daily digest sent")
                except Exception as e:
                    print(f"[warn] digest failed: {e}", file=sys.stderr)
        time.sleep(1.5)  # short-poll + sleep survives sandbox connection kills


if __name__ == "__main__":
    raise SystemExit(main())
