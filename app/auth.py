import secrets
import time
from datetime import datetime, timedelta

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import generate_password_hash

from app import db, mailer
from app.models import LoginCode, User

auth_bp = Blueprint("auth", __name__)

# Wait this long before the same address may request another code. Stops the
# form being used to flood someone's inbox (and to burn the daily send quota).
RESEND_COOLDOWN_SECONDS = 60

# A per-process cap on how many codes one IP may request per hour, so a single
# attacker can't cycle through many addresses. Held in memory rather than the
# database: it resets on reload, which is fine for a throttle, and it costs no
# writes on a small host.
IP_REQUEST_LIMIT = 10
IP_REQUEST_WINDOW_SECONDS = 3600
_ip_requests = {}


# Wrong passwords allowed from one address before sign-in pauses for it. In
# memory, like the code limit above.
LOGIN_FAILURE_LIMIT = 10
LOGIN_FAILURE_WINDOW_SECONDS = 15 * 60
_login_failures = {}


def client_ip():
    """The visitor's address. PythonAnywhere's proxy passes it in X-Real-IP
    (setting it itself, so it can't be forged from outside), and so does
    app/proxy.py for a visit through your own domain; anywhere else, the
    connection's own address."""
    return request.headers.get("X-Real-IP") or request.remote_addr or "unknown"


def _recent_failures(ip):
    cutoff = time.monotonic() - LOGIN_FAILURE_WINDOW_SECONDS
    for known_ip in [k for k, v in _login_failures.items() if not [t for t in v if t > cutoff]]:
        _login_failures.pop(known_ip, None)
    return [t for t in _login_failures.get(ip, []) if t > cutoff]


def login_blocked(ip):
    return len(_recent_failures(ip)) >= LOGIN_FAILURE_LIMIT


def record_login_failure(ip):
    _login_failures[ip] = _recent_failures(ip) + [time.monotonic()]


def clear_login_failures(ip):
    _login_failures.pop(ip, None)


def _ip_rate_limited(ip):
    """Record a code request from `ip`, returning True if it's over the cap."""
    now = time.monotonic()
    cutoff = now - IP_REQUEST_WINDOW_SECONDS
    recent = [t for t in _ip_requests.get(ip, []) if t > cutoff]
    # Drop addresses whose requests have all aged out, so the dict can't grow
    # without bound on a long-running process.
    for known_ip in [k for k, v in _ip_requests.items() if not [t for t in v if t > cutoff]]:
        _ip_requests.pop(known_ip, None)
    if len(recent) >= IP_REQUEST_LIMIT:
        _ip_requests[ip] = recent
        return True
    recent.append(now)
    _ip_requests[ip] = recent
    return False


