"""/api/punch/teams: a chat message from a flow watching a login/logout
chat punches its sender in, onto a break, back or out at the message's own
time. There only with a token set, to whoever sends it; each message counts
once."""

import datetime as dt

import pytest

import app.main as main
from app import db
from app.models import ChatPunch, TimeEntry, User, WorkBlock

URL = "/api/punch/teams"
KEY = {"Authorization": "Bearer punch-me"}
THU = dt.date(2026, 11, 12)


@pytest.fixture
def anon(app, user_id):
    """Nobody signed in: the token is all that counts."""
    app.config["TEAMS_TOKEN"] = "punch-me"
    return app.test_client()


def utc(*parts):
    """A local time as Teams sends it: UTC, ISO 8601, ending in Z."""
    local = dt.datetime(*parts).astimezone(dt.timezone.utc)
    return local.strftime("%Y-%m-%dT%H:%M:%S.") + "123Z"


sent = iter(range(1000, 10**6))


def say(anon, text, *at, name="Test User", message_id=None):
    body = {"id": message_id or str(next(sent)), "name": name, "text": text, "at": utc(*at)}
    return anon.post(URL, json=body, headers=KEY)


def day(app, user_id, date=THU):
    with app.app_context():
        entry = TimeEntry.query.filter_by(user_id=user_id, date=date).first()
        if entry is None:
            return None
        return (entry.login_time, entry.logout_time,
                [(b.break_start, b.break_end) for b in entry.breaks])


def test_not_there_without_a_token(app, client, anon):
    app.config["TEAMS_TOKEN"] = None
    assert anon.post(URL, json={}, headers=KEY).status_code == 404


def test_only_with_the_token(anon):
    body = {"id": "1", "name": "Test User", "text": "login", "at": utc(2026, 11, 12, 13, 0)}
    assert anon.post(URL, json=body).status_code == 404
    assert anon.post(URL, json=body, headers={"Authorization": "Bearer wrong"}).status_code == 404
    assert anon.post(URL, json=body, headers={"Authorization": "punch-me"}).status_code == 404


def test_a_whole_day_from_the_chat(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 1)
    answer = say(anon, "login", 2026, 11, 12, 13, 1)
    assert answer.get_json() == {"done": True, "said": "Logged in at 1:01 PM."}
    clock.set(2026, 11, 12, 15, 0)
    assert say(anon, "Break", 2026, 11, 12, 15, 0).get_json()["done"]
    clock.set(2026, 11, 12, 15, 20)
    assert say(anon, "back", 2026, 11, 12, 15, 20).get_json()["done"]
    clock.set(2026, 11, 12, 22, 30)
    assert say(anon, "Logged out.", 2026, 11, 12, 22, 30).get_json() == {"done": True, "said": "Logged out at 10:30 PM."}
    assert day(app, user_id) == (dt.time(13, 1), dt.time(22, 30), [(dt.time(15, 0), dt.time(15, 20))])


def test_the_message_time_counts_not_when_it_arrives(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 3)  # the flow ran two minutes late
    say(anon, "logged in", 2026, 11, 12, 13, 1)
    assert day(app, user_id)[0] == dt.time(13, 1)


@pytest.mark.parametrize("text, word", [
    ("login", "in"), ("Log in", "in"), ("LOGGED IN!", "in"), ("logging in", "in"),
    ("logi", "in"), ("Logi", "in"),
    ("break", "break"), ("on break", "break"),
    ("back", "back"), ("I'm back", "back"), ("I’m back", "back"),
    ("logout", "out"), ("log out", "out"), ("logged out", "out"),
    ("test", None), ("logged in late today", None), ("", None), ("back in 5", None),
])
def test_the_words_that_count(text, word):
    assert main.chat_word(text) == word


def test_other_messages_change_nothing(app, user_id, anon):
    assert say(anon, "good morning all", 2026, 11, 12, 13, 0).get_json() == {"done": False, "said": "Not a punch."}
    assert day(app, user_id) is None


