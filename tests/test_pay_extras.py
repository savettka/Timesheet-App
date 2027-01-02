"""Extras on the Pay page: a month's bonus and food treats, each typed on its
own in one box, counted in the month's total -- and so in Difference, the
top line, all months together and Home's month end. Hours never change."""
import datetime as dt
import html
import pathlib
import re

import pytest

from app import db, logic
from app.models import PayExtra, PayRecord, Salary, TimeEntry

from conftest import a_user

T = dt.time
OCT, NOV = dt.date(2026, 10, 1), dt.date(2026, 11, 1)
STATIC = pathlib.Path(__file__).resolve().parents[1] / "app" / "static"


@pytest.fixture
def two_months(app, user_id):
    with app.app_context():
        db.session.add(Salary(user_id=user_id, starts=OCT, amount=23000.0))
        for day in (dt.date(2026, 10, 5), dt.date(2026, 11, 3)):
            db.session.add(TimeEntry(user_id=user_id, date=day, login_time=T(9, 0), logout_time=T(18, 0)))
        db.session.add(PayRecord(user_id=user_id, month=OCT, paid=25000.0))
        db.session.commit()


def save(client, **fields):
    return client.post("/pay", data={"autosave": "1", "page": "1", **fields}).get_json()


def pay_page(client):
    return client.get("/pay").get_data(as_text=True)


def row(page, key):
    return page.split(f'<tr data-month="{key}">', 1)[1].split("</tr>", 1)[0]


def words(markup):
    return " ".join(re.sub(r"<[^>]+>", " ", html.unescape(markup)).split())


def rupees(text):
    return int(re.search(r"₹([\d,]+)", text)[1].replace(",", ""))


def total(page, key):
    return rupees(row(page, key).split('class="c-end">', 1)[1])


def kept(app, user_id):
    with app.app_context():
        return {e.month: (e.bonus, e.food) for e in PayExtra.query.filter_by(user_id=user_id)}


def test_both_are_in_the_months_total():
    user = a_user()
    plain = logic.month_pay(user, 23000, 2026, 11, 2)
    pay = logic.month_pay(user, 23000, 2026, 11, 2, double_hours=1, bonus=1000, food=500)
    assert (plain["bonus"], plain["food"], plain["extras"]) == (0, 0, 0)
    assert pay["extras"] == 1500
    assert pay["total"] == pytest.approx(plain["total"] + 115 + 1500)
    assert pay["overtime_pay"] == plain["overtime_pay"] and pay["rate"] == plain["rate"]


def test_a_column_of_its_own_before_the_total(client, two_months):
    page = pay_page(client)
    assert re.findall(r'<th scope="col">([^<]+)</th>', page) == [
        "Month", "Overtime", "Extras", "Total", "Paid", "Difference"]
    assert page.count('class="extra-show" aria-haspopup="dialog"') == 2
    assert "Extras for November 2026: not added. Change" in page


def test_one_box_with_an_amount_for_each(client, two_months):
    page = pay_page(client)
    box = page.split('id="extra-pop"', 1)[1].split("</dialog>", 1)[0]
    assert re.findall(r'<span class="pay-pop-word">([^<]+)</span>', box) == ["Bonus", "Food treats"]
    assert 'id="extra-pop-bonus"' in box and 'id="extra-pop-food"' in box
    assert 'role="alert"' in box and "action=" not in box and 'name="' not in box


def test_saving_both_then_one_then_none(app, client, user_id, two_months):
    before = total(pay_page(client), "2026-11")
    answer = save(client, **{"bonus_2026-11": "1,000", "food_2026-11": "500.50"})
    assert answer["ok"] and answer["bad"] == []
    assert kept(app, user_id) == {NOV: (1000.0, 500.5)}
    page = pay_page(client)
    assert total(page, "2026-11") in (before + 1500, before + 1501)
    november = words(row(page, "2026-11"))
    assert "₹1,000 bonus" in november and "food treats" in november
    assert "not added" in row(page, "2026-10").split("c-extra", 1)[1].split("</td>", 1)[0]

    save(client, **{"bonus_2026-11": "", "food_2026-11": "500.50"})
    assert kept(app, user_id) == {NOV: (None, 500.5)}
    assert "bonus" not in words(row(pay_page(client), "2026-11").split("extra-edit", 1)[0])
    save(client, **{"bonus_2026-11": "0", "food_2026-11": ""})
    assert kept(app, user_id) == {}
    assert total(pay_page(client), "2026-11") == before


