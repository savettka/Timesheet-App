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
    assert answer.get_json() == {"done": True, "said": "Logged in at 1:01 PM.", "tell": False}
    clock.set(2026, 11, 12, 15, 0)
    assert say(anon, "Break", 2026, 11, 12, 15, 0).get_json()["done"]
    clock.set(2026, 11, 12, 15, 20)
    assert say(anon, "back", 2026, 11, 12, 15, 20).get_json()["done"]
    clock.set(2026, 11, 12, 22, 30)
    assert say(anon, "Logged out.", 2026, 11, 12, 22, 30).get_json() == {
        "done": True, "said": "Logged out at 10:30 PM.", "tell": False}
    assert day(app, user_id) == (dt.time(13, 1), dt.time(22, 30), [(dt.time(15, 0), dt.time(15, 20))])


def test_the_message_time_counts_not_when_it_arrives(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 3)  # the flow ran two minutes late
    say(anon, "logged in", 2026, 11, 12, 13, 1)
    assert day(app, user_id)[0] == dt.time(13, 1)


@pytest.mark.parametrize("text, word", [
    ("login", "in"), ("Log in", "in"), ("LOGGED IN!", "in"), ("logging in", "in"),
    ("logi", "in"), ("Logi", "in"),
    ("break", "break"), ("on break", "break"), ("on a break", "break"), ("Lunch", "break"), ("brb", "break"),
    ("back", "back"), ("I'm back", "back"), ("I’m back", "back"), ("I am back", "back"), ("back now", "back"),
    ("bck", "back"),
    ("logout", "out"), ("log out", "out"), ("logged out", "out"),
    ("log off", "out"), ("logged off", "out"), ("logoff", "out"), ("signing off", "out"),
    ("test", None), ("logged in late today", None), ("", None), ("back in 5", None),
])
def test_the_words_that_count(text, word):
    assert main.chat_word(text) == word


def test_other_messages_change_nothing(app, user_id, anon):
    assert say(anon, "good morning all", 2026, 11, 12, 13, 0).get_json() == {
        "done": False, "said": "Not a punch.", "tell": False}
    assert day(app, user_id) is None


def test_the_same_message_twice_counts_once(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0)
    clock.set(2026, 11, 12, 22, 0)
    say(anon, "logout", 2026, 11, 12, 22, 0, message_id="out-1")
    again = say(anon, "logout", 2026, 11, 12, 22, 0, message_id="out-1")
    assert again.get_json() == {"done": False, "said": "Already done.", "tell": False}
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
    def refused(said):
        return {"done": False, "said": said, "tell": True}

    assert say(anon, "break", 2026, 11, 12, 14, 0).get_json() == refused("Not logged in.")
    say(anon, "login", 2026, 11, 12, 13, 0)
    assert say(anon, "back", 2026, 11, 12, 14, 0).get_json() == refused("Not on a break.")
    assert say(anon, "login", 2026, 11, 12, 14, 0).get_json() == refused("Already logged in.")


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
    assert say(anon, "login", 2026, 11, 12, 16, 0).get_json() == {
        "done": True, "said": "Logged in again at 4:00 PM.", "tell": False}
    assert day(app, user_id) == (dt.time(13, 0), None, [(dt.time(15, 0), dt.time(16, 0))])


def test_an_overnight_logout(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 19, 0)
    say(anon, "login", 2026, 11, 12, 19, 0)
    clock.set(2026, 11, 13, 1, 30)
    assert say(anon, "logout", 2026, 11, 13, 1, 30).get_json()["done"]
    assert day(app, user_id)[:2] == (dt.time(19, 0), dt.time(1, 30))


def test_old_and_future_messages_are_not_punched(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 22, 0)
    assert say(anon, "login", 2026, 11, 12, 13, 0).get_json() == {
        "done": False, "said": "Too old to punch.", "tell": True}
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
    assert answer.get_json() == {"done": True, "said": "Logged out at 10:30 PM.", "tell": False}
    assert day(app, user_id)[1] == dt.time(22, 30)


# A day whose logout never came (a typo, an edited message) is still open
# the next day. That day's messages belong to their own date: put on the
# open shift by their time of day alone, a 10 PM logout became the day
# before's logout, and the day it was sent had nothing.
FRI = dt.date(2026, 11, 13)
NO_LOGOUT = {"done": False, "said": "No logout on Thu 12 Nov.", "tell": True}


def test_the_day_after_a_missed_logout_nothing_lands_on_the_old_day(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 12, 0)
    say(anon, "login", 2026, 11, 12, 12, 0)
    clock.set(2026, 11, 13, 12, 5)
    assert say(anon, "login", 2026, 11, 13, 12, 5).get_json() == NO_LOGOUT
    clock.set(2026, 11, 13, 22, 0)
    assert say(anon, "logout", 2026, 11, 13, 22, 0).get_json() == NO_LOGOUT
    assert day(app, user_id) == (dt.time(12, 0), None, [])
    assert day(app, user_id, FRI) is None


def test_back_the_day_after_doesnt_end_the_old_days_break(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 12, 0)
    say(anon, "login", 2026, 11, 12, 12, 0)
    clock.set(2026, 11, 12, 20, 0)
    say(anon, "break", 2026, 11, 12, 20, 0)
    clock.set(2026, 11, 13, 21, 0)
    assert say(anon, "back", 2026, 11, 13, 21, 0).get_json() == NO_LOGOUT
    clock.set(2026, 11, 13, 22, 0)
    assert say(anon, "logout", 2026, 11, 13, 22, 0).get_json() == NO_LOGOUT
    assert day(app, user_id) == (dt.time(12, 0), None, [(dt.time(20, 0), None)])