def test_the_same_message_twice_counts_once(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0)
    clock.set(2026, 11, 12, 22, 0)
    say(anon, "logout", 2026, 11, 12, 22, 0, message_id="out-1")
    again = say(anon, "logout", 2026, 11, 12, 22, 0, message_id="out-1")
    assert again.get_json() == {"done": False, "said": "Already done."}
    with app.app_context():
        assert ChatPunch.query.filter_by(message_id="out-1").count() == 1


def test_a_retried_login_after_logout_doesnt_log_in_again(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0, message_id="in-1")
    clock.set(2026, 11, 12, 18, 0)
    say(anon, "logout", 2026, 11, 12, 18, 0)
    clock.set(2026, 11, 12, 18, 5)
    say(anon, "login", 2026, 11, 12, 13, 0, message_id="in-1")
    assert day(app, user_id)[1] == dt.time(18, 0)


def test_matched_by_display_name_whatever_the_case(app, user_id, anon, clock):
    assert say(anon, "login", 2026, 11, 12, 14, 0, name="  test   USER ").get_json()["done"]


def test_someone_unknown_is_refused(app, user_id, anon):
    answer = say(anon, "login", 2026, 11, 12, 14, 0, name="Divya Shree")
    assert answer.status_code == 422
    with app.app_context():
        assert TimeEntry.query.count() == 0


def test_each_sender_gets_their_own_day(app, user_id, anon, clock):
    with app.app_context():
        other = User(username="ansh", display_name="Ansh Bahuguna")
        other.set_password("password1")
        db.session.add(other)
        db.session.commit()
        other_id = other.id
    clock.set(2026, 11, 12, 13, 10)
    say(anon, "login", 2026, 11, 12, 13, 10, name="Ansh Bahuguna")
    assert day(app, other_id)[0] == dt.time(13, 10)
    assert day(app, user_id) is None


def test_punches_in_the_wrong_order_are_left(app, user_id, anon, clock):
    assert say(anon, "break", 2026, 11, 12, 14, 0).get_json() == {"done": False, "said": "Not logged in."}
    say(anon, "login", 2026, 11, 12, 13, 0)
    assert say(anon, "back", 2026, 11, 12, 14, 0).get_json() == {"done": False, "said": "Not on a break."}
    assert say(anon, "login", 2026, 11, 12, 14, 0).get_json() == {"done": False, "said": "Already logged in."}


def test_logout_during_a_break_ends_the_break(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0)
    clock.set(2026, 11, 12, 17, 0)
    say(anon, "break", 2026, 11, 12, 17, 0)
    clock.set(2026, 11, 12, 18, 0)
    assert say(anon, "logout", 2026, 11, 12, 18, 0).get_json()["done"]
    assert day(app, user_id) == (dt.time(13, 0), dt.time(18, 0), [(dt.time(17, 0), dt.time(18, 0))])


def test_logging_in_again_after_logout_counts_the_gap_as_a_break(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0)
    clock.set(2026, 11, 12, 15, 0)
    say(anon, "logout", 2026, 11, 12, 15, 0)
    clock.set(2026, 11, 12, 16, 0)
    assert say(anon, "login", 2026, 11, 12, 16, 0).get_json() == {"done": True, "said": "Logged in again at 4:00 PM."}
    assert day(app, user_id) == (dt.time(13, 0), None, [(dt.time(15, 0), dt.time(16, 0))])


def test_an_overnight_logout(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 19, 0)
    say(anon, "login", 2026, 11, 12, 19, 0)
    clock.set(2026, 11, 13, 1, 30)
    assert say(anon, "logout", 2026, 11, 13, 1, 30).get_json()["done"]
    assert day(app, user_id)[:2] == (dt.time(19, 0), dt.time(1, 30))


