"""What the database keeps encrypted, so a copy of its file gives away no
task words, notes, pay or email addresses.

With STM_DATA_KEY set, the columns marked Sealed, SealedNumber or SealedMatch
in app/models.py are encrypted on their way into the database and opened on
their way out; the rest of the app sees the words and figures as before.
Dates, clock times, hours and usernames stay as they are: the pages ask the
database for them.

  - Sealed and SealedNumber use AES-256-GCM with a fresh nonce each time,
    so the same words never look the same twice.
  - SealedMatch (email addresses, the leave calendar's secret) uses
    AES-SIV, where the same value always seals the same way: a sign-in can
    still find its account, and two accounts still can't share an address.

Left unset, nothing is encrypted and the library isn't loaded.

The first start with a key seals what's already there, under one write lock,
then rebuilds the file so no freed page still holds the old words. A row in
data_seal marks the database as sealed, and with which key: after that STM
won't start without the key, or with another one, instead of showing or
writing something wrong.

The key is the only way back in. Lose it and what's sealed is gone.

From a Bash console (in the app's folder, with its virtualenv's Python):

    python -m app.sealed status     how much is sealed, how much isn't
    python -m app.sealed open       decrypt everything again (needs the key
                                    in STM_DATA_KEY)

After open, the running site answers 503 until it's restarted with the key
taken out (to stay unencrypted) or with a new one (to change the key).
"""
import base64
import os
import sys

import sqlalchemy as sa
from flask import current_app
from sqlalchemy.types import Text, TypeDecorator

from app import db

SEALED = "enc:v1:"
MATCHED = "eq:v1:"
SHORTEST_KEY = 32
PROOF = "stm"


class DataKeyError(RuntimeError):
    """The key is missing, too short, or not this database's."""


class Box:
    """The two ciphers, their keys drawn from the one in STM_DATA_KEY."""

    def __init__(self, secret):
        if len(secret) < SHORTEST_KEY:
            raise DataKeyError(f"STM_DATA_KEY must be at least {SHORTEST_KEY} characters.")
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM, AESSIV
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        def drawn(length, purpose):
            return HKDF(algorithm=hashes.SHA256(), length=length, salt=None, info=purpose).derive(secret.encode())

        self._gcm = AESGCM(drawn(32, b"stm sealed v1"))
        self._siv = AESSIV(drawn(64, b"stm matched v1"))

    def seal(self, words):
        nonce = os.urandom(12)
        return SEALED + _text(nonce + self._gcm.encrypt(nonce, words.encode(), None))

    def open(self, token):
        held = _bytes(token[len(SEALED):])
        return self._gcm.decrypt(held[:12], held[12:], None).decode()

    def seal_match(self, words):
        return MATCHED + _text(self._siv.encrypt(words.encode(), None))

    def open_match(self, token):
        return self._siv.decrypt(_bytes(token[len(MATCHED):]), None).decode()


def _text(held):
    return base64.urlsafe_b64encode(held).decode()


def _bytes(text):
    return base64.urlsafe_b64decode(text.encode())


def box():
    """The running app's Box, or None with no key set."""
    return current_app.extensions.get("sealed")


# ------------------------------------------------------------ column types

class Sealed(TypeDecorator):
    """Words. An empty value stays empty: there's nothing in it to hide, and
    the pages ask the database for the lines that have words."""

    impl = Text
    cache_ok = True

    def seal(self, key, value):
        return key.seal(value)

    def open(self, key, token):
        return key.open(token)

    def plain(self, value):
        return value

    def process_bind_param(self, value, dialect):
        key = box()
        if key is None or value is None or value == "":
            return value
        return self.seal(key, self.plain(value))

    def process_result_value(self, value, dialect):
        key = box()
        if key is not None and isinstance(value, str) and value.startswith((SEALED, MATCHED)):
            value = self.open(key, value)
        return self.typed(value)

    def typed(self, value):
        return value


class SealedNumber(Sealed):
    """A figure, such as a salary: sealed as its digits, a number again
    once opened."""

    cache_ok = True

    def plain(self, value):
        return repr(float(value))

    def typed(self, value):
        return None if value is None else float(value)


class SealedMatch(Sealed):
    """Words the database is asked for by value, or keeps unique: the same
    words always seal the same way."""

    cache_ok = True

    def seal(self, key, value):
        return key.seal_match(value)

    def open(self, key, token):
        return key.open_match(token)


def columns():
    """Every sealed column, as (table, column, its type)."""
    return [(table.name, column.name, column.type)
            for table in db.metadata.sorted_tables for column in table.columns
            if isinstance(column.type, Sealed)]


# ------------------------------------------------------------- at start-up

def init_app(app):
    secret = app.config.get("DATA_KEY")
    app.extensions["sealed"] = Box(secret) if secret else None


