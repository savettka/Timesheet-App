"""Spacing the audit of 2026-12-09 fixed, kept from slipping back: on a
phone the line under a switch or a month's arrows keeps 12px instead of
being pulled up to 4px, a wrapped tag keeps its room, touch-screen controls
are 44px, and the landing page's pictures say "In at" like the app."""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
CSS = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")


def phone_rules():
    return "".join(re.findall(r"@media \(max-width: 899px\) \{(.*?)\n\}", CSS, re.S))


def test_lines_under_switches_are_not_pulled_up_on_a_phone():
    phone = phone_rules()
    assert ".rp-period, .month-jump { margin-top: 0; }" in phone
    assert ".cal-summary .cal-pay { margin-top: 6px; }" in phone
    # History's phone rows (in their own narrower block).
    assert ".days th.c-day { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }" in CSS


def test_touch_screen_controls_are_44px():
    coarse = "".join(re.findall(r"@media \(pointer: coarse\) \{(.*?)\}\s*\}?", CSS, re.S))
    assert ".hm-month { min-height: 44px;" in coarse
    assert '.day-jump input[type="date"] { min-height: 44px;' in coarse
    assert "min-height: 44px; height: 44px; padding: 0 var(--s3);" in CSS  # a break's Remove on a phone


def test_no_tag_below_13px():
    assert re.search(r"\.week-tag \{[^}]*font-size: 13px", CSS)


def test_the_landing_pictures_say_in_at(app):
    page = app.test_client().get("/").get_data(as_text=True)
    assert "In at 9:02 AM" in page and "Logged in" not in page and "lp-dot" not in page
