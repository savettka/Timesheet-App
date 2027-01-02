from datetime import datetime

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app import db
from app.sealed import Sealed, SealedMatch, SealedNumber

DEFAULT_WORKDAYS = "0,1,2,3,4,5"  # Monday .. Saturday (Python weekday(): Mon=0 .. Sun=6)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    display_name = db.Column(db.String(120), nullable=True)

    # Only admins can add or remove accounts, or see that other accounts
    # exist at all. The first account created (the one that runs setup)
    # becomes the admin.
    is_admin = db.Column(db.Boolean, nullable=False, default=False)

    # Filename of the uploaded profile picture, relative to
    # app/static/uploads/avatars/. None means "show initials instead".
    avatar_filename = db.Column(db.String(120), nullable=True)

    # Where sign-in codes are sent. Stored lowercased so lookups are
    # case-insensitive; unique so a code request can only ever match one
    # account. Sealed so that the same address always looks the same in the
    # database (app/sealed.py), which is what keeps both of those true.
    email = db.Column(SealedMatch, unique=True, nullable=True, index=True)

    daily_target_hours = db.Column(db.Float, nullable=False, default=8.0)
    weekly_target_hours = db.Column(db.Float, nullable=False, default=48.0)
    workdays = db.Column(db.String(20), nullable=False, default=DEFAULT_WORKDAYS)

    # Optional "usual" Saturday start time, used only to project a Saturday
    # logout clock-time before Saturday actually starts (Settings).
    saturday_login_hint = db.Column(db.Time, nullable=True)

    # The break normally taken, used to push suggested clock-out times later
    # so they hold even before the break has been recorded. These never touch
    # recorded hours -- those always come from breaks actually logged.
    weekday_break_minutes = db.Column(db.Integer, nullable=False, default=60)
    saturday_break_minutes = db.Column(db.Integer, nullable=False, default=30)

    # The Timesheet timer, while it runs: what's being worked on and since
    # when. Stopping it (or a Break or Logout) writes the line.
    timer_text = db.Column(Sealed, nullable=True)
    timer_start = db.Column(db.DateTime, nullable=True)

    # The symbol pay is shown in (Settings -> Pay). None means rupees.
    pay_currency = db.Column(db.String(4), nullable=True)

    # Home's cards as arranged: JSON {"order": [...], "hidden": [...]} of
    # card names (main.DASHBOARD_CARDS). None is the usual layout.
    dashboard_layout = db.Column(db.Text, nullable=True)

    # The weekly report email, 15 minutes after the last workday's logout
    # (app/weekly_report.py). On unless switched off in Settings.
    weekly_report = db.Column(db.Boolean, nullable=False, default=True)

    # The in-app reminders, as switched in Settings: JSON over the defaults
    # in app/reminders.py. None is every default.
    reminder_settings = db.Column(db.Text, nullable=True)

    # The secret in the leave calendar's address (/calendar/leave.ics), for
    # Outlook or Google Calendar to subscribe to. None until one is made.
    ics_token = db.Column(SealedMatch, nullable=True, unique=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    entries = db.relationship(
        "TimeEntry", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    login_codes = db.relationship(
        "LoginCode", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    work_blocks = db.relationship(
        "WorkBlock", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    salaries = db.relationship(
        "Salary", backref="user", lazy=True, cascade="all, delete-orphan",
        order_by="Salary.starts.desc()",
    )
    pay_records = db.relationship(
        "PayRecord", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    pay_extras = db.relationship(
        "PayExtra", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    week_templates = db.relationship(
        "WeekTemplate", backref="user", lazy=True, cascade="all, delete-orphan",
        order_by="WeekTemplate.name",
    )
    goals = db.relationship("Goal", backref="user", lazy=True, cascade="all, delete-orphan")
    reminder_logs = db.relationship("ReminderLog", backref="user", lazy=True, cascade="all, delete-orphan")
    entry_changes = db.relationship("EntryChange", backref="user", lazy=True, cascade="all, delete-orphan")
    balance_adjustments = db.relationship("BalanceAdjustment", backref="user", lazy=True,
                                          cascade="all, delete-orphan")
    holidays = db.relationship("Holiday", backref="user", lazy=True, cascade="all, delete-orphan",
                               order_by="Holiday.date")
    hours_plans = db.relationship("HoursPlan", backref="user", lazy=True, cascade="all, delete-orphan",
                                  order_by="HoursPlan.starts.desc()")

    PAY_CURRENCIES = {"₹": "₹ Rupee", "£": "£ Pound", "$": "$ Dollar", "€": "€ Euro"}

    @property
    def pay_symbol(self):
        return self.pay_currency if self.pay_currency in self.PAY_CURRENCIES else "₹"

    def set_password(self, raw_password):
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password):
        return check_password_hash(self.password_hash, raw_password)

    def workday_set(self):
        return {int(d) for d in self.workdays.split(",") if d != ""}

    def target_hours_for_weekday(self, weekday):
        """The old rule: the daily target on the ticked workdays. Days before
        the first set of hours (HoursPlan) still use it."""
        return self.daily_target_hours if weekday in self.workday_set() else 0.0

    def plan_on(self, day):
        """The set of hours in force on a day: the latest starting on or
        before it, or None before the first."""
        return next((plan for plan in self.hours_plans if plan.starts <= day), None)

    def day_hours_on(self, day):
        """Mon-Sun standard hours in force on a day, as seven numbers."""
        plan = self.plan_on(day)
        if plan is not None:
            return plan.day_hours()
        return [self.target_hours_for_weekday(i) for i in range(7)]

    def target_hours_on(self, day):
        """A date's standard hours, before any leave or override on it."""
        return self.day_hours_on(day)[day.weekday()]

    def expected_break_hours_for(self, weekday):
        """The break normally taken on this weekday, in hours. Saturday (5)
        and Sunday (6) use the shorter weekend allowance."""
        minutes = (
            self.saturday_break_minutes if weekday >= 5 else self.weekday_break_minutes
        )
        return max(0, minutes or 0) / 60.0

    @property
    def initials(self):
        source = (self.display_name or self.username).strip()
        parts = [p for p in source.split() if p]
        if len(parts) >= 2:
            return (parts[0][0] + parts[1][0]).upper()
        return source[:1].upper() if source else "?"


class TimeEntry(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    date = db.Column(db.Date, nullable=False)
    login_time = db.Column(db.Time, nullable=True)
    logout_time = db.Column(db.Time, nullable=True)
    notes = db.Column(Sealed, nullable=True)

    # When set, replaces the usual weekday-based target for this specific date
    # (e.g. 0 for a day off, half the daily target for a half day).
    target_override = db.Column(db.Float, nullable=True)
    leave_label = db.Column(Sealed, nullable=True)

    # How the day was classified on the entry form: "half", "full", "custom",
    # or None for an ordinary working day. target_override still holds the
    # resulting hours -- this records the intent, so a leave day can skip the
    # assumed break and show the right option when the form is reopened.
    leave_type = db.Column(db.String(10), nullable=True)

    LEAVE_TYPES = {"half": "Half day leave", "full": "Full day leave"}

    # Pressed on History: every hour worked this day is paid once more
    # (logic.month_pay). The day's hours and balance stay as they are.
    double_pay = db.Column(db.Boolean, nullable=False, default=False, server_default="0")

    @property
    def is_leave(self):
        return self.leave_type in self.LEAVE_TYPES

    @property
    def effective_leave_type(self):
        """Which option the entry form should start on.

        Entries saved before day types existed only have the hours, so infer
        the type from those rather than showing them as ordinary working days
        -- reopening and saving one would otherwise wipe its override.
        """
        if self.leave_type:
            return self.leave_type
        if self.target_override is None:
            return None
        return "full" if self.target_override == 0 else "custom"

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Lazy for one day (the day editor's change history relies on it). Pages
    # that read many days load them with main.with_breaks(), all the breaks
    # in one more query rather than one query a day.
    breaks = db.relationship(
        "BreakSegment",
        backref="entry",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="BreakSegment.break_start",
    )

    __table_args__ = (db.UniqueConstraint("user_id", "date", name="uq_user_date"),)

    def is_open(self):
        return self.login_time is not None and self.logout_time is None

    def open_break(self):
        for b in self.breaks:
            if b.break_end is None:
                return b
        return None


class BreakSegment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    # Indexed: every dashboard/history render loads the breaks for each entry
    # on screen, and without this SQLite scans every break row in the table
    # (all users, all history) once per entry.
    entry_id = db.Column(
        db.Integer, db.ForeignKey("time_entry.id"), nullable=False, index=True
    )

    break_start = db.Column(db.Time, nullable=False)
    break_end = db.Column(db.Time, nullable=True)


class WorkBlock(db.Model):
    """A stretch of one day and what was worked on in it: a saved line on the
    Timesheet page, such as 12:47 to 2:00 PM.

    Only lines with something written are saved; clearing one deletes it. An
    end of 00:00 is the midnight that ends the day.
    """

    MAX_LENGTH = 300

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    text = db.Column(Sealed, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    # What was copied from the line ("13:00-14:00 Emails"), to post it on
    # another timesheet. It shows as copied only while it still says that,
    # so changing its times or words afterwards takes the mark off.
    copied = db.Column(Sealed)

    # The only lookup is "this user's lines on this day".
    __table_args__ = (db.Index("ix_work_block_user_date", "user_id", "date"),)

    def copy_mark(self):
        return f"{self.start_time:%H:%M}-{self.end_time:%H:%M} {self.text}"

    @property
    def is_copied(self):
        return bool(self.text) and self.copied == self.copy_mark()


class Salary(db.Model):
    """A monthly salary and the month it starts from (always the 1st). Each
    month's pay uses the latest one starting on or before it, so a rise
    never rewrites the months before it."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    starts = db.Column(db.Date, nullable=False)
    amount = db.Column(SealedNumber, nullable=False)

    __table_args__ = (db.UniqueConstraint("user_id", "starts", name="uq_salary_user_starts"),)


class HoursPlan(db.Model):
    """Standard hours for each day of the week (Mon-Sun) from a date on, set
    in Settings. A day uses the latest set starting on or before it, so a
    change never rewrites the days before it; days before the first use the
    old rule (the daily target on the ticked workdays)."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    starts = db.Column(db.Date, nullable=False)
    hours = db.Column(db.String(60), nullable=False)  # "8,8,8,8,8,4,0", Mon first

    __table_args__ = (db.UniqueConstraint("user_id", "starts", name="uq_hours_plan_user_starts"),)

    def day_hours(self):
        values = [float(v) for v in self.hours.split(",")]
        return (values + [0.0] * 7)[:7]

    @staticmethod
    def pack(values):
        return ",".join(f"{v:g}" for v in values)


class PayRecord(db.Model):
    """What a month's salary really came to, typed from the payslip, to set
    beside STM's estimate on the Pay page. month is the month's 1st."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    month = db.Column(db.Date, nullable=False)
    paid = db.Column(SealedNumber, nullable=False)

    __table_args__ = (db.UniqueConstraint("user_id", "month", name="uq_pay_record_user_month"),)


class PayExtra(db.Model):
    """Money a month pays beside salary and overtime, typed on the Pay page:
    a bonus, food treats, or both. Counted in the month's total
    (logic.month_pay). month is the month's 1st."""

    KINDS = (("bonus", "Bonus"), ("food", "Food treats"))

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    month = db.Column(db.Date, nullable=False)
    bonus = db.Column(SealedNumber, nullable=True)
    food = db.Column(SealedNumber, nullable=True)

    __table_args__ = (db.UniqueConstraint("user_id", "month", name="uq_pay_extra_user_month"),)


class WeekTemplate(db.Model):
    """A week's Timesheet lines kept under a name, to put on another week.
    lines is JSON: [{"weekday": 0-6, "start": minutes, "end": minutes,
    "text": ...}], minutes from the day's midnight (past 1,440 after it)."""

    MAX_NAME = 60

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(MAX_NAME), nullable=False)
    lines = db.Column(Sealed, nullable=False, default="[]")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("user_id", "name", name="uq_week_template_user_name"),)


class Goal(db.Model):
    """A goal kept to day by day (or week by week), with a streak, on Home:
    hours a day or a week, the Timesheet written, or logging out by a time.
    value is hours, a percentage, or -- log out by -- minutes after the
    day's midnight (past 1,440 after it). One of each kind; switched off
    rather than deleted, so its value is kept."""

    KINDS = {
        "daily_hours": "Hours a day",
        "weekly_hours": "Hours a week",
        "timesheet_written": "Timesheet written",
        "logout_by": "Log out by",
    }

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)
    value = db.Column(db.Float, nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)

    __table_args__ = (db.UniqueConstraint("user_id", "kind", name="uq_goal_user_kind"),)


class Holiday(db.Model):
    """A public holiday the office keeps (Settings -> Holidays). Saving one
    sets that day's target to 0 -- as a day of leave named for it -- unless
    the day already had its own; applied says STM did, so taking the
    holiday away can undo it."""

    MAX_NAME = 60

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    date = db.Column(db.Date, nullable=False)
    name = db.Column(db.String(MAX_NAME), nullable=False)
    applied = db.Column(db.Boolean, nullable=False, default=False)

    __table_args__ = (db.UniqueConstraint("user_id", "date", name="uq_holiday_user_date"),)


class BalanceAdjustment(db.Model):
    """Hours added to (or taken off) a month's balance by hand, on a date,
    with why: time off in lieu, a correction agreed with the office."""

    MAX_REASON = 120

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    date = db.Column(db.Date, nullable=False)
    hours = db.Column(db.Float, nullable=False)
    reason = db.Column(Sealed, nullable=False, default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class EntryChange(db.Model):
    """One change to a day's times (app/changes.py): what it was, what it
    became, and where it came from -- punch, edit (by hand), timer, import
    (copy last week or a template) or batch."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    entry_date = db.Column(db.Date, nullable=False)
    field = db.Column(db.String(30), nullable=False)
    old_value = db.Column(db.String(40), nullable=False, default="")
    new_value = db.Column(db.String(40), nullable=False, default="")
    source = db.Column(db.String(10), nullable=False)
    changed_at = db.Column(db.DateTime, nullable=False)

    __table_args__ = (db.Index("ix_entry_change_user_date", "user_id", "entry_date"),)


class ChatPunch(db.Model):
    """A chat message already turned into a punch, so the same message sent
    twice -- a flow retrying -- counts once. One that was refused isn't
    kept: it can be sent again once the day is put right."""

    id = db.Column(db.Integer, primary_key=True)
    message_id = db.Column(db.String(64), nullable=False, unique=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    at = db.Column(db.DateTime, nullable=False)


class ReminderLog(db.Model):
    """What went out (or was tried) for a period, so it goes only once: the
    weekly report for the week starting on period, say. status is
    "sending" while it's on its way, then "sent", "skipped" (nothing to
    report) or "failed" (tried again later)."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    kind = db.Column(db.String(30), nullable=False)
    period = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(10), nullable=False)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    tried_at = db.Column(db.DateTime, nullable=False)

    __table_args__ = (db.UniqueConstraint("user_id", "kind", "period", name="uq_reminder_user_kind_period"),)


class DataSeal(db.Model):
    """Says the database is encrypted, and with which key: one row, a known
    word sealed with it (app/sealed.py). No row, nothing is encrypted."""

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.Text, nullable=False)


class LoginCode(db.Model):
    """A one-time code emailed to a user so they can sign in without a password.

    The code itself is never stored -- only a hash of it -- so reading the
    database gives an attacker nothing usable. Each code is single-use, expires
    quickly, and dies after a handful of wrong guesses, which is what stops a
    six-digit code (a million combinations) from being brute-forced.
    """

    MAX_ATTEMPTS = 5
    LIFETIME_MINUTES = 10

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), nullable=False, index=True
    )

    code_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    used_at = db.Column(db.DateTime, nullable=True)

    def is_usable(self, now=None):
        now = now or datetime.utcnow()
        return (
            self.used_at is None
            and self.attempts < self.MAX_ATTEMPTS
            and now < self.expires_at
        )

    def verify(self, submitted_code):
        """Check a submitted code, counting the attempt either way.

        Returns True only for a correct code on a still-usable record. The
        attempt is recorded before the comparison so a caller that crashes
        mid-check can't be used to get unlimited free guesses.
        """
        if not self.is_usable():
            return False
        self.attempts += 1
        # check_password_hash compares in constant time, so a wrong code can't
        # be narrowed down by how long the check took.
        if check_password_hash(self.code_hash, submitted_code):
            self.used_at = datetime.utcnow()
            return True
        return False