def _mark(conn):
    row = conn.execute(sa.text("SELECT token FROM data_seal ORDER BY id LIMIT 1")).first()
    return row[0] if row else None


def _held(conn, table, column):
    """A column's values as the file holds them: (id, value), the empty left out."""
    return conn.execute(sa.text(
        f'SELECT id, "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL AND "{column}" != \'\'')).all()


def _put(conn, table, column, row_id, value):
    conn.execute(sa.text(f'UPDATE "{table}" SET "{column}" = :value WHERE id = :id'), {"value": value, "id": row_id})


def _rebuild():
    """Write the file out afresh, so no freed page keeps what a row used to
    hold. SQLite only: elsewhere that's the database server's business."""
    if db.engine.dialect.name != "sqlite":
        return
    with db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql("VACUUM")


def settle():
    """Called once the tables are there. With no key, only checks the
    database isn't a sealed one. With a key: checks it's this database's,
    or -- the first time -- seals everything already written."""
    key = box()
    with db.engine.connect() as conn:
        mark = _mark(conn)
    if key is None:
        if mark is not None:
            raise DataKeyError("This database is encrypted. Set STM_DATA_KEY to its key.")
        return
    if mark is not None:
        _prove(key, mark)
        return

    with db.engine.begin() as conn:
        # SQLite's driver otherwise starts the transaction only at the first
        # write, and two starts at once could both find no mark.
        if db.engine.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        mark = _mark(conn)
        if mark is None:
            for table, column, kind in columns():
                for row_id, value in _held(conn, table, column):
                    _put(conn, table, column, row_id, kind.seal(key, kind.plain(value)))
            conn.execute(sa.text("INSERT INTO data_seal (token) VALUES (:token)"), {"token": key.seal(PROOF)})
    if mark is None:
        _rebuild()
    else:
        _prove(key, mark)


def still_settled():
    """Whether the database is still as this app started on it: sealed if
    it has a key, not sealed if it has none. Opening it from a console (or
    sealing it from another start) under a running site changes that, and
    the site would then write words sealed into a database that isn't, or
    plain into one that is. Asked before every request, so it stops instead."""
    marked = db.session.execute(sa.text("SELECT 1 FROM data_seal LIMIT 1")).first() is not None
    return marked == (box() is not None)


def _prove(key, mark):
    try:
        right = key.open(mark) == PROOF
    except Exception:  # a wrong key, or a mark that isn't one
        right = False
    if not right:
        raise DataKeyError("STM_DATA_KEY isn't the key this database was encrypted with.")


def open_all():
    """Decrypt everything again and take the mark off. Returns how many
    values were opened. The key must come out of the settings afterwards,
    or the next start seals it all again."""
    key = box()
    if key is None:
        raise DataKeyError("Set STM_DATA_KEY to the database's key to open it.")
    opened = 0
    db.session.remove()
    with db.engine.begin() as conn:
        if db.engine.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        for table, column, kind in columns():
            for row_id, value in _held(conn, table, column):
                if isinstance(value, str) and value.startswith((SEALED, MATCHED)):
                    _put(conn, table, column, row_id, kind.typed(kind.open(key, value)))
                    opened += 1
        conn.execute(sa.text("DELETE FROM data_seal"))
    _rebuild()
    return opened


def status():
    """How many values are sealed and how many aren't, and whether the
    database is marked as sealed. Needs no key."""
    counts = {"sealed": 0, "plain": 0}
    with db.engine.connect() as conn:
        for table, column, _ in columns():
            for _, value in _held(conn, table, column):
                is_sealed = isinstance(value, str) and value.startswith((SEALED, MATCHED))
                counts["sealed" if is_sealed else "plain"] += 1
        counts["marked"] = _mark(conn) is not None
    return counts


def _console(action):
    from flask import Flask

    import app.models  # noqa: F401 -- the tables

    if action == "open":
        from app import create_app

        with create_app().app_context():
            print(f"Opened {open_all()} values. The site is stopped until it's restarted: take STM_DATA_KEY out "
                  "of the settings first, or put a new key there.")
        return 0
    if action == "status":
        # Not the whole app: a sealed database won't start without its key,
        # and counting needs none.
        bare = Flask(__name__)
        bare.config.from_object("config.Config")
        db.init_app(bare)
        with bare.app_context():
            counts = status()
        print(f"{counts['sealed']} sealed, {counts['plain']} not. "
              + ("The database is marked as encrypted." if counts["marked"] else "The database isn't encrypted."))
        return 0
    print("python -m app.sealed status | open")
    return 2


if __name__ == "__main__":
    # Run as a script this file is a second copy of app.sealed, with column
    # types of its own that no model uses: hand over to the real one.
    from app import sealed

    sys.exit(sealed._console(sys.argv[1] if len(sys.argv) > 1 else ""))
