"""/api/export/lines: one account's saved Timesheet lines for another program
to read. There only with a token and a username set, and only to whoever
sends the token."""

import datetime as dt

import pytest

from app import db
from app.models import TimeEntry, User, WorkBlock

THU = dt.date(2026, 11, 12)
WED = dt.date(2026, 11, 11)
URL = "/api/export/lines?from=2026-11-01"
KEY = {"Authorization": "Bearer let-me-read"}


@pytest.fixture
def anon(app, user_id):
    """Nobody signed in: the token is all that counts."""
    app.config["EXPORT_TOKEN"] = "let-me-read"
    app.config["EXPORT_USER"] = "tester"
    return app.test_client()


def line(user_id, day, start, end, text):
    db.session.add(WorkBlock(user_id=user_id, date=day, start_time=dt.time(*start), end_time=dt.time(*end),
                             text=text))


def test_not_there_until_it_is_set_up(app, client):
    assert client.get(URL, headers=KEY).status_code == 404
    app.config["EXPORT_TOKEN"] = "let-me-read"  # a token alone names nobody
    assert client.get(URL, headers=KEY).status_code == 404


def test_only_with_the_token(anon, client):
    assert anon.get(URL).status_code == 404
    assert anon.get(URL, headers={"Authorization": "Bearer wrong"}).status_code == 404
    assert anon.get(URL, headers={"Authorization": "let-me-read"}).status_code == 404
    # Being signed in isn't the token.
    assert client.get(URL).status_code == 404
    assert anon.get(URL, headers=KEY).status_code == 200


def test_an_unknown_username_gives_nothing(app, anon):
    app.config["EXPORT_USER"] = "nobody"
    assert anon.get(URL, headers=KEY).status_code == 404


def test_the_lines(app, anon, user_id):
    with app.app_context():
        other = User(username="aman")
        other.set_password("password1")
        db.session.add(other)
        db.session.commit()
        line(other.id, THU, (9, 0), (10, 0), "Someone else's work")
        line(user_id, THU, (9, 30), (10, 45), "  Payroll for client A ")
        line(user_id, THU, (13, 0), (13, 30), "Break")
        line(user_id, THU, (14, 0), (15, 0), "")  # a deleted line
        line(user_id, WED, (23, 0), (0, 0), "Up to midnight")
        line(user_id, dt.date(2026, 10, 31), (9, 0), (10, 0), "Before the date asked for")
        db.session.commit()
    answer = anon.get(URL, headers=KEY)
    assert answer.headers["Cache-Control"] == "no-store"
    data = answer.get_json()
    assert data["zone"]
    assert [(row["date"], row["start"], row["end"], row["text"]) for row in data["lines"]] == [
        ("2026-11-11", 1380, 1440, "Up to midnight"),
        ("2026-11-12", 570, 645, "Payroll for client A"),
    ]
    assert all(isinstance(row["id"], int) for row in data["lines"])


def test_a_line_after_midnight_on_an_overnight_shift(app, anon, user_id):
    with app.app_context():
        db.session.add(TimeEntry(user_id=user_id, date=WED, login_time=dt.time(15, 0), logout_time=dt.time(1, 0)))
        line(user_id, WED, (0, 15), (0, 45), "After midnight")
        db.session.commit()
    rows = anon.get(URL, headers=KEY).get_json()["lines"]
    assert [(row["date"], row["start"], row["end"]) for row in rows] == [("2026-11-11", 1455, 1485)]


def test_the_date_asked_for(anon):
    assert anon.get("/api/export/lines", headers=KEY).status_code == 400
    assert anon.get("/api/export/lines?from=yesterday", headers=KEY).status_code == 400
    assert anon.get("/api/export/lines?from=2020-01-01", headers=KEY).status_code == 400


def test_it_stays_on_the_servers_own_address(app):
    """With a domain set, pages opened here go on to it; this doesn't."""
    app.config["PUBLIC_URL"] = "https://example.test"
    app.config["EXPORT_TOKEN"] = "let-me-read"
    app.config["EXPORT_USER"] = "tester"
    c = app.test_client()
    assert c.get("/login").status_code == 302
    assert c.get(URL, headers=KEY).status_code == 404  # no such user here, but not sent on
