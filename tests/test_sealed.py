"""What's kept encrypted in the database (app/sealed.py): with a key set, a
copied database file shows no task words, notes, pay or email addresses.
Without one, everything is stored as it always was."""
import datetime as dt
import json
import re

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app import create_app, db, sealed
from app.models import (BalanceAdjustment, PayExtra, PayRecord, Salary, TimeEntry, User, WeekTemplate,
                        WorkBlock)
from conftest import TestConfig

T = dt.time
THU = dt.date(2026, 11, 12)
KEY = "test-only-data-key-0123456789-abcdefghij"
OTHER_KEY = "another-data-key-9876543210-zyxwvutsrqp"


class SealedConfig(TestConfig):
    DATA_KEY = KEY


@pytest.fixture
def sealed_app(clock):
    application = create_app(SealedConfig)
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture
def sealed_client(sealed_app):
    with sealed_app.app_context():
        user = User(username="tester", display_name="Test User", is_admin=True)
        user.set_password("password1")
        db.session.add(user)
        db.session.commit()
        user_id = user.id
    signed_in = sealed_app.test_client()
    with signed_in.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True
    signed_in.user_id = user_id
    return signed_in


def raw(sql):
    """A column as the database file holds it."""
    return [row[0] for row in db.session.execute(sa.text(sql))]


def a_full_account():
    """One of everything that's sealed. Returns the user's id."""
    user = User(username="asha", email="asha@example.com", timer_text="Bank rec for a client",
                ics_token="calendar-secret-0123456789")
    user.set_password("password1")
    db.session.add(user)
    db.session.flush()
    db.session.add(TimeEntry(user_id=user.id, date=THU, login_time=T(9, 0), notes="Left early for the dentist",
                             leave_label="Hospital visit", leave_type="half", target_override=4.0))
    block = WorkBlock(user_id=user.id, date=THU, start_time=T(9, 0), end_time=T(10, 0), text="VAT return")
    block.copied = block.copy_mark()
    db.session.add(block)
    db.session.add(Salary(user_id=user.id, starts=dt.date(2026, 11, 1), amount=54321.5))
    db.session.add(PayRecord(user_id=user.id, month=dt.date(2026, 10, 1), paid=50123.25))
    db.session.add(PayExtra(user_id=user.id, month=dt.date(2026, 10, 1), bonus=61234.5, food=71234.5))
    db.session.add(WeekTemplate(user_id=user.id, name="Usual", lines=json.dumps(
        [{"weekday": 0, "start": 540, "end": 600, "text": "Payroll run"}])))
    db.session.add(BalanceAdjustment(user_id=user.id, date=THU, hours=2.0, reason="Time off in lieu"))
    db.session.commit()
    return user.id


SEALED = (
    ("SELECT text FROM work_block", "VAT return"),
    ("SELECT copied FROM work_block", "VAT return"),
    ("SELECT notes FROM time_entry", "dentist"),
    ("SELECT leave_label FROM time_entry", "Hospital"),
    ("SELECT timer_text FROM user WHERE username = 'asha'", "Bank rec"),
    ("SELECT email FROM user WHERE username = 'asha'", "asha@example.com"),
    ("SELECT ics_token FROM user WHERE username = 'asha'", "calendar-secret"),
    ("SELECT amount FROM salary", "54321"),
    ("SELECT paid FROM pay_record", "50123"),
    ("SELECT bonus FROM pay_extra", "61234"),
    ("SELECT food FROM pay_extra", "71234"),
    ("SELECT lines FROM week_template", "Payroll run"),
    ("SELECT reason FROM balance_adjustment", "lieu"),
)


def check_reads_back(user_id):
    db.session.expire_all()
    user = db.session.get(User, user_id)
    entry = TimeEntry.query.filter_by(user_id=user_id).one()
    block = WorkBlock.query.filter_by(user_id=user_id).one()
    assert (user.email, user.timer_text, user.ics_token) == (
        "asha@example.com", "Bank rec for a client", "calendar-secret-0123456789")
    assert (entry.notes, entry.leave_label) == ("Left early for the dentist", "Hospital visit")
    assert block.text == "VAT return" and block.is_copied
    assert user.salaries[0].amount == 54321.5 and isinstance(user.salaries[0].amount, float)
    assert user.pay_records[0].paid == 50123.25
    assert (user.pay_extras[0].bonus, user.pay_extras[0].food) == (61234.5, 71234.5)
    assert json.loads(user.week_templates[0].lines)[0]["text"] == "Payroll run"
    assert user.balance_adjustments[0].reason == "Time off in lieu"


# ------------------------------------------------------------ without a key

