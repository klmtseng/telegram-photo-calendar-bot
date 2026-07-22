"""Telegram Bot API I/O — zero external deps (urllib).

Adapted from patrol-robot/comms/telegram.py. The bot talks to the Bot API directly,
independent of OpenClaw being up. The token is a secret and lives in gitignored
secrets.yaml (referenced by config.telegram.token_file); never hard-code it.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"


# ---------------------------------------------------------------------------
# token loading (config.telegram.token  OR  token_file -> {telegram: {token}})
# ---------------------------------------------------------------------------
def load_token(config: dict | None = None, base_dir: str | None = None) -> str:
    cfg = (config or {}).get("telegram", {})
    if cfg.get("token"):
        return str(cfg["token"])
    tf = cfg.get("token_file")
    if not tf:
        return ""
    path = tf if os.path.isabs(tf) else os.path.join(base_dir or os.getcwd(), tf)
    if not os.path.exists(path):
        return ""
    try:
        import yaml
        data = yaml.safe_load(open(path)) or {}
        return str(data.get("telegram", {}).get("token", "")).strip()
    except Exception:
        return ""


def _mask(t: str) -> str:
    return (t[:6] + "…" + t[-3:]) if len(t) > 10 else "(none)"


# ---------------------------------------------------------------------------
# low-level call
# ---------------------------------------------------------------------------
def _call(token: str, method: str, params: dict, timeout: int = 30) -> dict:
    url = API.format(token=token, method=method)
    data = urllib.parse.urlencode(params, doseq=True).encode()
    try:
        with urllib.request.urlopen(url, data=data, timeout=timeout) as r:
            return json.load(r)
    except Exception as e:  # network / API error -> uniform shape
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------------
# public helpers
# ---------------------------------------------------------------------------
def get_me(token: str, timeout: int = 15) -> dict:
    """Return the bot's own user object ({id, username, ...}) or {}."""
    res = _call(token, "getMe", {}, timeout)
    return res.get("result", {}) if res.get("ok") else {}


def get_updates(token: str, offset: int | None = None, timeout: int = 0) -> list[dict]:
    """Fetch pending updates (messages + button callbacks). Uses short poll (timeout=0)
    so the caller can sleep between cycles — survives sandbox connection kills."""
    params: dict = {"timeout": timeout,
                    "allowed_updates": json.dumps(["message", "callback_query"])}
    if offset is not None:
        params["offset"] = offset
    res = _call(token, "getUpdates", params, timeout=max(timeout + 15, 15))
    return res.get("result", []) if res.get("ok") else []


def answer_callback_query(token: str, callback_query_id: str, text: str = "",
                          timeout: int = 15) -> bool:
    """Acknowledge an inline-button press (stops the client's loading spinner)."""
    params = {"callback_query_id": callback_query_id}
    if text:
        params["text"] = text
    return bool(_call(token, "answerCallbackQuery", params, timeout).get("ok"))


def get_file_path(token: str, file_id: str, timeout: int = 15) -> str | None:
    res = _call(token, "getFile", {"file_id": file_id}, timeout)
    return res.get("result", {}).get("file_path") if res.get("ok") else None


def download_file(token: str, file_id: str, dest_path: str, timeout: int = 60) -> bool:
    """Download a Telegram file (e.g. a photo) to dest_path. Returns True on success."""
    fp = get_file_path(token, file_id, timeout)
    if not fp:
        return False
    url = f"https://api.telegram.org/file/bot{token}/{fp}"
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=timeout) as r, open(dest_path, "wb") as out:
            out.write(r.read())
        return True
    except Exception:
        return False


def send_document(token: str, chat_id, filepath: str, caption: str = "",
                  timeout: int = 60) -> bool:
    """Upload a file to the chat (multipart). Used to deliver .ics / .xlsx exports."""
    import mimetypes
    import uuid
    boundary = "----famcal" + uuid.uuid4().hex
    fields = {"chat_id": str(chat_id)}
    if caption:
        fields["caption"] = caption
    body = bytearray()
    for k, v in fields.items():
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    ctype = mimetypes.guess_type(filepath)[0] or "application/octet-stream"
    fname = os.path.basename(filepath)
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\";"
             f" filename=\"{fname}\"\r\nContent-Type: {ctype}\r\n\r\n").encode()
    with open(filepath, "rb") as f:
        body += f.read()
    body += f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        API.format(token=token, method="sendDocument"), data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return bool(json.load(r).get("ok"))
    except Exception:
        return False


def send_message(token: str, chat_id, text: str, reply_to: int | None = None,
                 reply_markup: dict | None = None, timeout: int = 30) -> bool:
    """Send a text message, optionally with an inline keyboard. Returns True on ok:true."""
    params = {
        "chat_id": str(chat_id),
        "text": text[:4000],  # Telegram hard limit 4096
        "disable_web_page_preview": "true",
    }
    if reply_to is not None:
        params["reply_to_message_id"] = reply_to
    if reply_markup is not None:
        params["reply_markup"] = json.dumps(reply_markup)
    return bool(_call(token, "sendMessage", params, timeout).get("ok"))
