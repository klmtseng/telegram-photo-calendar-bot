"""Natural-language understanding for the calendar bot.

Backend: the local `claude` CLI in headless mode (`claude -p ... --output-format json`).
This reuses the existing Claude subscription auth — no ANTHROPIC_API_KEY, no extra paid
API. The model is asked to return strict JSON describing the calendar intent.

The subprocess call is isolated in `_call_claude` so tests can mock it.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys


def _resolve_claude() -> str:
    """Find the claude CLI by absolute path — the bot runs detached, where
    ~/.local/bin may not be on PATH."""
    found = shutil.which("claude")
    if found:
        return found
    for cand in (os.path.expanduser("~/.local/bin/claude"), "/usr/local/bin/claude"):
        if os.path.exists(cand):
            return cand
    return "claude"  # last resort; will raise a clear error if missing


CLAUDE_BIN = _resolve_claude()

# Output contract the model must follow.
_PROMPT = """\
你是一個「家庭行事曆」訊息解析器。今天是 {today}（{weekday}）。
請判斷使用者訊息是否與「家庭行事曆」有關（新增、查詢、修改、取消行程/提醒/聚會等），
並輸出**單一 JSON 物件，不要任何其他文字、不要 markdown 圍欄**。

欄位：
- "is_calendar": true/false（與行事曆無關的話題如天氣、聊天、新聞 → false）
- "op": "add" | "list" | "update" | "cancel" | "none"
- "date": "YYYY-MM-DD"（把「下週三」「明天」等相對日期換算成絕對日期；查詢區間用起始日；無則 ""）
- "end_date": "YYYY-MM-DD"（查詢區間結束日，無則 ""）
- "time": "HH:MM"（24 小時制；無則 ""）
- "title": 事件名稱（如「全家聚餐」；無則 ""）
- "remind_min": 整數，提前幾分鐘提醒（沒提到就用 1440=前一天；不需提醒填 0）
- "query": 修改/取消/查詢時用來指認事件的關鍵字（無則 ""）

規則：
- 「這週/本週有什麼」「最近的安排」→ op=list。
- 「取消…」→ op=cancel，query 放事件關鍵字。
- 「把…改到…」→ op=update，query 放原事件關鍵字，date/time 放新值。
- 只有在 is_calendar=true 時 op 才會是 add/list/update/cancel；否則 op=none。
- 附註優先:若某個詞後面用括號/補充文字解釋它,而詞與解釋矛盾,以後面的解釋為準
  (例:「小羊(海洋的洋)」→ 小洋;「7點(下午)」→ 19:00)。輸出一律繁體中文。

