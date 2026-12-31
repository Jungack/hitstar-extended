"""The database shared by the command line, the admin page and the player.

SQLite (a file, the default) and MariaDB (through PyMySQL) use the same tables and
queries. Rows come back as plain dicts.

Tables:
    songs           one row per song (audio hash): the file that holds it and that file's
                    tags as last read (artist, title, album, year; NULL when missing)
    photos          one row per photo file, with the year it shows (or NULL)
    photo_hashes    what each photo's file held when last seen (SHA-256 and size), to
                    find the photo again when its file moves or is renamed
    decks           named games
    cards           a deck's card for a song: its number and the secret token of its QR
                    code, both NULL until a version with the card is committed. A card is
                    never deleted, so a song that comes back gets its old card back.
    versions        a deck's versions: committed ones (number 1, 2 ... and maybe a name),
                    and at most one draft (number NULL) that is still being changed.
                    Each has its own settings (JSON, see settings.py).
    version_cards   the cards of each version: photo, whether the photo was chosen by
                    hand (pinned), and the text the card shows
    version_photos  the photos each version may use
    hash_cache      audio and photo hashes by file path, size and modification time
    tag_cache       tags of music files the admin page listed, by path, size and time
    tag_edits       tag changes made on the admin page or the command line, to undo them
    deck_logs       what happened to each deck
    sessions        logins to the admin page
"""

import hashlib
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .errors import UserError

SCHEMA_VERSION = "3"
OLD_SCHEMA_VERSION = "2"  # hitstar-extended 1.x; 'migrate' turns it into 3

_TABLES = """
CREATE TABLE IF NOT EXISTS songs (
    content_hash CHAR(64) NOT NULL PRIMARY KEY,
    path TEXT NOT NULL,
    path_key CHAR(64) NOT NULL,
    kind VARCHAR(8) NOT NULL,
    artist TEXT,
    title TEXT,
    album TEXT,
    year INT,
    file_size BIGINT,
    file_mtime_ns BIGINT
){options};
CREATE INDEX IF NOT EXISTS songs_path ON songs (path_key);
CREATE TABLE IF NOT EXISTS photos (
    photo_id {id},
    path TEXT NOT NULL,
    path_key CHAR(64) NOT NULL UNIQUE,
    year INT,
    year_source VARCHAR(8)
){options};
CREATE TABLE IF NOT EXISTS photo_hashes (
    photo_id INT NOT NULL PRIMARY KEY,
    content_hash CHAR(64) NOT NULL,
    file_size BIGINT NOT NULL
){options};
CREATE INDEX IF NOT EXISTS photo_hashes_hash ON photo_hashes (content_hash);
CREATE TABLE IF NOT EXISTS decks (
    deck_id {id},
    name VARCHAR(100) NOT NULL UNIQUE,
    created_at VARCHAR(32) NOT NULL
){options};
CREATE TABLE IF NOT EXISTS cards (
    card_id {id},
    deck_id INT NOT NULL,
    content_hash CHAR(64) NOT NULL,
    card_number INT,
    token VARCHAR(64) UNIQUE,
    created_at VARCHAR(32) NOT NULL
){options};
CREATE INDEX IF NOT EXISTS cards_song ON cards (deck_id, content_hash);
CREATE TABLE IF NOT EXISTS versions (
    version_id {id},
    deck_id INT NOT NULL,
    number INT,
    name VARCHAR(100),
    status VARCHAR(16) NOT NULL,
    based_on INT,
    settings TEXT NOT NULL,
    created_at VARCHAR(32) NOT NULL,
    committed_at VARCHAR(32),
    UNIQUE (deck_id, number)
){options};
CREATE TABLE IF NOT EXISTS version_cards (
    version_id INT NOT NULL,
    card_id INT NOT NULL,
    photo_id INT,
    pinned SMALLINT NOT NULL DEFAULT 0,
    year INT,
    artist TEXT,
    title TEXT,
    album TEXT,
    PRIMARY KEY (version_id, card_id)
){options};
CREATE INDEX IF NOT EXISTS version_cards_card ON version_cards (card_id);
CREATE TABLE IF NOT EXISTS version_photos (
    version_id INT NOT NULL,
    photo_id INT NOT NULL,
    PRIMARY KEY (version_id, photo_id)
){options};
CREATE TABLE IF NOT EXISTS hash_cache (
    path_key CHAR(64) NOT NULL PRIMARY KEY,
    size BIGINT NOT NULL,
    mtime_ns BIGINT NOT NULL,
    kind VARCHAR(8) NOT NULL,
    content_hash CHAR(64) NOT NULL
){options};
CREATE TABLE IF NOT EXISTS tag_cache (
    path_key CHAR(64) NOT NULL PRIMARY KEY,
    size BIGINT NOT NULL,
    mtime_ns BIGINT NOT NULL,
    data TEXT NOT NULL
){options};
CREATE TABLE IF NOT EXISTS tag_edits (
    edit_id {id},
    path TEXT NOT NULL,
    content_hash CHAR(64),
    created_at VARCHAR(32) NOT NULL,
    old_tags TEXT NOT NULL,
    new_tags TEXT NOT NULL,
    undone_at VARCHAR(32)
){options};
CREATE TABLE IF NOT EXISTS deck_logs (
    log_id {id},
    deck_id INT NOT NULL,
    created_at VARCHAR(32) NOT NULL,
    action VARCHAR(32) NOT NULL,
    summary TEXT NOT NULL
){options};
CREATE TABLE IF NOT EXISTS sessions (
    session_key CHAR(64) NOT NULL PRIMARY KEY,
    created_at VARCHAR(32) NOT NULL,
    expires_at VARCHAR(32) NOT NULL
){options};
CREATE TABLE IF NOT EXISTS meta (
    name VARCHAR(32) NOT NULL PRIMARY KEY,
    value VARCHAR(255) NOT NULL
){options};
"""

