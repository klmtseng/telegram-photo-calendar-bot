import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nlu
import ocr


def _box(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def test_ocr_row_grouping_and_conf_filter(monkeypatch):
    fake_res = [
        (_box(10, 10, 50, 30), "10:00", 0.9),
        (_box(60, 12, 120, 32), "提琴", 0.8),
        (_box(10, 60, 50, 80), "13:30", 0.9),
        (_box(60, 62, 120, 82), "寰宇", 0.95),
        (_box(10, 200, 90, 220), "noise", 0.1),   # below min_conf -> dropped
    ]
    monkeypatch.setattr(ocr, "_get_engine", lambda: (lambda p: (fake_res, None)))
    lines = ocr.ocr_lines("x.png")
    assert lines == ["10:00 提琴", "13:30 寰宇"]


def test_ocr_empty_on_engine_error(monkeypatch):
    def boom():
        raise RuntimeError("no model")
    monkeypatch.setattr(ocr, "_get_engine", boom)
    assert ocr.ocr_lines("x.png") == []


def test_parse_image_injects_ocr_text(monkeypatch):
    captured = {}
    monkeypatch.setattr(ocr, "ocr_lines", lambda p, **k: ["10:00 提琴", "13:30 寰宇"])

    def fake_call(prompt, model, timeout=60, allow_read=False):
        captured["prompt"] = prompt
        captured["model"] = model
        return '[{"date":"2026-06-28","time":"10:00","title":"提琴"}]'

    monkeypatch.setattr(nlu, "_call_claude", fake_call)
    evs = nlu.parse_image("x.png", model="claude-sonnet-4-6", today=dt.date(2026, 6, 27))
    assert evs and evs[0]["title"] == "提琴"
    # OCR text was handed to the model, and the configured vision model was used
    assert "提琴" in captured["prompt"] and "寰宇" in captured["prompt"]
    assert captured["model"] == "claude-sonnet-4-6"


def test_consensus_reconciles_and_flags_uncertain(monkeypatch):
    monkeypatch.setattr(ocr, "ocr_lines", lambda p, **k: ["x"])
    monkeypatch.setattr(nlu, "parse_image", lambda *a, **k:
                        [{"date": "2026-06-20", "time": "", "end_time": "",
                          "title": "成發", "remind_min": 1440}])
    monkeypatch.setattr(nlu, "_call_claude", lambda *a, **k:
                        '[{"date":"2026-06-20","title":"成發儀式","uncertain":true}]')
    out = nlu.parse_image_consensus("x.jpg", passes=3, today=dt.date(2026, 6, 28))
    assert len(out) == 1 and out[0]["uncertain"] is True and out[0]["title"] == "成發儀式"


def test_consensus_carries_suggest(monkeypatch):
    monkeypatch.setattr(ocr, "ocr_lines", lambda p, **k: ["x"])
    monkeypatch.setattr(nlu, "parse_image", lambda *a, **k:
                        [{"date": "2026-06-23", "time": "", "end_time": "",
                          "title": "吳崇輝 2366訪間", "remind_min": 1440}])
    monkeypatch.setattr(nlu, "_call_claude", lambda *a, **k:
                        '[{"date":"2026-06-23","title":"吳崇輝 2366訪間",'
                        '"suggest":"吳崇輝 2306診間","uncertain":false}]')
    out = nlu.parse_image_consensus("x.jpg", passes=3, today=dt.date(2026, 6, 23))
    assert out[0]["suggest"] == "吳崇輝 2306診間" and out[0]["title"] == "吳崇輝 2366訪間"


def test_consensus_single_pass_skips_reconcile(monkeypatch):
    monkeypatch.setattr(ocr, "ocr_lines", lambda p, **k: ["x"])
    monkeypatch.setattr(nlu, "parse_image", lambda *a, **k:
                        [{"date": "2026-06-20", "time": "", "end_time": "",
                          "title": "成發儀式", "remind_min": 1440}])
    # reconcile would raise (no mock); passes=1 must skip it
    def _boom(*a, **k):
        raise AssertionError("reconcile should not run for passes=1")
    monkeypatch.setattr(nlu, "_call_claude", _boom)
    out = nlu.parse_image_consensus("x.jpg", passes=1, today=dt.date(2026, 6, 28))
    assert out[0]["uncertain"] is False


def test_parse_image_works_when_ocr_unavailable(monkeypatch):
    # OCR returns nothing -> still attempt pure-vision via the LLM
    monkeypatch.setattr(ocr, "ocr_lines", lambda p, **k: [])
    monkeypatch.setattr(nlu, "_call_claude",
                        lambda *a, **k: '[{"date":"2026-06-28","title":"露營"}]')
    evs = nlu.parse_image("x.png", today=dt.date(2026, 6, 27))
    assert evs and evs[0]["title"] == "露營"