def test_a_message_from_before_the_login_is_left(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0)
    assert say(anon, "logout", 2026, 11, 12, 12, 0).get_json() == {
        "done": False, "said": "Earlier than the last punch.", "tell": True}
    assert day(app, user_id) == (dt.time(13, 0), None, [])


def test_a_refused_message_can_be_sent_again(app, user_id, anon, clock):
    """Only a message that punched is kept: one refused (no login yet) and
    sent again once the day is put right punches then."""
    clock.set(2026, 11, 12, 15, 0)
    assert not say(anon, "break", 2026, 11, 12, 15, 0, message_id="b-1").get_json()["done"]
    say(anon, "login", 2026, 11, 12, 13, 0)
    again = say(anon, "break", 2026, 11, 12, 15, 0, message_id="b-1")
    assert again.get_json() == {"done": True, "said": "Break at 3:00 PM.", "tell": False}
    assert say(anon, "break", 2026, 11, 12, 15, 0, message_id="b-1").get_json()["said"] == "Already done."
    with app.app_context():
        assert ChatPunch.query.filter_by(message_id="b-1").count() == 1


def test_a_logout_that_ends_a_break_says_so(app, user_id, anon, clock):
    """A "back" that never came leaves the break running to the logout:
    the sender is told, since the day's hours are short by it."""
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0)
    clock.set(2026, 11, 12, 17, 0)
    say(anon, "break", 2026, 11, 12, 17, 0)
    clock.set(2026, 11, 12, 18, 0)
    assert say(anon, "logout", 2026, 11, 12, 18, 0).get_json() == {
        "done": True, "said": "Logged out at 6:00 PM. The break from 5:00 PM ended there.", "tell": True}


@pytest.mark.parametrize("text, word", [
    ("logn", "in"), ("loign", "in"), ("lgoin", "in"), ("loggin", "in"), ("loggedin", "in"), ("log on", "in"),
    ("brek", "break"), ("braek", "break"), ("breakk", "break"),
    ("logot", "out"), ("logut", "out"), ("loged out", "out"), ("logoutt", "out"),
])
def test_a_slip_of_one_letter_still_counts(text, word):
    assert main.chat_word(text) == word


@pytest.mark.parametrize("text", [
    "ogin", "log", "lgn", "bank", "pack", "bak", "no break", "onbreak", "lunchh", "log of", "ib back",
])
def test_not_a_slip(text):
    """The first letter must be right, one slip is the most, and only the
    login, logout and break words forgive one: "back" is a letter from
    "bank" and "pack"."""
    assert main.chat_word(text) is None


def test_a_slip_is_punched_and_the_sender_told_how_it_was_read(app, user_id, anon, clock):
    clock.set(2026, 11, 12, 13, 0)
    assert say(anon, "Logn", 2026, 11, 12, 13, 0).get_json() == {
        "done": True, "said": 'Logged in at 1:00 PM. "logn" was read as login.', "tell": True}
    assert day(app, user_id)[0] == dt.time(13, 0)


def test_text_that_isnt_words_is_not_a_punch(app, user_id, anon, clock):
    for text in (["login"], 5, {"text": "login"}, None):
        body = {"id": str(next(sent)), "name": "Test User", "text": text, "at": utc(2026, 11, 12, 13, 0)}
        answer = anon.post(URL, json=body, headers=KEY)
        assert (answer.status_code, answer.get_json()["said"]) == (200, "Not a punch.")
    assert day(app, user_id) is None


def test_chat_punches_are_in_the_days_change_history(app, user_id, anon, clock):
    from app.models import EntryChange
    clock.set(2026, 11, 12, 13, 0)
    say(anon, "login", 2026, 11, 12, 13, 0)
    clock.set(2026, 11, 12, 15, 0)
    say(anon, "break", 2026, 11, 12, 15, 0)
    clock.set(2026, 11, 12, 15, 20)
    say(anon, "back", 2026, 11, 12, 15, 20)
    clock.set(2026, 11, 12, 22, 0)
    say(anon, "logout", 2026, 11, 12, 22, 0)
    with app.app_context():
        rows = [(c.user_id, c.field, c.new_value, c.source) for c in EntryChange.query.order_by(EntryChange.id)]
    assert rows == [(user_id, "Login", "13:00", "chat"), (user_id, "Break start", "15:00", "chat"),
                    (user_id, "Break end", "15:20", "chat"), (user_id, "Logout", "22:00", "chat")]


def test_two_accounts_cant_go_by_the_same_name(app, client, user_id):
    """A chat punch finds its sender by display name: two the same would
    stop both, so Settings refuses the second."""
    with app.app_context():
        other = User(username="ansh", display_name="Ansh Bahuguna")
        other.set_password("password1")
        db.session.add(other)
        db.session.commit()
    page = client.post("/settings", data={"form_type": "profile", "display_name": " ansh  BAHUGUNA "},
                       follow_redirects=True)
    assert "Another account already goes by that name." in page.get_data(as_text=True)
    added = {"form_type": "add_user", "new_username": "third", "new_display_name": "test user",
             "new_user_password": "password1", "new_user_confirm": "password1"}
    page = client.post("/settings", data=added, follow_redirects=True)
    assert "Another account already goes by that name." in page.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(User, user_id).display_name == "Test User"
        assert User.query.filter_by(username="third").first() is None
    # Their own name, saved again as it is, is no clash.
    page = client.post("/settings", data={"form_type": "profile", "display_name": "Test User"}, follow_redirects=True)
    assert "Profile updated." in page.get_data(as_text=True)