TABLE_NAMES = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", _TABLES))

_DIALECTS = {
    "sqlite": {"id": "INTEGER PRIMARY KEY", "options": ""},
    "mariadb": {"id": "INT AUTO_INCREMENT PRIMARY KEY",
                "options": " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"},
}

# Names of decks and versions become folder names under output/: letters and digits of
# any alphabet, spaces and this punctuation, but no / or \ and nothing that can't be in
# a file name on Windows or macOS.
NAME_PUNCTUATION = " ._-'’&(),!+"
NAME_MAX = 100
AUTO_LABEL_RE = re.compile(r"v\d+")
# Version names that would mean another folder: the automatic labels', and those of the
# print runs inside a version's folder.
RESERVED_VERSION_NAMES = ("draft", "changes", "selection", "test-sheet", "batch", "reprint")


class DatabaseError(RuntimeError):
    pass


class NeedsMigration(DatabaseError):
    """The database was made by hitstar-extended 1: 'migrate' converts it."""


def check_name(name: str, what: str) -> str:
    """A deck or version name, as it is saved: it names a folder, so it has letters,
    digits, spaces and a little punctuation, starts with a letter or digit and doesn't
    end with a space or '.'. Accents count as one letter (é typed as e and ´ too)."""
    name = unicodedata.normalize("NFC", (name or "").strip())
    if (not name or len(name) > NAME_MAX or not name[0].isalnum() or name[-1] in ". "
            or any(not (char.isalnum() or char in NAME_PUNCTUATION) for char in name)):
        raise UserError("name.invalid", f"{what} name {name!r} is not allowed: use up to "
                        f"{NAME_MAX} letters, digits, spaces and "
                        f"{' '.join(NAME_PUNCTUATION.strip())}, starting with a letter or "
                        f"digit and not ending with a space or '.'",
                        name=name, max=NAME_MAX, punctuation=NAME_PUNCTUATION.strip())
    return name


