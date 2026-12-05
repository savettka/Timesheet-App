"""The Pay page's Paid amounts are typed in a box of their own, in the middle
of the page with the rest greyed behind it (a sheet from the bottom on a
phone): one <dialog> the script fills in for the month pressed. It saves
through the page's form, as typing in the row used to."""
import datetime as dt
import os
import re

import pytest

from app import db
from app.models import PayRecord, Salary, TimeEntry

T = dt.time
OCT, NOV = dt.date(2026, 10, 1), dt.date(2026, 11, 1)


@pytest.fixture
def two_months(app, user_id):
    """October with its payslip typed in, November without."""
    with app.app_context():
        db.session.add(Salary(user_id=user_id, starts=OCT, amount=23000.0))
        for day in (dt.date(2026, 10, 5), dt.date(2026, 11, 3)):
            db.session.add(TimeEntry(user_id=user_id, date=day, login_time=T(9, 0), logout_time=T(18, 0)))
        db.session.add(PayRecord(user_id=user_id, month=OCT, paid=25156.0))
        db.session.commit()


def pay_page(client):
    return client.get("/pay").get_data(as_text=True)


def test_one_box_for_typing_an_amount(client, two_months):
    page = pay_page(client)
    assert page.count('<dialog class="cg-dialog pay-pop" id="pay-pop"') == 1
    box = page.split('id="pay-pop"', 1)[1].split("</dialog>", 1)[0]
    assert 'id="pay-pop-amount" inputmode="decimal"' in box
    # "Paid" and the currency sit inside the box with the figure.
    assert '<span class="pay-pop-word">Paid</span>' in box
    assert '<span class="pay-pop-sym" aria-hidden="true">₹</span>' in box
    assert re.search(r'<button type="submit"[^>]*id="pay-pop-save">', box)
    assert 'id="pay-pop-cancel"' in box
    # Remove is for an amount already saved: the script shows it then.
    assert re.search(r'<button type="button"[^>]*id="pay-pop-remove" hidden>', box)
    # Something wrong is said in the box, and read out.
    assert 'id="pay-pop-error" role="alert"' in box
    # Nothing in it goes anywhere by itself.
    assert "action=" not in box and 'name="' not in box


def test_every_amount_opens_it(client, two_months):
    page = pay_page(client)
    assert page.count('class="paid-show" aria-haspopup="dialog"') == 2
    assert "Paid for October 2026: ₹25,156. Change" in page
    assert "Paid for November 2026: not added. Change" in page
    assert page.count('<div class="paid is-empty">') == 1  # November: "+ Add"
    assert "Add</span>" in page and "Add amount" not in page


def test_a_month_with_no_amount_says_add_plainly(app):
    """Grey words with a plus, no filled pill; and the amount isn't left
    with a ring round it once the box closes after a press of the mouse."""
    with open(os.path.join(app.static_folder, "css", "style.css"), encoding="utf-8") as f:
        styles = f.read()
    with open(os.path.join(app.static_folder, "js", "app.js"), encoding="utf-8") as f:
        script = f.read()
    rule = re.search(r"\.paid-add \{([^}]*)\}", styles).group(1)
    assert "background" not in rule and "border" not in rule and "color: var(--text-2)" in rule
    assert ".paid.is-empty .paid-show" not in styles  # the same shape and hover as a month with an amount
    assert "byKeys = e.detail === 0" in script
    assert re.search(r"if \(byKeys\) button\.focus\(\);\s*else button\.blur\(\);", script)


def test_no_box_without_a_month_to_fill_in(client):
    assert 'id="pay-pop"' not in pay_page(client)


def test_without_script_each_row_keeps_a_box_and_the_page_a_save_button(client, two_months):
    page = pay_page(client)
    assert re.search(r'name="paid_2026-10"[^>]*value="25156"', page)
    assert re.search(r'name="paid_2026-11"[^>]*value=""', page)
    assert re.search(r'<noscript>\s*<div class="pay-save"><button type="submit"', page)


def test_an_amount_keeps_every_digit_on_its_way_back(app, client, user_id, two_months):
    """The row's box is sent back with every save, so what it holds must be
    the amount exactly: 1234567.5, not 1.23457e+06."""
    with app.app_context():
        PayRecord.query.filter_by(user_id=user_id).one().paid = 1234567.5
        db.session.add(PayRecord(user_id=user_id, month=NOV, paid=23000.4))
        db.session.commit()
    page = pay_page(client)
    assert re.search(r'name="paid_2026-10"[^>]*value="1234567.5"', page)
    assert re.search(r'name="paid_2026-11"[^>]*value="23000.4"', page)
    saved = client.post("/pay", data={"autosave": "1", "paid_2026-10": "1234567.5", "paid_2026-11": "23000.4"})
    assert saved.get_json()["ok"]
    with app.app_context():
        assert {r.month: r.paid for r in PayRecord.query.filter_by(user_id=user_id)} == {OCT: 1234567.5, NOV: 23000.4}


def test_what_the_box_sends_and_gets_back(app, client, user_id, two_months):
    saved = client.post("/pay", data={"autosave": "1", "paid_2026-10": "25156", "paid_2026-11": "24,000"}).get_json()
    assert saved["ok"] and saved["rows"]["2026-11"]["paid"] == "₹24,000" and not saved["rows"]["2026-11"]["bad"]
    # Not a number: said so for that month, and nothing of it kept.
    wrong = client.post("/pay", data={"autosave": "1", "paid_2026-10": "25156", "paid_2026-11": "lots"}).get_json()
    assert not wrong["ok"] and wrong["rows"]["2026-11"]["bad"] and wrong["rows"]["2026-11"]["paid"] == "₹24,000"
    # Remove: sent empty.
    gone = client.post("/pay", data={"autosave": "1", "paid_2026-10": "25156", "paid_2026-11": ""}).get_json()
    assert gone["ok"] and gone["rows"]["2026-11"]["paid"] == ""
    with app.app_context():
        assert [r.month for r in PayRecord.query.filter_by(user_id=user_id)] == [OCT]


def test_saved_is_said_in_words_with_no_dot(app, client, two_months):
    with open(os.path.join(app.static_folder, "css", "style.css"), encoding="utf-8") as f:
        styles = f.read()
    assert not re.search(r"\.pay-status[^{]*::(before|after)", styles)
    assert '<span class="pay-status" id="pay-status" role="status" aria-live="polite"></span>' in pay_page(client)


def test_the_script_and_styles_are_the_box_not_the_row(app):
    with open(os.path.join(app.static_folder, "js", "app.js"), encoding="utf-8") as f:
        script = f.read()
    with open(os.path.join(app.static_folder, "css", "style.css"), encoding="utf-8") as f:
        styles = f.read()
    assert 'getElementById("pay-pop")' in script and "initPay();" in script
    assert "pop.showModal()" in script
    # Typing in the row is gone.
    assert "is-editing" not in script and "is-editing" not in styles
    # In the middle on a computer; a sheet from the bottom on a phone, sliding in.
    assert ".pay-pop {" in styles and ".pay-pop[open] { animation: stm-sheet-in" in styles
    assert re.search(r"@media \(max-width: 899px\) \{[^@]*\.pay-pop \{\s*inset: auto 0 0 0;", styles)
