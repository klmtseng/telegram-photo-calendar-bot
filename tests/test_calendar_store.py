import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import calendar_store as store


def test_add_list_update_cancel(tmp_path):
    p = str(tmp_path / "events.jsonl")

    e1 = store.add_event("2026-07-03", "19:00", "全家聚餐", by="爸", path=p)
    e2 = store.add_event("2026-07-10", "", "暑假開始", by="媽", path=p)

    evs = store.current_events(p)
    assert len(evs) == 2
    # sorted by date
    assert evs[0]["id"] == e1["id"]
    assert evs[0]["title"] == "全家聚餐"

    # update time
    store.update_event(e1["id"], time="20:00", path=p)
    evs = store.current_events(p)
    got = next(e for e in evs if e["id"] == e1["id"])
    assert got["time"] == "20:00"
    assert got["title"] == "全家聚餐"  # untouched

    # cancel one
    store.cancel_event(e2["id"], path=p)
    evs = store.current_events(p)
    assert len(evs) == 1
    assert evs[0]["id"] == e1["id"]


def test_append_only_no_inplace_edit(tmp_path):
    p = str(tmp_path / "events.jsonl")
    e = store.add_event("2026-07-03", "19:00", "聚餐", path=p)
    store.update_event(e["id"], time="20:00", path=p)
    store.cancel_event(e["id"], path=p)
    # 3 ops appended, nothing rewritten
    with open(p) as f:
        lines = [ln for ln in f if ln.strip()]
    assert len(lines) == 3


def test_queries(tmp_path):
    p = str(tmp_path / "events.jsonl")
    store.add_event("2026-07-03", "19:00", "聚餐", path=p)
    store.add_event("2026-07-05", "", "露營", path=p)
    store.add_event("2026-08-01", "", "生日", path=p)

    assert len(store.events_on("2026-07-03", path=p)) == 1
    assert len(store.events_between("2026-07-01", "2026-07-31", path=p)) == 2
    assert len(store.list_upcoming(10, from_date="2026-07-04", path=p)) == 2
    assert store.find_by_title("露營", path=p)[0]["date"] == "2026-07-05"


def test_corrupt_line_tolerated(tmp_path):
    p = str(tmp_path / "events.jsonl")
    store.add_event("2026-07-03", "19:00", "聚餐", path=p)
    with open(p, "a") as f:
        f.write("this is not json\n")
    assert len(store.current_events(p)) == 1
