"""Forgot password: from the sign-in page, a code to the account's email and
then a new password, no old one needed. "Send again" sends a fresh code to
the address already given, once a minute has passed."""

import datetime as dt
import html
import re

import pytest

import app.auth as auth
from app import db, mailer
from app.models import LoginCode, User

EMAIL = "tester@example.org"


@pytest.fixture
def sent(app, user_id, monkeypatch):
    """Email on, the user with an address, and every code sent kept here."""
    got = []
    monkeypatch.setattr(mailer, "is_configured", lambda app=None: True)
    monkeypatch.setattr(mailer, "send_reset_code", lambda to, code, minutes: got.append(("reset", to, code)) or True)
    monkeypatch.setattr(mailer, "send_login_code", lambda to, code, minutes: got.append(("code", to, code)) or True)
    auth._ip_requests.clear()
    with app.app_context():
        db.session.get(User, user_id).email = EMAIL
        db.session.commit()
    return got


def later(monkeypatch, app, seconds=61):
    """A minute on: for the browser's wait, and for the account's last code."""
    now = auth.time.time()
    monkeypatch.setattr(auth.time, "time", lambda: now + seconds)
    with app.app_context():
        for code in LoginCode.query.all():
            code.created_at -= dt.timedelta(seconds=seconds)
        db.session.commit()


def test_the_sign_in_page_offers_it(app, sent):
    page = app.test_client().get("/login").get_data(as_text=True)
    assert 'href="/login/forgot" class="link">Forgot password?</a>' in page


def test_a_new_password_without_the_old_one(app, user_id, sent):
    c = app.test_client()
    r = c.post("/login/forgot", data={"email": EMAIL.upper()})
    assert r.headers["Location"].endswith("/login/reset")
    assert [(kind, to) for kind, to, _ in sent] == [("reset", EMAIL)]
    page = c.get("/login/reset").get_data(as_text=True)
    assert 'data-code-auto="off"' in page and 'name="new_password"' in page and "Send again" in page

    code = sent[0][2]
    r = c.post("/login/reset", data={"code": code[:3] + " " + code[3:], "new_password": "fresh-pass",
                                     "confirm_password": "fresh-pass"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard")
    assert c.get("/dashboard").status_code == 200  # signed in
    with app.app_context():
        user = db.session.get(User, user_id)
        assert user.check_password("fresh-pass") and not user.check_password("password1")
        assert LoginCode.query.filter_by(user_id=user_id, used_at=None).count() == 0


def test_mistakes(app, user_id, sent):
    c = app.test_client()
    c.post("/login/forgot", data={"email": EMAIL})
    code = sent[0][2]
    def said(r):
        return html.unescape(r.get_data(as_text=True))

    r = c.post("/login/reset", data={"code": code, "new_password": "abc", "confirm_password": "abc"},
               follow_redirects=True)
    assert "at least 6 characters" in said(r)
    r = c.post("/login/reset", data={"code": code, "new_password": "fresh-pass", "confirm_password": "fresh-pas"},
               follow_redirects=True)
    assert "don't match" in said(r)
    with app.app_context():
        assert LoginCode.query.filter_by(user_id=user_id).one().attempts == 0  # typos cost no tries
    wrong = "000000" if code != "000000" else "111111"
    r = c.post("/login/reset", data={"code": wrong, "new_password": "fresh-pass", "confirm_password": "fresh-pass"},
               follow_redirects=True)
    assert "isn't right" in said(r)
    with app.app_context():
        assert db.session.get(User, user_id).check_password("password1")


def test_an_unknown_address_looks_the_same(app, sent):
    c = app.test_client()
    r = c.post("/login/forgot", data={"email": "nobody@example.org"})
    assert r.headers["Location"].endswith("/login/reset") and sent == []
    assert "nobody@example.org" in c.get("/login/reset").get_data(as_text=True)


def test_send_again_waits_a_minute_then_sends_a_fresh_code(app, user_id, sent, monkeypatch):
    c = app.test_client()
    c.post("/login/forgot", data={"email": EMAIL})
    page = c.get("/login/reset").get_data(as_text=True)
    wait = int(re.search(r'data-wait="(\d+)"', page).group(1))
    assert 55 <= wait <= 60 and 'name="flow" value="reset"' in page

    r = c.post("/login/resend", data={"flow": "reset"}, follow_redirects=True)
    assert "Wait a minute" in r.get_data(as_text=True) and len(sent) == 1

    later(monkeypatch, app)
    r = c.post("/login/resend", data={"flow": "reset"}, follow_redirects=True)
    assert "A new code is on its way." in r.get_data(as_text=True) and len(sent) == 2
    old, new = sent[0][2], sent[1][2]
    r = c.post("/login/reset", data={"code": new, "new_password": "fresh-pass", "confirm_password": "fresh-pass"})
    assert r.headers["Location"].endswith("/dashboard")
    if old != new:
        with app.app_context():
            assert db.session.get(User, user_id).check_password("fresh-pass")


def test_send_again_for_a_sign_in_code(app, sent, monkeypatch):
    c = app.test_client()
    c.post("/login/code", data={"email": EMAIL})
    page = c.get("/login/verify").get_data(as_text=True)
    assert 'name="flow" value="code"' in page and "Send again" in page
    later(monkeypatch, app)
    c.post("/login/resend", data={"flow": "code"})
    assert [kind for kind, _, _ in sent] == ["code", "code"]
    assert c.post("/login/resend", data={"flow": "nope"}).status_code == 400


def test_without_email_set_up_it_says_so(app, user_id):
    r = app.test_client().get("/login/forgot")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")
