import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import export

EVENTS = [
    {"id": "a1", "date": "2026-06-18", "time": "08:00", "end_time": "",
     "title": "畢業典禮", "remind_min": 1440},
    {"id": "a2", "date": "2026-06-20", "time": "", "end_time": "",
     "title": "成發儀式", "remind_min": 0},
    {"id": "a3", "date": "2026-06-28", "time": "13:30", "end_time": "16:30",
     "title": "寰宇放學", "remind_min": 60},
]


def test_ics_structure(tmp_path):
    p = str(tmp_path / "c.ics")
    export.to_ics(EVENTS, p)
    txt = open(p, encoding="utf-8").read()
    assert txt.startswith("BEGIN:VCALENDAR") and "END:VCALENDAR" in txt
    assert "SUMMARY:畢業典禮" in txt
    assert "DTSTART:20260618T080000" in txt          # timed event
    assert "DTSTART;VALUE=DATE:20260620" in txt       # all-day event
    assert "DTEND:20260628T163000" in txt             # explicit end_time used
    assert "BEGIN:VALARM" in txt and "TRIGGER:-PT1440M" in txt
    assert txt.count("BEGIN:VEVENT") == 3


def test_xlsx_creates_month_sheet(tmp_path):
    import openpyxl
    p = str(tmp_path / "c.xlsx")
    export.to_xlsx(EVENTS, p)
    assert os.path.exists(p)
    wb = openpyxl.load_workbook(p)
    assert "2026-06" in wb.sheetnames
    # the 18th cell should mention 畢業典禮 somewhere in the sheet
    ws = wb["2026-06"]
    joined = "\n".join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    assert "畢業典禮" in joined and "成發儀式" in joined