def test_the_answer_carries_the_page_worked_out_again(client, two_months):
    answer = save(client, **{"bonus_2026-11": "1000"})
    assert total(answer["page"], "2026-11") == total(pay_page(client), "2026-11")
    assert "page" not in client.post("/pay", data={"autosave": "1", "paid_2026-11": "24000"}).get_json()


def test_not_a_number_is_said_and_not_kept(app, client, user_id, two_months):
    for wrong in ("lots", "-5", "nan", "1e12"):
        answer = save(client, **{"bonus_2026-11": "1000", "food_2026-11": wrong})
        assert not answer["ok"] and answer["bad"] == ["food_2026-11"], wrong
        assert kept(app, user_id) == {}, wrong  # the bonus beside it waits for Save too


def test_the_difference_is_from_the_new_total(client, two_months):
    gap = 25000 - total(pay_page(client), "2026-10")
    answer = save(client, **{"bonus_2026-10": str(gap)})
    assert answer["rows"]["2026-10"]["tone"] == "is-even"


def test_a_paid_amount_saved_leaves_the_extras_alone(app, client, user_id, two_months):
    save(client, **{"bonus_2026-11": "1000", "food_2026-11": "500"})
    client.post("/pay", data={"autosave": "1", "paid_2026-11": "24500"})
    assert kept(app, user_id) == {NOV: (1000.0, 500.0)}


def test_the_top_line_all_months_and_home(client, two_months):
    save(client, **{"bonus_2026-11": "1000", "food_2026-11": "500", "bonus_2026-10": "250"})
    page = pay_page(client)
    top = words(page.split('class="pay-hero"', 1)[1].split("</section>", 1)[0])
    assert "+ ₹1,000 bonus" in top and "+ ₹500 food treats" in top
    foot = page.split("<tfoot>", 1)[1]
    assert "₹1,750" in foot and "₹1,250 bonus" in words(foot) and "₹500 food treats" in words(foot)
    assert rupees(foot.split('class="c-end">', 1)[1]) in range(
        total(page, "2026-10") + total(page, "2026-11") - 1, total(page, "2026-10") + total(page, "2026-11") + 2)
    month = client.get("/api/status").get_json()["month"]
    assert month["end_note"] == "₹23,000 + overtime + ₹1,500 extras"
    assert rupees(month["total"]) == total(page, "2026-11")
    assert month["end_note"] in words(client.get("/dashboard").get_data(as_text=True))


def test_hours_do_not_change(client, two_months):
    before = words(client.get("/history/2026/11").get_data(as_text=True).split("<main", 1)[1])
    save(client, **{"bonus_2026-11": "1000", "food_2026-11": "500"})
    assert words(client.get("/history/2026/11").get_data(as_text=True).split("<main", 1)[1]) == before


def test_without_script_each_row_has_its_two_boxes(app, client, user_id, two_months):
    save(client, **{"bonus_2026-11": "1234567.5"})
    page = pay_page(client)
    assert re.search(r'name="bonus_2026-11"[^>]*value="1234567.5"', page)
    assert re.search(r'name="food_2026-11"[^>]*value=""', page)
    answer = client.post("/pay", data={"paid_2026-11": "", "bonus_2026-11": "1000", "food_2026-11": "20"})
    assert answer.status_code == 302 and kept(app, user_id) == {NOV: (1000.0, 20.0)}


def test_the_script_sends_only_the_month_it_changed():
    js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    body = js.split("function initExtras()", 1)[1].split("\n  }\n", 1)[0]
    assert "new FormData()" in body and "new FormData(form)" not in body
    assert "input.disabled = true" in body  # so saving a Paid amount doesn't send them
