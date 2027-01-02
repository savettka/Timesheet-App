"""Double pay: a day marked 2x on History pays every hour worked on it once
more, on top of the salary and the month's overtime. The hours and their
balance don't change, and a month behind still pays it."""
import datetime as dt
import html
import io
import pathlib
import re
import zipfile
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app import _run_light_migrations, db, logic, weekly_report
from app.models import BreakSegment, EntryChange, Salary, TimeEntry, User

from conftest import a_user

T = dt.time
D = dt.date
MON, TUE = D(2026, 11, 2), D(2026, 11, 3)
# November 2026: 25 workdays of 8h, so Rs 23,000 is Rs 115 an hour.


def a_day(day, start=T(9, 0), end=T(19, 0), **more):
    """Ten hours with an hour's break: nine worked."""
    entry = TimeEntry(date=day, login_time=start, logout_time=end, **more)
    entry.breaks.append(BreakSegment(break_start=T(13, 0), break_end=T(14, 0)))
    return entry


@pytest.fixture
def two_days(app, user_id):
    with app.app_context():
        db.session.add(Salary(user_id=user_id, starts=D(2026, 11, 1), amount=23000))
        for day in (MON, TUE):
            db.session.add(a_day(day, user_id=user_id))
        db.session.commit()


def press(client, day, on, **headers):
    return client.post(f"/history/double/{day}", data={"on": "1" if on else "0"}, headers=headers)


def text(client, url):
    page = html.unescape(client.get(url).get_data(as_text=True))
    return " ".join(re.sub(r"<[^>]+>", " ", page).split())


def flag(app, user_id, day):
    with app.app_context():
        return TimeEntry.query.filter_by(user_id=user_id, date=day).one().double_pay


# ------------------------------------------------------------- the sums

def test_every_hour_is_paid_once_more():
    user = a_user()
    plain = logic.month_pay(user, 23000, 2026, 11, 2)
    pay = logic.month_pay(user, 23000, 2026, 11, 2, double_hours=9)
    assert plain["double_pay"] == 0 and plain["total"] == pytest.approx(23000 + 230)
    assert pay["double_hours"] == 9 and pay["double_pay"] == pytest.approx(9 * 115)
    assert pay["overtime_pay"] == plain["overtime_pay"]
    assert pay["total"] == pytest.approx(23000 + 230 + 1035)


def test_a_month_behind_still_pays_it():
    pay = logic.month_pay(a_user(), 23000, 2026, 11, -20, double_hours=8)
    assert pay["overtime_pay"] == 0 and pay["total"] == pytest.approx(23000 + 920)


def test_the_month_adds_up_its_double_days_and_keeps_its_balance():
    user, now = a_user(), dt.datetime(2026, 11, 12, 14, 0)

    def month(double):
        entries = {d: SimpleNamespace(date=d, login_time=T(9, 0), logout_time=T(18, 0), target_override=None,
                                      breaks=[], double_pay=d in double) for d in (MON, TUE)}
        return logic.month_summary(user, entries, 2026, 11, now.date(), now=now)

    none, one, both = month(()), month((TUE,)), month((MON, TUE))
    assert none["double_hours"] == 0
    assert both["double_hours"] == 2 * one["double_hours"] == none["worked_hours"]
    assert none["balance_hours"] == one["balance_hours"] == both["balance_hours"]
    assert none["worked_hours"] == both["worked_hours"]


# ------------------------------------------------------------ the switch

def test_pressing_it_marks_the_day_and_pressing_again_unmarks_it(app, client, user_id, two_days):
    assert flag(app, user_id, TUE) is False
    answer = press(client, TUE, True, Accept="application/json").get_json()
    assert answer == {"ok": True, "on": True, "title": "Double pay, ₹1,035"}
    assert flag(app, user_id, TUE) is True and flag(app, user_id, MON) is False
    press(client, TUE, True)  # sent twice: still on
    assert flag(app, user_id, TUE) is True
    assert press(client, TUE, False, Accept="application/json").get_json() == {
        "ok": True, "on": False, "title": "Double pay"}
    assert flag(app, user_id, TUE) is False


def test_without_script_it_goes_back_to_the_month(client, two_days):
    answer = press(client, TUE, True)
    assert answer.status_code == 302 and answer.headers["Location"].endswith("/history/2026/11")


def test_only_a_day_of_yours_with_hours(app, client, user_id, two_days):
    with app.app_context():
        other = User(username="other", display_name="Other")
        other.set_password("password1")
        db.session.add(other)
        db.session.flush()
        db.session.add(a_day(D(2026, 11, 4), user_id=other.id))
        db.session.add(TimeEntry(user_id=user_id, date=D(2026, 11, 5), target_override=0.0, leave_type="full"))
        db.session.commit()
        other_id = other.id
    for day in ("2026-11-04", "2026-11-05", "2026-11-06", "not-a-day"):
        assert press(client, day, True).status_code == 404, day
    assert flag(app, other_id, D(2026, 11, 4)) is False
    assert app.test_client().post(f"/history/double/{TUE}", data={"on": "1"}).status_code in (302, 401)
    assert flag(app, user_id, TUE) is False