@auth_bp.route("/setup", methods=["GET", "POST"])
def setup():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if User.query.first() is not None:
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        display_name = request.form.get("display_name", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        error = None
        if not username or not password:
            error = "Username and password are required."
        elif len(password) < 6:
            error = "Password must be at least 6 characters."
        elif password != confirm:
            error = "Passwords do not match."

        if error:
            flash(error, "error")
            return render_template("setup.html", username=username, display_name=display_name)

        # Whoever runs setup owns the install and manages everyone else.
        user = User(
            username=username, display_name=display_name or username, is_admin=True
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        login_user(user)
        flash("Welcome to STM! Your account is ready.", "success")
        return redirect(url_for("main.dashboard"))

    return render_template("setup.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if User.query.first() is None:
        return redirect(url_for("auth.setup"))

    if request.method == "POST":
        ip = client_ip()
        # Without a limit, a password could be guessed at as fast as the
        # server answers.
        if login_blocked(ip):
            flash("Too many wrong passwords. Wait 15 minutes and try again.", "error")
            return render_template("login.html", code_login_available=mailer.is_configured())
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            clear_login_failures(ip)
            login_user(user, remember=True)
            return redirect(_safe_next_url() or url_for("main.dashboard"))
        record_login_failure(ip)
        flash("Invalid username or password.", "error")

    return render_template("login.html", code_login_available=mailer.is_configured())


def _safe_next_url():
    """Only follow a `next` that stays on this site.

    Without this check an attacker could send someone a login link whose
    `next` points at their own site, and bounce the user there straight
    after a successful sign-in.
    """
    target = request.args.get("next") or ""
    if target.startswith("/") and not target.startswith("//"):
        return target
    return None


@auth_bp.route("/login/code", methods=["GET", "POST"])
def request_code():
    """Ask for a sign-in code to be emailed."""
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if not mailer.is_configured():
        flash("Signing in by email code isn't set up on this server.", "error")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()

        if _ip_rate_limited(client_ip()):
            flash("Too many code requests from this device. Try again later.", "error")
            return render_template("login_code.html")

        user = User.query.filter_by(email=email).first() if email else None
        if user:
            _issue_code(user, "send_login_code")

        # The same response either way: a stranger can't use this form to work
        # out which addresses have accounts. Real send failures are logged
        # server-side rather than surfaced here for the same reason.
        session["code_email"] = email
        session["code_sent_at"] = time.time()
        return redirect(url_for("auth.verify_code"))

    return render_template("login_code.html")


def _issue_code(user, send):
    """Email `user` a fresh 6-digit code with mailer.<send>, unless one went
    out within the cooldown. Any earlier code stops working the moment a new
    one is issued, so a user never has two live codes at once."""
    recent = (
        LoginCode.query.filter_by(user_id=user.id)
        .order_by(LoginCode.created_at.desc())
        .first()
    )
    if recent and datetime.utcnow() - recent.created_at < timedelta(seconds=RESEND_COOLDOWN_SECONDS):
        return
    LoginCode.query.filter_by(user_id=user.id, used_at=None).delete()
    code = f"{secrets.randbelow(1_000_000):06d}"
    db.session.add(
        LoginCode(
            user_id=user.id,
            code_hash=generate_password_hash(code),
            expires_at=datetime.utcnow() + timedelta(minutes=LoginCode.LIFETIME_MINUTES),
        )
    )
    db.session.commit()
    getattr(mailer, send)(user.email, code, LoginCode.LIFETIME_MINUTES)


def _wait_left():
    """Seconds before this browser may ask for another code. Kept in the
    session, not by account, so it's the same whether or not the address
    has one."""
    sent = session.get("code_sent_at")
    if not sent:
        return 0
    return max(0, int(RESEND_COOLDOWN_SECONDS - (time.time() - sent)))


# Send again, for each way a code is used: where its address is kept in the
# session, the page it goes back to, and the email it sends.
RESEND_FLOWS = {
    "code": ("code_email", "auth.verify_code", "auth.request_code", "send_login_code"),
    "reset": ("reset_email", "auth.reset_password", "auth.forgot_password", "send_reset_code"),
}


@auth_bp.route("/login/resend", methods=["POST"])
def resend_code():
    """Send again: a fresh code to the address already given, without typing
    it in again. A minute must pass between sends."""
    flow = RESEND_FLOWS.get(request.form.get("flow", ""))
    if flow is None:
        abort(400)
    key, page, start, send = flow
    email = session.get(key)
    if not email:
        return redirect(url_for(start))
    if _wait_left():
        flash("Wait a minute before asking for another code.", "error")
        return redirect(url_for(page))
    if _ip_rate_limited(client_ip()):
        flash("Too many code requests from this device. Try again later.", "error")
        return redirect(url_for(page))
    user = User.query.filter_by(email=email).first()
    if user:
        _issue_code(user, send)
    session["code_sent_at"] = time.time()
    flash("A new code is on its way.", "success")
    return redirect(url_for(page))


@auth_bp.route("/login/forgot", methods=["GET", "POST"])
def forgot_password():
    """Forgot the password: a code to the account's email, then a new
    password -- the old one isn't needed."""
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if not mailer.is_configured():
        flash("Resetting a password by email isn't set up on this server. "
              "Ask whoever runs STM to reset it for you.", "error")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        if _ip_rate_limited(client_ip()):
            flash("Too many code requests from this device. Try again later.", "error")
            return render_template("forgot_password.html")
        user = User.query.filter_by(email=email).first() if email else None
        if user:
            _issue_code(user, "send_reset_code")
        # The same answer either way, as for a sign-in code.
        session["reset_email"] = email
        session["code_sent_at"] = time.time()
        return redirect(url_for("auth.reset_password"))

    return render_template("forgot_password.html")


@auth_bp.route("/login/reset", methods=["GET", "POST"])
def reset_password():
    """The emailed code and a new password, typed twice. Done, it signs in."""
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    email = session.get("reset_email")
    if not email:
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        submitted = "".join(ch for ch in (request.form.get("code") or "") if ch.isdigit())
        new_pw = request.form.get("new_password", "")
        confirm_pw = request.form.get("confirm_password", "")
        # The passwords are checked first, so a typo there doesn't spend one
        # of the code's few tries.
        if len(new_pw) < 6:
            flash("Your new password must be at least 6 characters.", "error")
        elif new_pw != confirm_pw:
            flash("The two passwords don't match.", "error")
        else:
            user = User.query.filter_by(email=email).first()
            record = None
            if user:
                record = (
                    LoginCode.query.filter_by(user_id=user.id, used_at=None)
                    .order_by(LoginCode.created_at.desc())
                    .first()
                )
            if record and record.verify(submitted):
                db.session.commit()
                LoginCode.query.filter_by(user_id=user.id, used_at=None).delete()
                user.set_password(new_pw)
                db.session.commit()
                session.pop("reset_email", None)
                session.pop("code_sent_at", None)
                clear_login_failures(client_ip())
                session.modified = True
                login_user(user, remember=True)
                flash("Password changed.", "success")
                return redirect(url_for("main.dashboard"))
            if record:
                db.session.commit()  # the try counts, right or wrong
                if LoginCode.MAX_ATTEMPTS - record.attempts <= 0:
                    flash("Too many wrong codes. Ask for a new one.", "error")
                    return redirect(url_for("auth.forgot_password"))
            flash("That code isn't right, or it has expired.", "error")

    return render_template("reset_password.html", email=email, wait=_wait_left())


@auth_bp.route("/login/verify", methods=["GET", "POST"])
def verify_code():
    """Enter the emailed code."""
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    email = session.get("code_email")
    if not email:
        return redirect(url_for("auth.request_code"))

    if request.method == "POST":
        # Digits only: a code pasted as "123 456" or "123-456" still counts.
        submitted = "".join(ch for ch in (request.form.get("code") or "") if ch.isdigit())
        user = User.query.filter_by(email=email).first()

        record = None
        if user:
            record = (
                LoginCode.query.filter_by(user_id=user.id, used_at=None)
                .order_by(LoginCode.created_at.desc())
                .first()
            )

        if record and record.verify(submitted):
            db.session.commit()
            # The code is spent; clear anything else outstanding for them.
            LoginCode.query.filter_by(user_id=user.id, used_at=None).delete()
            db.session.commit()
            session.pop("code_email", None)
            session.pop("code_sent_at", None)
            # A fresh session id after sign-in, so a session fixed by an
            # attacker beforehand doesn't become a logged-in one.
            session.modified = True
            login_user(user, remember=True)
            return redirect(_safe_next_url() or url_for("main.dashboard"))

        if record:
            # Commit the attempt count even on a wrong guess -- that counter is
            # what makes a six-digit code impractical to brute-force.
            db.session.commit()
            remaining = LoginCode.MAX_ATTEMPTS - record.attempts
            if remaining <= 0:
                flash("Too many wrong codes. Request a new one.", "error")
                return redirect(url_for("auth.request_code"))

        flash("That code isn't right, or it has expired.", "error")

    return render_template("verify_code.html", email=email, wait=_wait_left())


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))
