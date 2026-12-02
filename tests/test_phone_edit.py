"""On a phone the Timesheet's Day list can be changed: a tap on a line opens
a sheet to change or delete it, and Add a line opens it empty. The sheet
saves through /calendar/line and comes back to the same day."""

import datetime as dt
import re

from app import db
from app.models import TimeEntry, WorkBlock

THU = dt.date(2026, 11, 12)


def day_with_a_line(app, user_id, clock):
    clock.set(2026, 11, 12, 15, 0)
    with app.app_context():
        db.session.add(TimeEntry(user_id=user_id, date=THU, login_time=dt.time(13, 0)))
        block = WorkBlock(user_id=user_id, date=THU, start_time=dt.time(13, 0), end_time=dt.time(14, 0),
                          text="Payslips for November")
        db.session.add(block)
        db.session.commit()
        return block.id


def test_the_list_opens_a_sheet(app, client, user_id, clock):
    block_id = day_with_a_line(app, user_id, clock)
    page = client.get("/timesheet").get_data(as_text=True)
    tap = re.search(r'<li class="ta-line is-tap"[^>]*>', page).group(0)
    assert f'data-id="{block_id}"' in tap and 'data-start="13:00"' in tap and 'data-end="14:00"' in tap
    assert 'data-text="Payslips for November"' in tap and 'role="button"' in tap
    assert 'class="btn btn-secondary ts-read-add"' in page
    sheet = re.search(r'<dialog class="pf-pop ts-sheet" id="ts-sheet".*?</dialog>', page, re.S).group(0)
    assert 'action="/calendar/line"' in sheet and 'name="back" value="/timesheet"' in sheet
    assert 'name="date" value="2026-11-12"' in sheet and 'class="grow-text"' in sheet


def test_the_sheet_saves_back_to_the_day(app, client, user_id, clock):
    block_id = day_with_a_line(app, user_id, clock)
    r = client.post("/calendar/line", data={"date": "2026-11-12", "id": str(block_id), "start": "13:00",
                                            "end": "14:30", "text": "Payslips and P32", "back": "/timesheet"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/timesheet")
    r = client.post("/calendar/line", data={"date": "2026-11-12", "id": "", "start": "14:30", "end": "15:00",
                                            "text": "VAT return", "back": "/timesheet/2026-11-12"})
    assert r.headers["Location"].endswith("/timesheet/2026-11-12")
    with app.app_context():
        got = sorted((b.start_time, b.end_time, b.text) for b in WorkBlock.query.filter_by(date=THU))
    assert got == [(dt.time(13, 0), dt.time(14, 30), "Payslips and P32"),
                   (dt.time(14, 30), dt.time(15, 0), "VAT return")]


def test_only_this_apps_pages_are_gone_back_to(app, client, user_id, clock):
    day_with_a_line(app, user_id, clock)
    for back in ("//evil.example/timesheet", "/settings", "https://evil.example"):
        r = client.post("/calendar/line", data={"date": "2026-11-12", "id": "", "start": "14:00", "end": "14:30",
                                                "text": "x", "back": back})
        assert r.headers["Location"].endswith("/calendar/week"), back


def test_delete_from_the_sheet(app, client, user_id, clock):
    block_id = day_with_a_line(app, user_id, clock)
    r = client.post(f"/line/{block_id}/delete", data={"back": "/timesheet"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/timesheet")
    with app.app_context():
        assert db.session.get(WorkBlock, block_id).text == ""