使用者訊息：
{message}
"""

_WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"]

# SECURITY (output side): the capability boundary (_DENY_ALL, below) stops the
# untrusted input from *running* anything. This schema is the second half — it
# rejects (not just coerces) NLU output before it flows into the calendar store,
# so a prompt injection that survives into a free-text field (title/query) can't
# ride into a DB write. Free-text fields are length-capped and character-class-
# restricted: CJK + alphanumerics + a small safe punctuation set, NO newlines,
# shell metacharacters, or control chars. Pattern adapted from the anthropics/
# financial-services sector-reader output_schema (see Projects/fsi-study).
_SAFE_TEXT = r"[\w 　。，、：；！？（）()「」《》〈〉·．・—\-/&%.,:'\"~～+＋…⋯!]*"
INTENT_SCHEMA = {
    "type": "object",
    "required": ["is_calendar", "op", "date", "end_date", "time", "title", "query", "remind_min"],
    "additionalProperties": False,   # reject any extra key the model tries to smuggle in
    "properties": {
        "is_calendar": {"type": "boolean"},
        "op": {"type": "string", "enum": ["add", "list", "update", "cancel", "none"]},
        "date": {"type": "string", "pattern": r"(\d{4}-\d{2}-\d{2})?"},   # empty or YYYY-MM-DD
        "end_date": {"type": "string", "pattern": r"(\d{4}-\d{2}-\d{2})?"},
        "time": {"type": "string", "pattern": r"(\d{2}:\d{2})?"},
        "title": {"type": "string", "maxLength": 80, "pattern": _SAFE_TEXT},
        "query": {"type": "string", "maxLength": 80, "pattern": _SAFE_TEXT},
        "remind_min": {"type": "integer", "minimum": 0, "maximum": 40320},  # 0 .. 4 weeks
    },
}

# Image/edit path events (_norm_event output). The photo→OCR→LLM path is the bot's
# main feature and its OCR text is just as untrusted as chat text — same whitelist
# treatment, or an injection can ride a calendar photo into the pending list.
IMG_EVENT_SCHEMA = {
    "type": "object",
    "required": ["date", "time", "end_time", "title", "suggest", "remind_min"],
    "additionalProperties": False,
    "properties": {
        "date": {"type": "string", "pattern": r"(\d{4}-\d{2}-\d{2})?"},
        "time": {"type": "string", "pattern": r"(\d{2}:\d{2})?"},
        "end_time": {"type": "string", "pattern": r"(\d{2}:\d{2})?"},
        "title": {"type": "string", "maxLength": 80, "pattern": _SAFE_TEXT},
        "suggest": {"type": "string", "maxLength": 80, "pattern": _SAFE_TEXT},
        "remind_min": {"type": "integer", "minimum": 0, "maximum": 40320},
    },
}


# SECURITY: the local `claude` CLI has tools ON by default in this environment and
# auto-runs Bash/Read. We feed it UNTRUSTED input (Telegram messages, OCR'd image text),
# so every call must hard-disable tools. `--allowedTools` is additive (does NOT restrict);
# only `--disallowedTools` actually blocks (verified empirically). Deny everything; the
# image path keeps only Read (needed to open the photo file).
_DENY_ALL = ["Bash", "Read", "Write", "Edit", "NotebookEdit", "Glob", "Grep",
             "WebFetch", "WebSearch", "Task", "TodoWrite", "Agent"]


def _call_claude(prompt: str, model: str, timeout: int = 60,
                 allow_read: bool = False) -> str:
    """Run the local claude CLI, return the model's text result. Raises on failure.
    allow_read=True keeps ONLY the Read tool (to open an image); all else stays denied."""
    deny = [t for t in _DENY_ALL if not (allow_read and t == "Read")]
    cmd = [CLAUDE_BIN, "-p", prompt, "--output-format", "json", "--model", model,
           "--disallowedTools", ",".join(deny)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI failed (rc={proc.returncode}): {proc.stderr[:300]}")
    envelope = json.loads(proc.stdout)
    # --output-format json wraps the reply: {"type":"result","result":"<text>", ...}
    return envelope.get("result", proc.stdout)


def _strip_fences(text: str) -> str:
    text = text.strip()
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()


def _extract_json(text: str) -> dict:
    """Pull the first JSON object out of the model's reply (tolerant of stray prose)."""
    t = _strip_fences(text)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise


def _extract_json_list(text: str) -> list:
    """Pull a JSON array out of the model's reply (for multi-event image parsing)."""
    t = _strip_fences(text)
    try:
        d = json.loads(t)
        return d if isinstance(d, list) else [d]
    except json.JSONDecodeError:
        m = re.search(r"\[.*\]", t, re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise


def _norm_event(d: dict) -> dict:
    """Normalize one event dict from image parsing; blanks invalid date/time."""
    date = (d.get("date") or "").strip()
    time = (d.get("time") or "").strip()
    end_time = (d.get("end_time") or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        date = ""
    if not re.fullmatch(r"\d{2}:\d{2}", time):
        time = ""
    if not re.fullmatch(r"\d{2}:\d{2}", end_time):
        end_time = ""
    try:
        rm = int(d.get("remind_min", 1440))
    except (TypeError, ValueError):
        rm = 1440
    import zh
    out = {"date": date, "time": time, "end_time": end_time,
           "title": zh.to_traditional((d.get("title") or "").strip()),
           "suggest": zh.to_traditional((d.get("suggest") or "").strip()),
           "remind_min": rm}
    # Output-side whitelist for the image/edit path (reject, don't coerce):
    # injected/oversized/control content in title/suggest drops the event.
    import schema_guard
    ok, errs = schema_guard.validate(out, IMG_EVENT_SCHEMA)
    if not ok:
        print(f"[nlu._norm_event] schema_guard rejected event: {errs[:2]}",
              file=sys.stderr)
        return None
    return out


def _normalize(d: dict) -> dict:
    out = {
        "is_calendar": bool(d.get("is_calendar", False)),
        "op": d.get("op") or "none",
        "date": (d.get("date") or "").strip(),
        "end_date": (d.get("end_date") or "").strip(),
        "time": (d.get("time") or "").strip(),
        "title": (d.get("title") or "").strip(),
        "query": (d.get("query") or "").strip(),
    }
    try:
        out["remind_min"] = int(d.get("remind_min", 1440))
    except (TypeError, ValueError):
        out["remind_min"] = 1440
    if not out["is_calendar"]:
        out["op"] = "none"
    # validate date shape; drop if malformed
    for k in ("date", "end_date"):
        if out[k] and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", out[k]):
            out[k] = ""
    if out["time"] and not re.fullmatch(r"\d{2}:\d{2}", out["time"]):
        out["time"] = ""
    return out


def parse(message: str, model: str = "claude-haiku-4-5-20251001",
          today: dt.date | None = None, timeout: int = 60) -> dict:
    """Parse a chat message into a normalized calendar-intent dict.

    On any backend failure, returns is_calendar=false / op=none with an "error" key
    so the bot can fail safe (stay silent / decline) rather than crash.
    """
    today = today or dt.date.today()
    weekday = "週" + _WEEKDAYS[today.weekday()]
    import zh
    message = zh.resolve_annotations(message)  # 小楊(海洋的洋) -> 小洋 (deterministic)
    prompt = _PROMPT.format(today=today.isoformat(), weekday=weekday, message=message)
    try:
        raw = _call_claude(prompt, model=model, timeout=timeout)
        out = _normalize(_extract_json(raw))
        # Output-side schema whitelist: reject (fail safe) rather than write through
        # if a free-text field carries injected/oversized/control content.
        import schema_guard
        ok, errs = schema_guard.validate(out, INTENT_SCHEMA)
        if not ok:
            return {"is_calendar": False, "op": "none", "date": "", "end_date": "",
                    "time": "", "title": "", "query": "", "remind_min": 1440,
                    "error": "schema_guard rejected NLU output: " + "; ".join(errs[:3])}
        return out
    except Exception as e:
        return {"is_calendar": False, "op": "none", "date": "", "end_date": "",
                "time": "", "title": "", "query": "", "remind_min": 1440,
                "error": str(e)}


_IMG_HEAD = "你是家庭行事曆「圖片」解析器。今天是 {today}（{weekday}）。\n"
_IMG_VISION_LINE = """\
請讀取圖片檔案：{path}（已自動轉正,若仍略歪請自行修正方向）
**重要：畫面中央是一本攤開的紙本記事曆/行事曆,周圍可能有其他紙張、收據、印刷課表等雜物。
請「只」辨識中央那本記事曆裡的手寫內容,完全忽略背景其他紙張/收據/印刷課表。**
請逐個「日期格」辨識:先認出印刷的日期/星期(例如 27 MONDAY),再讀該格裡的手寫內容
(可能有人名如 Alice、Bob;時間如 7:30、9:00~12:10;中文註記如 安親班、才藝課、補習 等)。
"""
_IMG_OCR_BLOCK = """\
以下是本機 OCR(RapidOCR)的辨識結果,僅供「字形」參考(它分不清主體與背景,且可能把 : 看成 =、夾雜背景雜訊),
請以你看到的圖為準,OCR 只當輔助:
--- OCR 文字開始 ---
{ocr}
--- OCR 文字結束 ---
"""
_IMG_TAIL = """\
請先逐格把每個日期格裡的手寫內容「照原樣」抄出來(人名、數字、時間、符號、中文全部照抄),
看不出的格子標「空白」。
**最重要的原則:忠實抄寫,不要詮釋、不要推測用途、不要自行補充說明。**
例如:看到「4:10」就只記「4:10」,不要寫成「放學接」;看到「Alice」就記「Alice」,不要加「才藝課」除非那格真的有寫。

時間請用「邏輯判斷」轉成 24 小時制(這部分需要推理):
- 手寫常省略上午/下午。請依生活常識判斷:才藝/接送/課後活動多在下午傍晚
  (例如「4:10」通常是 16:10、「6:20」通常是 18:20);上學/早課在上午(「7:30」是 07:30)。
- 若是時間「區間」(例如 7:30~4:10),代表從早到晚一整段,換算成 07:30~16:10。
- 一個日期格若有「多段不同時段」的活動,請拆成多筆事件,每筆一個時段。

然後在最後輸出一個 JSON 陣列(我只會擷取最後出現的 JSON 陣列)。每個元素：
- "date": "YYYY-MM-DD"（依日期格的月日;年份用 {year}）
- "time": "HH:MM"（24 小時制,依上面邏輯換算;區間取開始時間;真的沒時間才 ""）
- "end_time": "HH:MM"（若是時間區間填結束時間,24 小時制;否則 ""）
- "title": 該格手寫的人名/課程/註記照抄(保留原文,別自行加用途說明)
- "remind_min": 1440
空白的格子不要放進陣列。若整本都看不出手寫行程,輸出 []。
所有中文一律用**繁體中文(台灣標準字)**,絕對不要出現簡體字(例如要寫「畢業典禮」不是「畢业典礼」、「放學」不是「放学」)。
"""


_EDIT_PROMPT = """\
你在協助修改一份「待確認」的家庭行事曆清單。今天是 {today}。
目前清單(JSON 陣列,第 1 筆 index 0):
{events}

使用者的修改指示:「{instruction}」

請套用修改後,輸出**修改後的完整 JSON 陣列**,只輸出 JSON、不要其他文字。
規則:
- 欄位維持 date(YYYY-MM-DD)、time(HH:MM 24小時制)、end_time(HH:MM 或 "")、title、remind_min。
- 「第N筆」指清單第 N 項。要刪除就移除該項;要改文字/時間就改對應欄位。
- 時間一律用 24 小時制。沒提到的項目保持原樣。
- 所有中文一律繁體中文(台灣標準字),不要簡體字。
- **附註優先原則**:若使用者寫了一個詞、後面又用括號或補充文字解釋它,而「詞」與「解釋」互相矛盾,
  請以「後面的補充解釋」為準(前面的字常是選字打錯)。例:「小羊(海洋的洋)」→ 採用「小洋」;
  「7點(下午)」→ 採用 19:00。
- 若看到「（正確用字：X）」這種標註,代表該筆應改用 X 這個字,請據此修正並移除該標註。
- 若指示根本不是在改清單(例如閒聊),就原封不動輸出原清單。
"""


def edit_pending(events: list[dict], instruction: str,
                 model: str = "claude-haiku-4-5-20251001",
                 today: dt.date | None = None, timeout: int = 60) -> list[dict]:
    """Apply a natural-language edit instruction to a pending event list.
    Returns the updated list, or [] if the edit couldn't be parsed."""
    today = today or dt.date.today()
    import zh
    instruction = zh.resolve_annotations(instruction)  # 小楊(海洋的洋) -> 小洋 (deterministic)
    prompt = _EDIT_PROMPT.format(today=today.isoformat(),
                                 events=json.dumps(events, ensure_ascii=False),
                                 instruction=instruction)
    try:
        raw = _call_claude(prompt, model=model, timeout=timeout)
        out = [_norm_event(e) for e in _extract_json_list(raw) if isinstance(e, dict)]
        return [e for e in out if e is not None and e["date"] and e["title"]]
    except Exception as e:
        print(f"[nlu.edit_pending] error: {e}", file=sys.stderr)
        return []


_IMG_GLOSSARY = """\
這個家庭常出現的人名/地點/課程名,僅供參考:{terms}
比對規則(很重要,請嚴格遵守):
- 只有當你「實際讀到的字」與某個字典詞「非常接近」——字數相近、且絕大多數單字相同——才採用該字典詞。
  例:讀到「Alce」、字典有「Alice」,字數相近且多數字母相同 → 採用「Alice」。
- 若你讀到的內容與字典詞「字數差很多、或多數字不同」,**請保留你實際讀到的字,不要硬套字典詞**。
  例:讀到「幼華開學」(四個字),雖然字典有「幼稚園」(三個字),但兩者字數與字差很多 → 保留「幼華開學」,不要改成幼稚園。
- 字典是輔助,不是強制。你眼睛看到的字優先;字典只在「幾乎一樣、只差一兩劃」時用來修正。
"""


def parse_image(image_path: str, model: str = "claude-haiku-4-5-20251001",
                today: dt.date | None = None, timeout: int = 120,
                use_vision: bool = False,
                known_terms: list[str] | None = None,
                ocr_text: str | None = None) -> list[dict]:
    """Hybrid image → events. Always runs local RapidOCR for glyphs (strong on
    handwriting). By default (use_vision=False) the OCR text is structured by a fast
    text model — reliable, ~40s. With use_vision=True the original image is also given
    to a vision model as a cross-check — more accurate but much slower (can time out).
    Pass ocr_text to skip re-running OCR (used by consensus passes).
    Returns [] on failure or if nothing is found."""
    today = today or dt.date.today()
    weekday = "週" + _WEEKDAYS[today.weekday()]
    if ocr_text is None:
        try:
            import ocr
            ocr_text = "\n".join(ocr.ocr_lines(image_path)) or "(OCR 無結果)"
        except Exception:
            ocr_text = "(OCR 無結果)"
    prompt = _IMG_HEAD.format(today=today.isoformat(), weekday=weekday)
    if use_vision:
        prompt += _IMG_VISION_LINE.format(path=image_path)
    if known_terms:
        prompt += _IMG_GLOSSARY.format(terms="、".join(known_terms))
    prompt += _IMG_OCR_BLOCK.format(ocr=ocr_text)
    prompt += _IMG_TAIL.format(year=today.year)
    try:
        raw = _call_claude(prompt, model=model, timeout=timeout, allow_read=use_vision)
        events = [_norm_event(e) for e in _extract_json_list(raw) if isinstance(e, dict)]
        usable = [e for e in events if e is not None and e["date"] and e["title"]]
        if not usable:  # surface why, instead of silently returning []
            print(f"[nlu.parse_image] no usable events; raw head={raw[:300]!r}",
                  file=sys.stderr)
        return usable
    except Exception as e:
        print(f"[nlu.parse_image] error: {e}", file=sys.stderr)
        return []


_RECONCILE_PROMPT = """\
下面是同一張家庭行事曆圖片,被「獨立辨識了 {n} 次」的結果(每行一次,JSON 陣列)。今天 {today}。
請比對這幾次結果,產生一份「共識」清單:
- 多次一致的事件 → 直接採用。
- 某欄位(日期/時間/標題)多次「不一致」→ 採用最可能的值,並把該事件的 "uncertain" 設為 true(需人工確認)。
- 只有少數次出現的事件 → 多數次都有就保留(uncertain=false);只有一次出現就保留但 uncertain=true。
- 所有中文一律繁體中文(台灣標準字),不要簡體字。
- **建議修正**:若某筆 title 的中文用詞看起來怪怪的、不像通順的詞(很可能是辨識錯字),
  在該筆加一個 "suggest" 欄位,給出你建議的更通順寫法(例:「2366訪間」→「2306診間」、
  「畢業園遊」→「畢業園遊會」)。title 仍保留原樣照抄;只是多給一個建議。沒問題的筆 suggest 設 ""。
只輸出一個 JSON 陣列,每元素:date(YYYY-MM-DD)、time(HH:MM或"")、end_time(HH:MM或"")、title、suggest、remind_min、uncertain(true/false)。

各次結果:
{candidates}
"""


def parse_image_consensus(image_path: str, model: str = "claude-opus-4-8",
                          today: dt.date | None = None, timeout: int = 180,
                          use_vision: bool = True, known_terms: list[str] | None = None,
                          passes: int = 3,
                          reconcile_model: str = "claude-haiku-4-5-20251001") -> list[dict]:
    """Read the image `passes` times (in parallel) and reconcile into one consensus list.
    Disagreements across passes are flagged with event["uncertain"]=True so the user
    knows what to double-check. Returns events (each with an "uncertain" bool)."""
    import concurrent.futures
    today = today or dt.date.today()
    passes = max(1, int(passes))
    # OCR once, share across passes (avoids concurrent onnx access + re-work)
    try:
        import ocr
        ocr_text = "\n".join(ocr.ocr_lines(image_path)) or "(OCR 無結果)"
    except Exception:
        ocr_text = "(OCR 無結果)"

    def _one(_):
        return parse_image(image_path, model=model, today=today, timeout=timeout,
                           use_vision=use_vision, known_terms=known_terms,
                           ocr_text=ocr_text)

    if passes == 1:
        runs = [_one(0)]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=passes) as ex:
            runs = list(ex.map(_one, range(passes)))
    runs = [r for r in runs if r]
    if not runs:
        return []
    if len(runs) == 1:
        return [{**e, "uncertain": False} for e in runs[0]]

    cand = "\n".join(f"第{i+1}次: {json.dumps(r, ensure_ascii=False)}"
                     for i, r in enumerate(runs))
    prompt = _RECONCILE_PROMPT.format(n=len(runs), today=today.isoformat(),
                                      candidates=cand)
    try:
        raw = _call_claude(prompt, model=reconcile_model, timeout=timeout)
        out = []
        for e in _extract_json_list(raw):
            if not isinstance(e, dict):
                continue
            ne = _norm_event(e)
            if ne is None:
                continue
            ne["uncertain"] = bool(e.get("uncertain", False))
            out.append(ne)
        out = [e for e in out if e["date"] and e["title"]]
        return out or [{**e, "uncertain": False} for e in runs[0]]
    except Exception as ex:
        print(f"[nlu.parse_image_consensus] reconcile error: {ex}", file=sys.stderr)
        return [{**e, "uncertain": False} for e in runs[0]]