def path_key(path) -> str:
    """Fixed-length key for a file path: paths can be longer than an index allows."""
    return hashlib.sha256(str(path).encode("utf-8", "surrogateescape")).hexdigest()


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def open_store(config, allow_old: bool = False) -> "Store":
    """The database, created if it doesn't exist. A database of hitstar-extended 1 opens
    only with allow_old (for 'migrate'); otherwise it raises NeedsMigration."""
    if config.db_backend == "mariadb":
        import pymysql
        from pymysql.cursors import DictCursor

        options = {"unix_socket": config.db_socket} if config.db_socket else \
            {"host": config.db_host, "port": config.db_port}
        try:
            conn = pymysql.connect(user=config.db_user, password=config.db_password,
                                   database=config.db_name, charset="utf8mb4",
                                   cursorclass=DictCursor, autocommit=False, **options)
        except pymysql.err.MySQLError as exc:
            raise DatabaseError(f"can't open the MariaDB database {config.db_name}: "
                                f"{exc}") from None
        store = Store("mariadb", conn)
    else:
        Path(config.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(config.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        store = Store("sqlite", conn)
    try:
        store.init_schema(allow_old)
    except Exception:
        store.close()
        raise
    return store


@contextmanager
def opened(config, allow_old: bool = False):
    """A store for one command, request or step of a task: committed at the end, rolled
    back on errors."""
    store = open_store(config, allow_old)
    try:
        yield store
        store.commit()
    except BaseException:
        store.rollback()
        raise
    finally:
        store.close()


class Store:
    def __init__(self, backend: str, conn):
        self.backend = backend
        self._conn = conn
        self.schema = SCHEMA_VERSION

    # --- plumbing ------------------------------------------------------------

    def execute(self, sql: str, params=()):
        if self.backend == "mariadb":
            cursor = self._conn.cursor()
            cursor.execute(sql.replace("?", "%s"), tuple(params) or None)
            return cursor
        return self._conn.execute(sql, tuple(params))

    def query(self, sql: str, params=()) -> list[dict]:
        cursor = self.execute(sql, params)
        try:
            return [dict(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def one(self, sql: str, params=()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def value(self, sql: str, params=()):
        row = self.one(sql, params)
        return next(iter(row.values())) if row else None

    def run(self, sql: str, params=()) -> int:
        """Run a statement that changes rows; returns the new row id for an insert."""
        cursor = self.execute(sql, params)
        try:
            return cursor.lastrowid
        finally:
            cursor.close()

    def insert(self, table: str, **values) -> int:
        columns = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        return self.run(f"INSERT INTO {table} ({columns}) VALUES ({marks})",
                        tuple(values.values()))

    def update(self, table: str, where: dict, **values) -> None:
        sets = ", ".join(f"{name} = ?" for name in values)
        conditions = " AND ".join(f"{name} = ?" for name in where)
        self.run(f"UPDATE {table} SET {sets} WHERE {conditions}",
                 (*values.values(), *where.values()))

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    def tables(self) -> set[str]:
        if self.backend == "mariadb":
            rows = self.query("SELECT table_name AS name FROM information_schema.tables "
                              "WHERE table_schema = DATABASE()")
        else:
            rows = self.query("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {row["name"] for row in rows}

    def create_tables(self) -> None:
        """Create the tables that don't exist yet."""
        for statement in _TABLES.format(**_DIALECTS[self.backend]).split(";"):
            if statement.strip():
                self.run(statement)

    def init_schema(self, allow_old: bool = False) -> None:
        tables = self.tables()
        if "cards" in tables and "songs" not in tables:
            raise DatabaseError(
                "this database was made by an early, unfinished version of this program and "
                "can't be used: delete it (and the cache folder next to it) and start again")
        if "meta" not in tables:  # a new database: meta is created last
            self.create_tables()
            self.run("INSERT INTO meta (name, value) VALUES ('schema_version', ?)",
                     (SCHEMA_VERSION,))
            self.commit()
        version = self.value("SELECT value FROM meta WHERE name = 'schema_version'")
        if version == OLD_SCHEMA_VERSION and allow_old:
            self.schema = version
            return
        if version == OLD_SCHEMA_VERSION:
            raise NeedsMigration(
                "this database was made by hitstar-extended 1. Back it up, then run "
                "'hitstar-extended migrate' once to bring it up to date: every printed "
                "card keeps working (see README, Updating from version 1)")
        if version != SCHEMA_VERSION:
            raise DatabaseError(f"database schema {version} is not supported "
                                f"(this version needs {SCHEMA_VERSION})")
        if not TABLE_NAMES <= tables:  # tables a later 2.x release added
            self.create_tables()

    # --- deck history ------------------------------------------------------------

    def log(self, deck_id: int, action: str, summary: str) -> None:
        self.insert("deck_logs", deck_id=deck_id, created_at=now(), action=action,
                    summary=summary)

    def logs(self, deck_id: int, limit: int = 50) -> list[dict]:
        return self.query("SELECT * FROM deck_logs WHERE deck_id = ? "
                          "ORDER BY log_id DESC LIMIT ?", (deck_id, limit))
