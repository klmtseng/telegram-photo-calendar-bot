"""Force Traditional Chinese (Taiwan standard) on any text — no simplified chars.

Uses OpenCC s2twp (simplified→traditional Taiwan, with phrase conversion). Best-effort:
if OpenCC is unavailable or errors, returns the text unchanged.
"""
from __future__ import annotations

_cc = None
_tried = False


def _engine():
    global _cc, _tried
    if _cc is None and not _tried:
        _tried = True
        try:
            import opencc
            for cfg in ("s2twp", "s2tw", "s2t"):
                try:
                    _cc = opencc.OpenCC(cfg)
                    break
                except Exception:
                    continue
        except Exception:
            _cc = None
    return _cc


def to_traditional(text: str) -> str:
    if not text:
        return text
    cc = _engine()
    if cc is None:
        return text
    try:
        return cc.convert(text)
    except Exception:
        return text


import re

# "(○○的X)" style clarification, e.g. (海洋的洋) → the intended character is 洋
_PAREN = re.compile(r"[（(]([^（()）]*)[)）]")
_DE_X = re.compile(r"的(.)")


def _is_cjk(ch: str) -> bool:
    return "一" <= ch <= "鿿"


def resolve_annotations(text: str) -> str:
    """Deterministically apply "X(○○的Y)" clarifications: when the user spells out a
    character via "…的Y", replace any HOMOPHONE of Y earlier in the text with Y (the
    deliberate clarification wins over a quick mis-typed homophone), then drop that
    parenthetical. Non-clarification parentheses (e.g. (下午)) are left untouched.
    Falls back to returning the text unchanged if pypinyin is unavailable."""
    if not text or ("的" not in text):
        return text
    try:
        from pypinyin import lazy_pinyin
    except Exception:
        return text

    clarified: list[str] = []

    def _collect(m):
        chars = [mm.group(1) for mm in _DE_X.finditer(m.group(1))
                 if _is_cjk(mm.group(1))]
        if chars:
            clarified.extend(chars)
            return ""  # strip clarification parens
        return m.group(0)  # keep other parens (e.g. (下午))

    body = _PAREN.sub(_collect, text)
    for x in clarified:
        try:
            px = lazy_pinyin(x)
        except Exception:
            continue
        body = "".join(
            x if (ch != x and _is_cjk(ch) and lazy_pinyin(ch) == px) else ch
            for ch in body
        )
    # Anti-rigidity: clarifications we couldn't place deterministically (e.g. a
    # shape-error, not a homophone) are NOT dropped — pass them to the LLM as an
    # explicit, normalized directive so the flexible layer can still honor them.
    missing = list(dict.fromkeys(x for x in clarified if x not in body))
    if missing:
        body = body.strip() + "（正確用字：" + "、".join(missing) + "）"
    return body.strip()
