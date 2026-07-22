"""Local OCR via RapidOCR (PP-OCR onnx models) — CPU only, no API key, no AVX2 needed.

Used as the first stage of the hybrid image pipeline: RapidOCR recognises the glyphs
(stronger than a cheap vision pass on handwriting), then the LLM structures the text
into calendar events. The heavy engine is constructed once (lazy singleton).
"""
from __future__ import annotations

_engine = None


def _get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def _orientation_score(img_rgb) -> float:
    """Higher = more confidently-recognized text. Used to find the upright rotation."""
    try:
        res, _ = _get_engine()(img_rgb)
    except Exception:
        return 0.0
    if not res:
        return 0.0
    return sum((conf or 0.0) * len(str(text)) for _, text, conf in res
               if (conf or 0.0) >= 0.5)


def auto_orient(src_path: str, dst_path: str | None = None,
                downscale: int = 1500) -> tuple[int, dict]:
    """Detect the upright orientation by scoring RapidOCR over 0/90/180/270° and
    rewrite the image upright. Returns (chosen_angle, {angle: score}). Best-effort:
    on any failure leaves the image untouched and returns (0, {})."""
    try:
        from PIL import Image
        import numpy as np
    except Exception:
        return 0, {}
    try:
        im = Image.open(src_path).convert("RGB")
    except Exception:
        return 0, {}
    small = im.copy()
    small.thumbnail((downscale, downscale))
    scores: dict[int, float] = {}
    for a in (0, 90, 180, 270):
        rot = small.rotate(-a, expand=True)  # negative = clockwise
        scores[a] = _orientation_score(np.array(rot))
    best = max(scores, key=scores.get)
    dst = dst_path or src_path
    try:
        (im if best == 0 else im.rotate(-best, expand=True)).save(dst)
    except Exception:
        return 0, scores
    return best, scores


def ocr_lines(image_path: str, min_conf: float = 0.3) -> list[str]:
    """Return OCR'd text grouped into visual rows (top→bottom, left→right).

    Each returned string is one row, tokens joined by spaces — e.g. "10:00 提琴".
    Returns [] if OCR finds nothing or errors out (caller falls back to pure vision).
    """
    try:
        res, _ = _get_engine()(image_path)
    except Exception:
        return []
    if not res:
        return []

    dets = []
    for box, text, conf in res:
        if conf is not None and conf < min_conf:
            continue
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        dets.append({"cy": sum(ys) / len(ys), "x": min(xs),
                     "h": max(ys) - min(ys), "text": str(text).strip()})
    if not dets:
        return []

    # row threshold ~ 60% of median glyph height
    heights = sorted(d["h"] for d in dets)
    thr = max(8.0, 0.6 * heights[len(heights) // 2])

    dets.sort(key=lambda d: d["cy"])
    rows: list[list[dict]] = []
    for d in dets:
        if rows and abs(d["cy"] - rows[-1][0]["cy"]) <= thr:
            rows[-1].append(d)
        else:
            rows.append([d])

    lines = []
    for row in rows:
        row.sort(key=lambda d: d["x"])
        joined = " ".join(d["text"] for d in row if d["text"])
        if joined:
            lines.append(joined)
    return lines