def test_old_and_future_messages_are_not_punched(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 22, 0)
    assert say(anon, "login", 2026, 11, 12, 13, 0).get_json() == {"done": False, "said": "Too old to punch."}
    assert say(anon, "login", 2026, 11, 12, 23, 0).get_json()["said"] == "That message is from the future."
    assert day(app, user_id) is None


def test_a_running_timer_becomes_a_line_at_the_break(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0)
    with app.app_context():
        user = db.session.get(User, user_id)
        user.timer_start = dt.datetime(2026, 11, 12, 13, 5)
        user.timer_text = "VAT return"
        db.session.commit()
    clock.set(2026, 11, 12, 14, 0)
    say(anon, "break", 2026, 11, 12, 14, 0)
    with app.app_context():
        assert db.session.get(User, user_id).timer_start is None
        lines = [(b.start_time, b.end_time) for b in WorkBlock.query.filter_by(user_id=user_id)
                 if b.text == "VAT return"]
        assert lines == [(dt.time(13, 5), dt.time(14, 0))]


def test_bad_bodies(anon):
    assert anon.post(URL, data="login", headers=KEY).status_code == 400
    assert anon.post(URL, json={"id": "1", "name": "Test User", "text": "login"}, headers=KEY).status_code == 400
    no_zone = {"id": "1", "name": "Test User", "text": "login", "at": "2026-11-12T13:00:00"}
    assert anon.post(URL, json=no_zone, headers=KEY).status_code == 400


# The live server runs Python 3.10, whose fromisoformat takes only "Z"-less
# times with 3 or 6 digits of fraction. Teams drops trailing zeros, so a
# logout at 17:36:15.490 came as "17:36:15.49Z" and was refused (400).
# chat_stamp must hand fromisoformat only that one strict shape.
STRICT = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}[+-]\d{2}:\d{2}"


@pytest.mark.parametrize("at, stamp", [
    ("2026-12-16T17:36:15.49Z", "2026-12-16T17:36:15.490000+00:00"),
    ("2026-12-16T17:36:15.4Z", "2026-12-16T17:36:15.400000+00:00"),
    ("2026-12-16T17:36:15.123Z", "2026-12-16T17:36:15.123000+00:00"),
    ("2026-12-16T17:36:15.1234567Z", "2026-12-16T17:36:15.123456+00:00"),
    ("2026-12-16T17:36:15Z", "2026-12-16T17:36:15.000000+00:00"),
    ("2026-12-16T17:36Z", "2026-12-16T17:36:00.000000+00:00"),
    ("2026-12-16t17:36:15.49z", "2026-12-16T17:36:15.490000+00:00"),
    ("2026-12-16 23:06:15.49+05:30", "2026-12-16T23:06:15.490000+05:30"),
    ("2026-12-16T23:06:15+0530", "2026-12-16T23:06:15.000000+05:30"),
])
def test_teams_times_are_written_the_way_python_3_10_reads(at, stamp):
    import re
    assert main.chat_stamp(at) == stamp
    assert re.fullmatch(STRICT, stamp)


@pytest.mark.parametrize("at", [None, "", "yesterday", "2026-12-16T17:36:15", "2026-12-16", "17:36:15Z"])
def test_not_a_time_with_its_zone(at):
    assert main.chat_stamp(at) is None
    assert main.chat_time(at) is None


def test_a_logout_whose_fraction_lost_its_zero_is_punched(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0)
    clock.set(2026, 11, 12, 22, 31)
    local = dt.datetime(2026, 11, 12, 22, 30).astimezone(dt.timezone.utc)
    body = {"id": "teams-49", "name": "Test User", "text": "logged out",
            "at": local.strftime("%Y-%m-%dT%H:%M:%S") + ".49Z"}
    answer = anon.post(URL, json=body, headers=KEY)
    assert answer.status_code == 200
    assert answer.get_json() == {"done": True, "said": "Logged out at 10:30 PM."}
    assert day(app, user_id)[1] == dt.time(22, 30)
