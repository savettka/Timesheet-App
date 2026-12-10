"""Pages that read many days load each day's breaks all together, not with
a query a day: 90 days with a break each must not cost 90 more queries."""

import datetime as dt

import pytest
from sqlalchemy import event

from app import db
from app.models import BreakSegment, Salary, TimeEntry


@pytest.fixture
def a_season(app, user_id):
    with app.app_context():
        db.session.add(Salary(user_id=user_id, starts=dt.date(2026, 8, 1), amount=23000))
        d = dt.date(2026, 8, 14)
        while d < dt.date(2026, 11, 12):
            e = TimeEntry(user_id=user_id, date=d, login_time=dt.time(9, 0), logout_time=dt.time(18, 0))
            e.breaks.append(BreakSegment(break_start=dt.time(13, 0), break_end=dt.time(14, 0)))
            db.session.add(e)
            d += dt.timedelta(days=1)
        db.session.commit()


@pytest.mark.parametrize("url", ["/pay", "/history/2026/10", "/reports?range=month", "/dashboard", "/api/status"])
def test_a_page_reads_its_days_in_a_few_queries(app, client, a_season, url):
    seen = []
    with app.app_context():
        listen = lambda *args: seen.append(1)
        event.listen(db.engine, "before_cursor_execute", listen)
        try:
            assert client.get(url).status_code == 200
        finally:
            event.remove(db.engine, "before_cursor_execute", listen)
    assert len(seen) <= 30, f"{url}: {len(seen)} queries"