def test_without_a_key_everything_is_stored_as_typed(clock):
    application = create_app(type("PlainConfig", (TestConfig,), {"DATA_KEY": None}))
    with application.app_context():
        user_id = a_full_account()
        assert raw("SELECT text FROM work_block") == ["VAT return"]
        assert raw("SELECT email FROM user") == ["asha@example.com"]
        assert float(raw("SELECT amount FROM salary")[0]) == 54321.5
        assert raw("SELECT token FROM data_seal") == []
        check_reads_back(user_id)
        db.session.remove()
        db.drop_all()


# --------------------------------------------------------------- with a key

def test_with_a_key_nothing_readable_is_stored(sealed_app):
    with sealed_app.app_context():
        user_id = a_full_account()
        for sql, words in SEALED:
            (value,) = raw(sql)
            assert isinstance(value, str) and value.startswith(("enc:v1:", "eq:v1:")), sql
            assert words not in value, sql
        check_reads_back(user_id)


def test_the_same_words_never_look_the_same(sealed_app):
    with sealed_app.app_context():
        user_id = a_full_account()
        db.session.add(WorkBlock(user_id=user_id, date=THU, start_time=T(10, 0), end_time=T(11, 0), text="VAT return"))
        db.session.commit()
        first, second = raw("SELECT text FROM work_block ORDER BY start_time")
        assert first != second


def test_a_line_with_no_words_stays_empty(sealed_app):
    """A deleted line is kept with no words, and the pages ask the database
    for the lines that have some."""
    with sealed_app.app_context():
        user_id = a_full_account()
        db.session.add(WorkBlock(user_id=user_id, date=THU, start_time=T(10, 0), end_time=T(11, 0), text=""))
        db.session.commit()
        assert raw("SELECT text FROM work_block ORDER BY start_time")[1] == ""
        assert [b.text for b in WorkBlock.query.filter(WorkBlock.text != "")] == ["VAT return"]


def test_an_email_address_still_finds_its_account(sealed_app):
    with sealed_app.app_context():
        user_id = a_full_account()
        assert User.query.filter_by(email="asha@example.com").one().id == user_id
        assert User.query.filter(User.email == "asha@example.com", User.id != user_id).first() is None
        assert User.query.filter_by(email="nobody@example.com").first() is None
        assert User.query.filter_by(ics_token="calendar-secret-0123456789").one().id == user_id
        twin = User(username="twin", email="asha@example.com")
        twin.set_password("password1")
        db.session.add(twin)
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_the_leave_calendar_still_opens_with_its_secret(sealed_app):
    with sealed_app.app_context():
        a_full_account()
    visitor = sealed_app.test_client()
    assert visitor.get("/calendar/leave.ics?key=calendar-secret-0123456789").status_code == 200
    assert visitor.get("/calendar/leave.ics?key=calendar-secret-9999999999").status_code == 404


def test_search_and_suggestions_read_sealed_lines(sealed_app, sealed_client):
    with sealed_app.app_context():
        for n, text in enumerate(("VAT return for a client", "Payroll", "Break", "vat queries")):
            db.session.add(WorkBlock(user_id=sealed_client.user_id, date=THU - dt.timedelta(days=n),
                                     start_time=T(9, 0), end_time=T(9, 30), text=text))
        db.session.commit()
    found = sealed_client.get("/timesheet/all?q=VAT").get_data(as_text=True)
    assert "VAT return for a client" in found and "vat queries" in found and "Payroll" not in found
    sheet = sealed_client.get("/timesheet").get_data(as_text=True)
    listed = re.search(r'<datalist id="ts-recent">(.*?)</datalist>', sheet, re.S).group(1)
    assert re.findall(r'<option value="([^"]*)">', listed) == ["VAT return for a client", "Payroll", "vat queries"]


def test_the_latest_and_most_written_tasks_come_first(app, user_id):
    from app.main import recent_texts

    with app.app_context():
        for day, text in ((1, "Older"), (0, "Once today"), (0, "Twice today"), (2, "Twice today"), (70, "Too old")):
            db.session.add(WorkBlock(user_id=user_id, date=THU - dt.timedelta(days=day), start_time=T(9, day % 60),
                                     end_time=T(10, 0), text=text))
        db.session.commit()
        assert recent_texts(user_id, THU) == ["Twice today", "Once today", "Older"]
        assert recent_texts(user_id, THU, limit=2) == ["Twice today", "Once today"]


@pytest.mark.parametrize("page", ["/dashboard", "/timesheet", "/timesheet/week", "/timesheet/all", "/history",
                                  "/calendar", "/calendar/week", "/reports", "/pay", "/settings", "/team"])
