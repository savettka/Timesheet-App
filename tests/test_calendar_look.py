"""The Calendar's week reads like a hand-kept diary: each line's time in bold
first, then its words in full (whole lines, never cut with "..."), an hour
tall enough to hold them, drag bars only on hover, and the week's total in
the corner."""
import datetime as dt
import re
from pathlib import Path

import pytest

from app import db
from app.models import TimeEntry, WorkBlock

T = dt.time
WED = dt.date(2026, 11, 11)
CSS = (Path(__file__).resolve().parents[1] / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
LONG = "Video on self assessment tax refund example for a client with two jobs"


@pytest.fixture
def day(app, user_id):
    with app.app_context():
        db.session.add(TimeEntry(user_id=user_id, date=WED, login_time=T(9, 0), logout_time=T(11, 0)))
        db.session.add(WorkBlock(user_id=user_id, date=WED, start_time=T(9, 30), end_time=T(10, 30), text=LONG))
        db.session.commit()


def rule(selector):
    return re.search(re.escape(selector) + r"\s*\{([^}]*)\}", CSS).group(1)


def test_the_time_comes_first_then_the_words(client, day):
    page = client.get("/calendar/week/2026-11-11").get_data(as_text=True)
    block = re.search(r'<a class="cg-block kind-saved.*?</a>', page, re.S).group(0)
    assert block.index('class="cg-time"') < block.index('class="cg-text"')
    assert "9:30–10:30 AM" in block and LONG in block
    # A week shows the time only; the day view adds how long.
    assert '<span class="cg-len"> · 1h</span>' in block
    assert ".cg-view-week .cg-len { display: none; }" in CSS
    assert not re.search(r"^\.cg-view-week \.cg-time \{ display: none; \}", CSS, re.M)  # only on phones


def test_the_words_wrap_in_full(client):
    text = rule(".cg-text")
    assert "nowrap" not in text and "ellipsis" not in text and "overflow-wrap: anywhere" in text
    assert "round(down," in CSS  # whole lines only
    assert "font-weight: 700" in rule(".cg-time")


def test_an_hour_is_tall_enough_for_a_line(client):
    ppm = float(re.search(r"\.cg \{ --ppm: ([\d.]+)px", CSS).group(1))
    assert ppm * 60 >= 150


def test_drag_bars_show_only_on_hover(client):
    assert "opacity: 0" in rule(".cg-grip::after")
    assert ".cg-block:hover .cg-grip::after" in CSS


def test_the_week_total_sits_in_the_corner(client, day):
    week = client.get("/calendar/week/2026-11-11").get_data(as_text=True)
    total = re.search(r'<span class="cg-gutter cg-week-total">(.*?)</span></span>', week, re.S).group(1)
    assert "Week" in total and "2h00" in total
    assert "cg-week-total" not in client.get("/calendar/day/2026-11-11").get_data(as_text=True)


def test_each_days_hours_sit_under_the_grid(client, day):
    week = client.get("/calendar/week/2026-11-11").get_data(as_text=True)
    foot = re.search(r'<div class="cg-foot">(.*?)</div>', week, re.S).group(1)
    assert "Hours" in foot
    days = re.findall(r'<span class="cg-foot-day[^"]*">([^<]*)</span>', foot)
    assert days == ["–", "–", "2h", "–", "–", "–", "–"]
    assert week.index('class="cg-body"') < week.index('class="cg-foot"')
    assert "position: sticky; bottom: 0" in CSS and "@media (max-width: 899px) { .cg-foot { position: static; } }" in CSS
    one = client.get("/calendar/day/2026-11-11").get_data(as_text=True)
    assert re.findall(r'<span class="cg-foot-day[^"]*">([^<]*)</span>', one) == ["2h"]
