"""Speed: one way to read JSON, pages fetched before the click, and STM's
own files kept on the device by a service worker."""
import json
import re
from pathlib import Path

from app.models import User  # noqa: F401  (the user fixture needs the tables)

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
SCRIPT = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
WORKER = (STATIC / "sw.js").read_text(encoding="utf-8")


def rules_of(html):
    found = re.search(r'<script type="speculationrules">(.*?)</script>', html, re.S)
    return json.loads(found.group(1)) if found else None


# ---------------------------------------------------------------- readJSON

def test_every_read_goes_through_read_json():
    """Every fetch is either readJSON's own or a save (POST)."""
    calls = [m.start() for m in re.finditer(r"\bfetch\(", SCRIPT)]
    helper = SCRIPT.index("function readJSON(")
    reads = [at for at in calls if 'method: "POST"' not in SCRIPT[at:at + 200]]
    assert reads and all(helper < at < helper + 2000 for at in reads)


def test_read_json_shares_a_request_and_tries_again():
    body = SCRIPT[SCRIPT.index("function readJSON("):SCRIPT.index("// ---------------------------------------------------------------- theme")]
    assert "if (known && known.wait) return known.wait;" in body   # one request at a time
    assert "Date.now() - known.at < fresh" in body                 # a short cache
    assert "r.status >= 500 && tries" in body                      # server error: once more
    assert "ask(1)" in body                                        # one retry, no more
    assert "localStorage" not in body and "sessionStorage" not in body


def test_the_status_pollers_ask_the_same_address():
    """The top bar and Home ask together on returning to the tab: one request."""
    assert 'readJSON("/api/status")' in SCRIPT
    assert "readJSON(window.STM_STATUS_URL)" in SCRIPT


def test_search_asks_ahead_of_opening():
    assert 'b.addEventListener("pointerenter", warm);' in SCRIPT
    assert 'b.addEventListener("focus", warm);' in SCRIPT


def test_api_status_is_where_the_bar_asks(client):
    from flask import url_for

    with client.application.test_request_context():
        assert url_for("main.api_status") == "/api/status"


# ------------------------------------------------------- speculation rules

def test_signed_in_pages_fetch_links_ahead(client):
    rules = rules_of(client.get("/dashboard").get_data(as_text=True))
    assert rules["prefetch"][0]["eagerness"] == "moderate"
    assert "prerender" not in rules  # a page's script never runs ahead


def test_links_that_change_something_are_never_fetched_ahead(client):
    rule = rules_of(client.get("/dashboard").get_data(as_text=True))["prefetch"][0]["where"]["and"]
    left_out = {p["pathname"] for p in rule[1]["not"]["href_matches"]}
    for path in ("/logout", "/q", "/deploy/*", "/calendar/leave.ics", "/reports/lines.csv",
                 "/reports/weekly-email", "/history/*/export.*", "/api/*"):
        assert path in left_out
    assert "[download]" in rule[2]["not"]["selector_matches"]


def test_signed_out_pages_have_no_rules(app, user_id):
    for path in ("/", "/login"):
        html = app.test_client().get(path).get_data(as_text=True)
        assert rules_of(html) is None
        assert 'name="stm-made"' not in html


def test_a_page_fetched_long_before_its_click_loads_again(client):
    html = client.get("/dashboard").get_data(as_text=True)
    assert re.search(r'<meta name="stm-made" content="\d{13}">', html)
    assert 'nav.deliveryType !== "navigational-prefetch"' in SCRIPT
    assert "if (staleFromPrefetch()) { window.location.reload(); return; }" in SCRIPT


# --------------------------------------------------------- service worker

def test_the_worker_is_served_from_the_root(app, user_id):
    answer = app.test_client().get("/sw.js")
    assert answer.status_code == 200
    assert answer.mimetype == "text/javascript"
    assert answer.headers["Cache-Control"] == "no-cache"
    assert answer.get_data(as_text=True) == WORKER


def test_the_page_registers_the_worker():
    assert 'navigator.serviceWorker.register("/sw.js")' in SCRIPT


def test_the_worker_keeps_only_versioned_static_files():
    keepable = WORKER[WORKER.index("function keepable("):WORKER.index("// Older versions")]
    assert 'url.pathname.indexOf("/static/") === 0' in keepable
    assert 'url.pathname.indexOf("/static/uploads/") !== 0' in keepable  # no one's photo
    assert 'url.searchParams.has("v")' in keepable
    assert 'req.method !== "GET"' in WORKER
    assert "/api/" not in WORKER.replace("/api/ answers", "")
