"""The admin's Team page: a live card for each other member -- where their
day is, hours today and this week, the running timer -- and each member's
day to look at, read-only. Not there at all for anyone else."""

import datetime as dt
import html
import re

import pytest

from app import db
from app.models import TimeEntry, User, WorkBlock

THU = dt.date(2026, 11, 12)


@pytest.fixture
def member(app):
    with app.app_context():
        aman = User(username="aman", display_name="Aman")
        aman.set_password("password1")
        db.session.add(aman)
        db.session.commit()
        return aman.id


def as_member(app, member):
    c = app.test_client()
    with c.session_transaction() as s:
        s["_user_id"] = str(member)
        s["_fresh"] = True
    return c


def at_work(app, member, clock):
    clock.set(2026, 11, 12, 11, 0)
    with app.app_context():
        db.session.add(TimeEntry(user_id=member, date=THU, login_time=dt.time(9, 0)))
        db.session.add(TimeEntry(user_id=member, date=dt.date(2026, 11, 10), login_time=dt.time(9, 0),
                                 logout_time=dt.time(17, 0)))
        db.session.add(WorkBlock(user_id=member, date=THU, start_time=dt.time(9, 0), end_time=dt.time(10, 0),
                                 text="Payroll for client A"))
        db.session.commit()


def test_only_an_admin_has_it(app, client, member):
    page = client.get("/dashboard").get_data(as_text=True)
    assert 'href="/team"' in page
    c = as_member(app, member)
    assert 'href="/team"' not in c.get("/dashboard").get_data(as_text=True)
    for url in ("/team", "/api/team", f"/team/{member}"):
        assert c.get(url).status_code == 404, url


def test_the_board(app, client, user_id, member, clock):
    at_work(app, member, clock)
    client.post("/timer/start", data={"text": "Own work"})  # the admin's own timer isn't on the board
    c = as_member(app, member)
    c.post("/timer/start", data={"text": "VAT return for ACME"})
    clock.set(2026, 11, 12, 11, 30)
    page = html.unescape(client.get("/team").get_data(as_text=True))
    cards = re.findall(r'<a class="card team-card.*?</a>', page, re.S)
    assert len(cards) == 1  # members only, not the admin looking
    card = cards[0]
    assert "Aman" in card and "In at 9:00 AM" in card and "2h 30m" in card
    # This week: Tuesday's 8h and today's 2h 30m, of the 48h target.
    assert '<span data-f="week">10h 30m</span>' in card and '<span data-f="target">48h</span>' in card
    assert "VAT return for ACME" in card and "0:30:00" in card
    assert 'data-live="1"' in card and f'href="/team/{member}"' in card

    data = client.get("/api/team").get_json()["members"]
    assert [m["id"] for m in data] == [member]
    assert data[0]["label"] == "In at 9:00 AM" and data[0]["worked_seconds"] == 9000 and data[0]["live"]
    assert data[0]["timer"] == {"text": "VAT return for ACME", "elapsed": 1800}


def test_a_members_day_is_read_only(app, client, member, clock):
    at_work(app, member, clock)
    page = html.unescape(client.get(f"/team/{member}").get_data(as_text=True))
    assert "Thursday 12 November" in page and "Payroll for client A" in page and "Not written" in page
    assert "In at 9:00 AM" in page and "2h 00m" in page
    body = page.split('<section class="card team-day"', 1)[1].split("</section>", 1)[0]
    assert "<form" not in body and "<textarea" not in body and "<input" not in body
    assert f'href="/team/{member}/2026-11-11"' in page  # the day before
    other = html.unescape(client.get(f"/team/{member}/2026-11-10").get_data(as_text=True))
    assert "Tuesday 10 November" in other and "9:00 AM – 5:00 PM" in other
    assert client.get(f"/team/{member}/2026-12-01").headers["Location"].endswith(f"/team/{member}")
    empty = client.get(f"/team/{member}/2026-11-09").get_data(as_text=True)  # not logged in that day
    assert "Nothing logged this day." in empty and "Not written" not in empty
    assert client.get("/team/9999").status_code == 404


def test_members_are_told(app, client, member):
    c = as_member(app, member)
    assert "Your admin can see your timesheet." in c.get("/settings").get_data(as_text=True)
    assert "Your admin can see your timesheet." not in client.get("/settings").get_data(as_text=True)


def test_no_members_yet(client):
    page = client.get("/team").get_data(as_text=True)
    assert "No other members yet." in page and 'href="/settings#team"' in page
