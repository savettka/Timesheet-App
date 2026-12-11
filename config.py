import os
import time

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# STM has no per-user timezone setting -- every datetime.now()/date.today()
# call in the app uses the server's local clock. PythonAnywhere (and most
# hosts) default that to UTC, which silently shifts every punch, login
# stamp, and suggested logout time by however far the server is from the
# user's real timezone. Pin it here so "now" in the app matches the user's
# actual wall clock instead of the host's.
#
# Only where the zone can actually be switched (Linux, like PythonAnywhere).
# Windows can't read a name like "Asia/Kolkata" -- it silently falls back to
# UTC instead -- so run on a Windows PC, STM keeps the PC's own clock, which is
# already the user's wall clock.
TIMEZONE = os.environ.get("TIMEZONE", "Asia/Kolkata")
if hasattr(time, "tzset"):
    os.environ["TZ"] = TIMEZONE
    time.tzset()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-key-change-me-in-production")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", f"sqlite:///{os.path.join(BASE_DIR, 'instance', 'stm.db')}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # The key that task words, notes, pay and email addresses are encrypted
    # with in the database (app/sealed.py): 32 characters or more. Left
    # unset, nothing is encrypted. Once set it's the only way to read them.
    DATA_KEY = os.environ.get("STM_DATA_KEY")

    # Send the sign-in cookies only on requests that start on STM itself, so
    # another website can't submit STM's forms -- log someone out, remove a
    # user -- riding on the visitor's signed-in session.
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SAMESITE = "Lax"

    # Profile pictures get downscaled to a small square on upload, so the
    # only reason to accept a large file is the original phone photo.
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024  # 8 MB

    # Email settings for sign-in codes. Left unset, code sign-in is simply
    # not offered. Defaults suit Gmail, which is the one SMTP host
    # PythonAnywhere's free tier allows out.
    SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_USERNAME = os.environ.get("SMTP_USERNAME")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD")
    SMTP_USE_SSL = os.environ.get("SMTP_USE_SSL", "").lower() in {"1", "true", "yes"}
    MAIL_FROM = os.environ.get("MAIL_FROM")
    # Or send through Resend's web API, which the free tier allows: its key,
    # with MAIL_FROM an address on a domain verified there. Replies go to
    # MAIL_REPLY_TO when set.
    RESEND_API_KEY = os.environ.get("RESEND_API_KEY")
    MAIL_REPLY_TO = os.environ.get("MAIL_REPLY_TO")

    # Updates from GitHub (app/deploy.py): the webhook's shared secret, and
    # the branch the site runs. Left unset, /deploy/github doesn't exist.
    DEPLOY_SECRET = os.environ.get("DEPLOY_SECRET")
    DEPLOY_BRANCH = os.environ.get("DEPLOY_BRANCH", "claude/stm-timesheet-app-tvtw3c")

    # Your own domain, through a proxy in front (app/proxy.py): the secret it
    # sends, so its word on the visitor's address and the domain is trusted.
    # Left unset, nothing it sends is believed.
    PROXY_SECRET = os.environ.get("STM_PROXY_SECRET")
    # That domain's address (https://...): pages opened at this server's own
    # address go on there. Left unset, they stay.
    PUBLIC_URL = os.environ.get("STM_PUBLIC_URL")

    # One account's saved Timesheet lines for another program to read
    # (/api/export/lines): the token it must send, and the username whose
    # lines it gets. Left unset, the address doesn't exist.
    EXPORT_TOKEN = os.environ.get("STM_EXPORT_TOKEN")
    EXPORT_USER = os.environ.get("STM_EXPORT_USER")

    # Punches from a chat (/api/punch/teams): the token a flow must send with
    # each message. Left unset, the address doesn't exist.
    TEAMS_TOKEN = os.environ.get("STM_TEAMS_TOKEN")

    # Who to email for an account, shown on the landing page. Left unset,
    # the page says STM is free and leaves the address out.
    CONTACT_EMAIL = os.environ.get("STM_CONTACT_EMAIL")
