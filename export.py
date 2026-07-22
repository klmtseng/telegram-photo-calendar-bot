#!/usr/bin/env python3
"""Export the family calendar ledger to portable formats.

  --ics  PATH   iCalendar file — importable into Apple Calendar AND Google Calendar
  --xlsx PATH   Excel month-grid calendar (一~日 columns, events in day cells)

With no args, writes both into media/ with a timestamp. Reads calendar_store ledger.
"""
from __future__ import annotations

import argparse
import calendar as _cal
import datetime as dt
import os

import calendar_store as store

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WD = ["一", "二", "三", "四", "五", "六", "日"]


# ---------------------------------------------------------------------------
# ICS (iCalendar) — Apple Calendar + Google Calendar both import this
# ---------------------------------------------------------------------------
def _ics_escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;")
                .replace(",", "\\,").replace("\n", "\\n"))


def _fold(line: str) -> str:
    # RFC5545: lines >75 octets should be folded; simple byte-safe fold
    out, cur = [], line
    while len(cur.encode("utf-8")) > 73:
        # cut at a char boundary under the byte limit
        i = 1
        while len(cur[:i].encode("utf-8")) <= 73:
            i += 1
        out.append(cur[:i - 1])
        cur = " " + cur[i - 1:]
    out.append(cur)
    return "\r\n".join(out)


def to_ics(events: list[dict], path: str) -> str:
    now = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//family-calendar-bot//TW//ZH-TW", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:家庭行事曆"]
    for e in events:
        try:
            d = dt.date.fromisoformat(e["date"])
        except (ValueError, KeyError):
            continue
        uid = f"{e.get('id', now)}@family-cal-bot"
        lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{now}"]
        t = e.get("time", "")
        if t:
            hh, mm = (t.split(":") + ["0"])[:2]
            start = d.strftime("%Y%m%d") + f"T{int(hh):02d}{int(mm):02d}00"
            et = e.get("end_time", "")
            if et:
                eh, em = (et.split(":") + ["0"])[:2]
                end = d.strftime("%Y%m%d") + f"T{int(eh):02d}{int(em):02d}00"
            else:
                end_dt = dt.datetime(d.year, d.month, d.day, int(hh), int(mm)) + dt.timedelta(hours=1)
                end = end_dt.strftime("%Y%m%dT%H%M%S")
            lines += [f"DTSTART:{start}", f"DTEND:{end}"]
        else:
            lines += [f"DTSTART;VALUE=DATE:{d.strftime('%Y%m%d')}",
                      f"DTEND;VALUE=DATE:{(d + dt.timedelta(days=1)).strftime('%Y%m%d')}"]
        lines.append(f"SUMMARY:{_ics_escape(e.get('title', ''))}")
        rm = int(e.get("remind_min", 0) or 0)
        if rm > 0:
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:提醒",
                      f"TRIGGER:-PT{rm}M", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    body = "\r\n".join(_fold(ln) for ln in lines) + "\r\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    return path


# ---------------------------------------------------------------------------
# XLSX — month-grid calendar (Mon..Sun columns, events inside day cells)
# ---------------------------------------------------------------------------
def to_xlsx(events: list[dict], path: str) -> str:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill, Border, Side

    by_day: dict[str, list[dict]] = {}
    for e in events:
        by_day.setdefault(e.get("date", ""), []).append(e)
    months = sorted({d[:7] for d in by_day if d})

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="CCCCCC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    hdr_fill = PatternFill("solid", fgColor="4472C4")
    for ym in months or [dt.date.today().strftime("%Y-%m")]:
        y, m = int(ym[:4]), int(ym[5:7])
        ws = wb.create_sheet(ym)
        ws.append([f"{y} 年 {m} 月"])
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=7)
        ws.cell(1, 1).font = Font(bold=True, size=14)
        ws.cell(1, 1).alignment = Alignment(horizontal="center")
        ws.append([f"週{w}" for w in WD])
        for c in range(1, 8):
            cell = ws.cell(2, c)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = hdr_fill
            cell.alignment = Alignment(horizontal="center")
        row = 3
        for week in _cal.Calendar(firstweekday=0).monthdayscalendar(y, m):
            for col, day in enumerate(week, 1):
                cell = ws.cell(row, col)
                cell.border = border
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if day == 0:
                    continue
                ds = f"{y:04d}-{m:02d}-{day:02d}"
                txt = [str(day)]
                for e in sorted(by_day.get(ds, []), key=lambda x: x.get("time", "")):
                    t = e.get("time", "")
                    if t and e.get("end_time"):
                        t = f"{t}~{e['end_time']}"
                    txt.append((f"{t} " if t else "") + e.get("title", ""))
                cell.value = "\n".join(txt)
            ws.row_dimensions[row].height = 70
            row += 1
        for c in range(1, 8):
            ws.column_dimensions[chr(64 + c)].width = 22
    wb.save(path)
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ics")
    ap.add_argument("--xlsx")
    args = ap.parse_args()
    events = store.current_events()
    if not args.ics and not args.xlsx:
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        outdir = os.path.join(BASE_DIR, "media")
        os.makedirs(outdir, exist_ok=True)
        args.ics = os.path.join(outdir, f"family_calendar_{stamp}.ics")
        args.xlsx = os.path.join(outdir, f"family_calendar_{stamp}.xlsx")
    if args.ics:
        print("ICS  ->", to_ics(events, args.ics))
    if args.xlsx:
        print("XLSX ->", to_xlsx(events, args.xlsx))
    print(f"({len(events)} events)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
