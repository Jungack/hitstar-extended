"""Logging in to the admin page.

The password is kept as a scrypt hash in a file (config admin_password_file), set with
'hitstar-extended password'. A login gets a random session key in a cookie; the
database keeps only the key's SHA-256, valid until 14 days after the last use. Setting a
new password logs every session out.

Every failed login is logged as "login failed from <address>", which fail2ban can
watch (see README, Protecting the admin page). On top of that, an address that failed
10 times in 15 minutes gets no answer to its passwords until those failures are older.
"""

import base64
import hashlib
import hmac
import os
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .errors import UserError

COOKIE = "hitstar_admin"
SESSION_DAYS = 14
MIN_LENGTH = 10
MAX_FAILURES, WINDOW = 10, 15 * 60
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        name, n, r, p, salt, digest = stored.strip().split("$")
        if name != "scrypt":
            return False
        expected = base64.b64decode(digest)
        found = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt),
                               n=int(n), r=int(r), p=int(p), dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(found, expected)


def check_new_password(password: str) -> None:
    if len(password) < MIN_LENGTH:
        raise UserError("auth.short", f"the password needs at least {MIN_LENGTH} characters",
                        min=MIN_LENGTH)


def read_password(path: Path) -> str | None:
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return text or None


def write_password(path: Path, password: str) -> None:
    """Save the password's hash; only the file's owner can read it."""
    check_new_password(password)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(hash_password(password) + "\n")
    os.replace(tmp, path)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _key(session: str) -> str:
    return hashlib.sha256(session.encode("ascii", "replace")).hexdigest()


def start_session(store) -> str:
    """A new login: the cookie's value."""
    session = secrets.token_urlsafe(32)
    moment = datetime.now(UTC)
    store.run("DELETE FROM sessions WHERE expires_at < ?", (_stamp(moment),))
    store.insert("sessions", session_key=_key(session), created_at=_stamp(moment),
                 expires_at=_stamp(moment + timedelta(days=SESSION_DAYS)))
    return session


def check_session(store, session: str | None) -> bool:
    """Is it a login that hasn't expired? Using it keeps it for 14 more days."""
    if not session or len(session) > 100:
        return False
    row = store.one("SELECT * FROM sessions WHERE session_key = ?", (_key(session),))
    moment = datetime.now(UTC)
    if row is None or row["expires_at"] < _stamp(moment):
        return False
    if row["expires_at"] < _stamp(moment + timedelta(days=SESSION_DAYS - 1)):
        store.update("sessions", {"session_key": row["session_key"]},
                     expires_at=_stamp(moment + timedelta(days=SESSION_DAYS)))
    return True


def end_session(store, session: str | None) -> None:
    if session:
        store.run("DELETE FROM sessions WHERE session_key = ?", (_key(session),))


def end_all_sessions(store) -> int:
    count = store.value("SELECT COUNT(*) AS n FROM sessions") or 0
    store.run("DELETE FROM sessions")
    return count


class Throttle:
    """Failed logins per address in the last WINDOW seconds."""

    def __init__(self, limit: int = MAX_FAILURES, window: float = WINDOW):
        self.limit, self.window = limit, window
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, address: str, moment: float) -> list[float]:
        times = [t for t in self._failures.get(address, []) if moment - t < self.window]
        if times:
            self._failures[address] = times
        else:
            self._failures.pop(address, None)
        return times

    def blocked(self, address: str) -> bool:
        with self._lock:
            return len(self._recent(address, time.monotonic())) >= self.limit

    def failed(self, address: str) -> None:
        with self._lock:
            moment = time.monotonic()
            self._failures[address] = [*self._recent(address, moment), moment]
            if len(self._failures) > 10000:  # many addresses: forget the oldest
                oldest = sorted(self._failures, key=lambda a: self._failures[a][-1])
                for name in oldest[:5000]:
                    del self._failures[name]

    def succeeded(self, address: str) -> None:
        with self._lock:
            self._failures.pop(address, None)