def test_history_has_it_on_worked_days_only(client, two_days):
    press(client, TUE, True)
    page = client.get("/history/2026/11").get_data(as_text=True)
    buttons = re.findall(r'<button type="submit" class="dbl-btn"([^>]*)>', page)
    assert len(buttons) == 2
    assert 'aria-pressed="false"' in buttons[0] and 'aria-label="Double pay on Mon 02 Nov"' in buttons[0]
    assert 'aria-pressed="true"' in buttons[1] and 'title="Double pay, ₹1,035"' in buttons[1]


def test_no_salary_no_switch(app, client, user_id):
    with app.app_context():
        db.session.add(a_day(MON, user_id=user_id))
        db.session.commit()
    assert "dbl-btn" not in client.get("/history/2026/11").get_data(as_text=True)


def test_the_script_answers_a_press_before_the_page_wait_spinner():
    js = (pathlib.Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")
    body = js.split("function initDouble()", 1)[1].split("\n  }\n", 1)[0]
    assert 'table.addEventListener("submit"' in body and 'document.addEventListener("submit"' not in body


# ------------------------------------------------------- where it shows

def test_pay_shows_it_apart_from_overtime(client, two_days):
    before = text(client, "/pay")
    assert "double pay" not in before
    press(client, TUE, True)
    after = text(client, "/pay")
    assert "+ ₹1,035 double pay 9h" in after      # the month at the top
    assert after.count("₹1,035 double pay") == 3  # its row, and all months
    figure = lambda page: int(re.search(r"so far ₹([\d,]+)", page)[1].replace(",", ""))
    assert figure(after) - figure(before) == 1035


def test_home_calendar_and_the_live_figures(client, two_days):
    assert "double pay" not in text(client, "/dashboard") and "double pay" not in text(client, "/calendar/2026/11")
    before = client.get("/api/status").get_json()["month"]
    assert before["end_note"] == "₹23,000 + overtime"
    press(client, TUE, True)
    after = client.get("/api/status").get_json()["month"]
    assert after["end_note"] == "₹23,000 + overtime + ₹1,035 double pay"
    assert after["overtime_pay"] == before["overtime_pay"] and after["balance"] == before["balance"]
    assert after["total"] != before["total"]
    home = text(client, "/dashboard")
    assert after["end_note"] in home and after["total"] in home
    assert "+ ₹1,035 double pay" in text(client, "/calendar/2026/11")


def test_the_weekly_email_says_it(app, client, user_id, two_days):
    def report():
        with app.test_request_context():
            r = weekly_report.build_report(db.session.get(User, user_id), MON, dt.datetime(2026, 11, 9, 9, 0))
            return r, weekly_report.render_text(r), weekly_report.render_html(r)

    r, words, page = report()
    assert r["double_pay"] is None and "double pay" not in words + page
    press(client, TUE, True)
    r, words, page = report()
    assert r["double_pay"] == "₹1,035" and "double pay ₹1,035" in words and "double pay" in page


def test_the_downloads_stay_about_hours(app, client, user_id, two_days):
    def sheet():
        book = zipfile.ZipFile(io.BytesIO(client.get("/history/2026/11/export.xlsx").data))
        return [book.read(name) for name in book.namelist() if name.startswith("xl/worksheets/sheet")]

    before = sheet()
    press(client, TUE, True)
    assert before and sheet() == before


# ------------------------------------------------------------ kept safe

def test_saving_the_day_keeps_it(app, client, user_id, two_days):
    press(client, TUE, True)
    client.post(f"/entry/{TUE}", data={"login_time": "09:00", "logout_time": "18:00"})
    assert flag(app, user_id, TUE) is True


def test_it_is_in_the_days_changes_without_marking_it_by_hand(app, client, user_id, two_days):
    press(client, TUE, True)
    press(client, TUE, False)
    with app.app_context():
        rows = [(c.field, c.old_value, c.new_value) for c in EntryChange.query.order_by(EntryChange.id)]
    assert rows == [("Double pay", "", "On"), ("Double pay", "On", "")]
    assert "Double pay" in text(client, f"/entry/{TUE}")
    assert "By hand" not in text(client, "/history/2026/11")


def test_a_database_from_before_gets_the_column(app, user_id, two_days):
    with app.app_context():
        with db.engine.begin() as conn:
            conn.execute(sa.text("ALTER TABLE time_entry DROP COLUMN double_pay"))
        _run_light_migrations()
        _run_light_migrations()  # and again is nothing
        assert [e.double_pay for e in TimeEntry.query.all()] == [False, False]