def test_every_page_opens_on_a_sealed_database(sealed_app, sealed_client, page):
    with sealed_app.app_context():
        user = db.session.get(User, sealed_client.user_id)
        user.email, user.timer_text, user.timer_start = "me@example.com", "Bank rec", dt.datetime(2026, 11, 12, 13, 0)
        db.session.add(TimeEntry(user_id=user.id, date=THU, login_time=T(9, 0), notes="A note"))
        db.session.add(WorkBlock(user_id=user.id, date=THU, start_time=T(9, 0), end_time=T(10, 0), text="VAT return"))
        db.session.add(Salary(user_id=user.id, starts=dt.date(2026, 1, 1), amount=60000.0))
        db.session.add(PayRecord(user_id=user.id, month=dt.date(2026, 10, 1), paid=59000.0))
        db.session.commit()
    assert sealed_client.get(page, follow_redirects=True).status_code == 200


# ------------------------------------------- a database that was there first

def file_config(path, key=None):
    return type("FileConfig", (TestConfig,), {
        "SQLALCHEMY_DATABASE_URI": "sqlite:///" + str(path).replace("\\", "/"),
        "SQLALCHEMY_ENGINE_OPTIONS": {},
        "DATA_KEY": key,
    })


def started(path, key=None):
    return create_app(file_config(path, key))


def closed(application):
    with application.app_context():
        db.session.remove()
        db.engine.dispose()


@pytest.fixture
def plain_file(tmp_path, clock):
    """A database file filled in before there was a key."""
    path = tmp_path / "stm.db"
    application = started(path)
    with application.app_context():
        user_id = a_full_account()
    closed(application)
    return path, user_id


def test_the_first_start_with_a_key_seals_what_was_there(plain_file):
    path, user_id = plain_file
    assert b"VAT return" in path.read_bytes()
    application = started(path, KEY)
    with application.app_context():
        for sql, words in SEALED:
            (value,) = raw(sql)
            assert isinstance(value, str) and value.startswith(("enc:v1:", "eq:v1:")), sql
        check_reads_back(user_id)
        assert User.query.filter_by(email="asha@example.com").one().id == user_id
        assert len(raw("SELECT token FROM data_seal")) == 1
    closed(application)
    # Nothing of the old words is left in the file, in a freed page either.
    held = path.read_bytes()
    for words in (b"VAT return", b"dentist", b"asha@example.com", b"Payroll run", b"lieu", b"calendar-secret"):
        assert words not in held, words
    # Starting again changes nothing.
    application = started(path, KEY)
    with application.app_context():
        check_reads_back(user_id)
    closed(application)


def test_a_sealed_database_will_not_start_without_its_key(plain_file):
    path, _ = plain_file
    closed(started(path, KEY))
    with pytest.raises(sealed.DataKeyError, match="STM_DATA_KEY"):
        started(path)
    with pytest.raises(sealed.DataKeyError, match="isn't the key"):
        started(path, OTHER_KEY)
    # Neither try touched it.
    application = started(path, KEY)
    with application.app_context():
        assert WorkBlock.query.one().text == "VAT return"
    closed(application)


def test_a_short_key_is_refused(tmp_path, clock):
    with pytest.raises(sealed.DataKeyError, match="at least"):
        started(tmp_path / "stm.db", "too-short")


def test_what_is_sealed_is_counted(plain_file):
    path, _ = plain_file
    application = started(path)
    with application.app_context():
        before = sealed.status()
    closed(application)
    assert before["sealed"] == 0 and before["plain"] == len(SEALED) and before["marked"] is False
    application = started(path, KEY)
    with application.app_context():
        after = sealed.status()
    closed(application)
    assert after["sealed"] == len(SEALED) and after["plain"] == 0 and after["marked"] is True


def test_a_running_site_stops_once_the_database_is_opened_under_it(sealed_app, sealed_client):
    """Still holding the key, it would go on writing sealed words into a
    database that no longer is."""
    assert sealed_client.get("/dashboard").status_code == 200
    with sealed_app.app_context():
        sealed.open_all()
    assert sealed_client.get("/dashboard").status_code == 503
    assert sealed_client.post("/timer/start", data={"text": "Bank rec"}).status_code == 503
    with sealed_app.app_context():
        assert db.session.get(User, sealed_client.user_id).timer_text is None
        assert raw("SELECT count(*) FROM work_block") == [0]


def test_a_running_site_stops_once_the_database_is_sealed_under_it(plain_file):
    path, user_id = plain_file
    running = started(path)
    client = running.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True
    assert client.get("/dashboard").status_code == 200
    with running.app_context():
        db.session.remove()
    closed(started(path, KEY))
    assert client.get("/dashboard").status_code == 503
    closed(running)


def test_it_can_all_be_opened_again(plain_file):
    path, user_id = plain_file
    application = started(path, KEY)
    with application.app_context():
        assert sealed.open_all() == len(SEALED)
        assert raw("SELECT text FROM work_block") == ["VAT return"]
        assert raw("SELECT email FROM user WHERE username = 'asha'") == ["asha@example.com"]
        assert raw("SELECT token FROM data_seal") == []
    closed(application)
    # With the key taken away, it's the database it was.
    application = started(path)
    with application.app_context():
        check_reads_back(user_id)
    closed(application)
