"""The database shared by the card builder and the player server.

SQLite (a file, the default) and MariaDB (through PyMySQL) use the same tables
and queries. Rows come back as plain dicts.

Tables:
    songs          one row per song (audio hash): its format and its file's path inside a
                   music folder (Artist/Album/song.m4a), or the full path outside them
    decks          named card collections; picture_folder NULL means config pictures_folder
    cards          a deck's draft: the cards as they are now (deleted ones keep their row)
    versions       committed snapshots of a deck's draft (v1, v2 ... or a custom name)
    version_cards  the cards of each version, exactly as they were committed
    hash_cache     audio hashes by file path, size and modification time
    skipped        files the last scan could not use, with the reason
    deck_logs      what happened to each deck
"""

import hashlib
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA_VERSION = "2"

_TABLES = """
CREATE TABLE IF NOT EXISTS songs (
    content_hash CHAR(64) NOT NULL PRIMARY KEY,
    path TEXT NOT NULL,
    kind VARCHAR(8) NOT NULL
){options};
CREATE TABLE IF NOT EXISTS decks (
    deck_id {id},
    name VARCHAR(100) NOT NULL UNIQUE,
    picture_folder TEXT,
    created_at VARCHAR(32) NOT NULL
){options};
CREATE TABLE IF NOT EXISTS cards (
    card_id {id},
    deck_id INT NOT NULL,
    card_number INT NOT NULL,
    token VARCHAR(64) NOT NULL UNIQUE,
    content_hash CHAR(64) NOT NULL,
    year INT NOT NULL,
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    album TEXT,
    picture TEXT,
    created_at VARCHAR(32) NOT NULL,
    deleted_at VARCHAR(32),
    UNIQUE (deck_id, card_number),
    UNIQUE (deck_id, content_hash)
){options};
CREATE TABLE IF NOT EXISTS versions (
    version_id {id},
    deck_id INT NOT NULL,
    label VARCHAR(100) NOT NULL,
    name VARCHAR(100),
    created_at VARCHAR(32) NOT NULL,
    UNIQUE (deck_id, label)
){options};
CREATE TABLE IF NOT EXISTS version_cards (
    version_id INT NOT NULL,
    card_number INT NOT NULL,
    token VARCHAR(64) NOT NULL,
    content_hash CHAR(64) NOT NULL,
    year INT NOT NULL,
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    album TEXT,
    picture TEXT,
    deleted_at VARCHAR(32),
    PRIMARY KEY (version_id, card_number)
){options};
CREATE INDEX IF NOT EXISTS version_cards_token ON version_cards (token);
CREATE TABLE IF NOT EXISTS hash_cache (
    path_key CHAR(64) NOT NULL PRIMARY KEY,
    size BIGINT NOT NULL,
    mtime_ns BIGINT NOT NULL,
    kind VARCHAR(8) NOT NULL,
    content_hash CHAR(64) NOT NULL
){options};
CREATE TABLE IF NOT EXISTS skipped (
    path_key CHAR(64) NOT NULL PRIMARY KEY,
    path TEXT NOT NULL,
    reason TEXT NOT NULL
){options};
CREATE TABLE IF NOT EXISTS deck_logs (
    log_id {id},
    deck_id INT NOT NULL,
    created_at VARCHAR(32) NOT NULL,
    action VARCHAR(32) NOT NULL,
    summary TEXT NOT NULL
){options};
CREATE TABLE IF NOT EXISTS meta (
    name VARCHAR(32) NOT NULL PRIMARY KEY,
    value VARCHAR(255) NOT NULL
){options};
"""

_DIALECTS = {
    "sqlite": {"id": "INTEGER PRIMARY KEY", "options": ""},
    "mariadb": {"id": "INT AUTO_INCREMENT PRIMARY KEY",
                "options": " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"},
}

# Columns a card row carries into a version snapshot and back.
_CARD_COLUMNS = "card_number, token, content_hash, year, artist, title, album, picture, deleted_at"

# Names of decks and versions become folder names under output/: letters and digits of
# any alphabet, spaces and this punctuation, but no / or \ and nothing that can't be in
# a file name on Windows or macOS.
NAME_PUNCTUATION = " ._-'’&(),!+"
NAME_MAX = 100
AUTO_LABEL_RE = re.compile(r"v\d+")
# Version names that would mean another folder: the draft's, the automatic labels' and
# those of the other print runs.
RESERVED_VERSION_NAMES = ("draft", "batch", "reprint", "test-sheet")


class DatabaseError(RuntimeError):
    pass


class InvalidName(ValueError):
    """A deck or version name that can't be used."""


def check_name(name: str, what: str) -> str:
    """A deck or version name, as it is saved: it names a folder, so it has letters,
    digits, spaces and a little punctuation, starts with a letter or digit and doesn't
    end with a space or '.'. Accents count as one letter (é typed as e and ´ too)."""
    name = unicodedata.normalize("NFC", name or "")
    if (not name or len(name) > NAME_MAX or not name[0].isalnum() or name[-1] in ". "
            or any(not (char.isalnum() or char in NAME_PUNCTUATION) for char in name)):
        raise InvalidName(f"{what} name {name!r} is not allowed: use up to {NAME_MAX} letters, "
                          f"digits, spaces and {' '.join(NAME_PUNCTUATION.strip())}, starting "
                          f"with a letter or digit and not ending with a space or '.'")
    return name


def path_key(path) -> str:
    """Fixed-length key for a file path: paths can be longer than an index allows."""
    return hashlib.sha256(str(path).encode("utf-8", "surrogateescape")).hexdigest()


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def open_store(config) -> "Store":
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
        store.init_schema()
    except Exception:
        store.close()
        raise
    return store


@contextmanager
def opened(config):
    """A store for one command or request: committed at the end, rolled back on errors."""
    store = open_store(config)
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

    def run(self, sql: str, params=()) -> int:
        """Run a statement that changes rows; returns the new row id for an insert."""
        cursor = self.execute(sql, params)
        try:
            return cursor.lastrowid
        finally:
            cursor.close()

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    def init_schema(self) -> None:
        tables = {row["name"] for row in self._table_names()}
        if "cards" in tables and "songs" not in tables:
            raise DatabaseError(
                "this database was made by an early, unfinished version of this program and "
                "can't be used: delete it (and the cache folder next to it) and scan again")
        if "meta" not in tables:  # new database: meta is created last
            for statement in _TABLES.format(**_DIALECTS[self.backend]).split(";"):
                if statement.strip():
                    self.run(statement)
            self.run("INSERT INTO meta (name, value) VALUES ('schema_version', ?)",
                     (SCHEMA_VERSION,))
            self.commit()
        row = self.one("SELECT value FROM meta WHERE name = 'schema_version'")
        if row is None or row["value"] != SCHEMA_VERSION:
            raise DatabaseError(f"database schema {row and row['value']} is not supported "
                                f"(this version needs {SCHEMA_VERSION})")

    def _table_names(self) -> list[dict]:
        if self.backend == "mariadb":
            return self.query("SELECT table_name AS name FROM information_schema.tables "
                              "WHERE table_schema = DATABASE()")
        return self.query("SELECT name FROM sqlite_master WHERE type = 'table'")

    # --- songs and the hash cache ----------------------------------------------

    def song(self, content_hash: str) -> dict | None:
        return self.one("SELECT * FROM songs WHERE content_hash = ?", (content_hash,))

    def save_song(self, content_hash: str, path, kind: str) -> None:
        self.run("REPLACE INTO songs (content_hash, path, kind) VALUES (?, ?, ?)",
                 (content_hash, str(path), kind))

    def cached_hash(self, path, size: int, mtime_ns: int) -> dict | None:
        return self.one("SELECT kind, content_hash FROM hash_cache "
                        "WHERE path_key = ? AND size = ? AND mtime_ns = ?",
                        (path_key(path), size, mtime_ns))

    def save_hash(self, path, size: int, mtime_ns: int, kind: str, content_hash: str) -> None:
        self.run("REPLACE INTO hash_cache (path_key, size, mtime_ns, kind, content_hash) "
                 "VALUES (?, ?, ?, ?, ?)", (path_key(path), size, mtime_ns, kind, content_hash))

    def replace_skipped(self, skipped: list[tuple[str, str]]) -> None:
        self.run("DELETE FROM skipped")
        for path, reason in skipped:
            self.run("REPLACE INTO skipped (path_key, path, reason) VALUES (?, ?, ?)",
                     (path_key(path), str(path), reason))

    def skipped(self) -> list[dict]:
        return sorted(self.query("SELECT path, reason FROM skipped"), key=lambda r: r["path"])

    # --- decks -----------------------------------------------------------------

    def deck(self, name: str) -> dict | None:
        return self.one("SELECT * FROM decks WHERE name = ?", (name,))

    def create_deck(self, name: str, picture_folder=None) -> dict:
        name = check_name(name, "deck")
        self.run("INSERT INTO decks (name, picture_folder, created_at) VALUES (?, ?, ?)",
                 (name, str(picture_folder) if picture_folder else None, now()))
        return self.deck(name)

    def decks(self) -> list[dict]:
        """Every deck with its draft and version counts."""
        return self.query(
            "SELECT d.*, "
            "(SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.deck_id "
            " AND c.deleted_at IS NULL) AS active, "
            "(SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.deck_id "
            " AND c.deleted_at IS NOT NULL) AS deleted, "
            "(SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.deck_id "
            " AND c.deleted_at IS NULL AND c.picture IS NOT NULL) AS with_picture, "
            "(SELECT COUNT(*) FROM versions v WHERE v.deck_id = d.deck_id) AS versions "
            "FROM decks d ORDER BY d.name")

    def rename_deck(self, deck_id: int, new_name: str) -> str:
        """Only the name changes: cards, QR codes and versions stay as they are."""
        new_name = check_name(new_name, "deck")
        self.run("UPDATE decks SET name = ? WHERE deck_id = ?", (new_name, deck_id))
        return new_name

    def set_picture_folder(self, deck_id: int, folder=None) -> None:
        """None: the deck takes its pictures from the config's pictures_folder."""
        self.run("UPDATE decks SET picture_folder = ? WHERE deck_id = ?",
                 (str(folder) if folder else None, deck_id))

    def delete_deck(self, deck_id: int) -> None:
        self.run("DELETE FROM version_cards WHERE version_id IN "
                 "(SELECT version_id FROM versions WHERE deck_id = ?)", (deck_id,))
        for table in ("versions", "cards", "deck_logs", "decks"):
            self.run(f"DELETE FROM {table} WHERE deck_id = ?", (deck_id,))

    def log(self, deck_id: int, action: str, summary: str) -> None:
        self.run("INSERT INTO deck_logs (deck_id, created_at, action, summary) "
                 "VALUES (?, ?, ?, ?)", (deck_id, now(), action, summary))

    def logs(self, deck_id: int, limit: int) -> list[dict]:
        return self.query("SELECT * FROM deck_logs WHERE deck_id = ? "
                          "ORDER BY log_id DESC LIMIT ?", (deck_id, limit))

    # --- cards in a deck's draft -------------------------------------------------

    def cards(self, deck_id: int, deleted: bool = False) -> list[dict]:
        """The deck's active cards (or with deleted=True its deleted ones), by number."""
        condition = "IS NOT NULL" if deleted else "IS NULL"
        return self.query(f"SELECT * FROM cards WHERE deck_id = ? AND deleted_at {condition} "
                          f"ORDER BY card_number", (deck_id,))

    def card(self, deck_id: int, number: int) -> dict | None:
        return self.one("SELECT * FROM cards WHERE deck_id = ? AND card_number = ?",
                        (deck_id, number))

    def card_for_song(self, deck_id: int, content_hash: str) -> dict | None:
        return self.one("SELECT * FROM cards WHERE deck_id = ? AND content_hash = ?",
                        (deck_id, content_hash))

    def cards_with_tags(self, deck_id: int, artist: str, title: str) -> list[dict]:
        return self.query("SELECT * FROM cards WHERE deck_id = ? AND artist = ? AND title = ?",
                          (deck_id, artist, title))

    def next_card_number(self, deck_id: int) -> int:
        return self.one("SELECT COALESCE(MAX(card_number), 0) + 1 AS n FROM cards "
                        "WHERE deck_id = ?", (deck_id,))["n"]

    def add_card(self, deck_id: int, number: int, token: str, content_hash: str, year: int,
                 artist: str, title: str, album: str | None = None,
                 picture: str | None = None) -> dict:
        card_id = self.run(
            "INSERT INTO cards (deck_id, card_number, token, content_hash, year, artist, title, "
            "album, picture, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (deck_id, number, token, content_hash, year, artist, title, album, picture, now()))
        return self.one("SELECT * FROM cards WHERE card_id = ?", (card_id,))

    def set_picture(self, card_id: int, picture: str | None) -> None:
        self.run("UPDATE cards SET picture = ? WHERE card_id = ?", (picture, card_id))

    def set_deleted(self, card_id: int, deleted: bool) -> None:
        self.run("UPDATE cards SET deleted_at = ? WHERE card_id = ?",
                 (now() if deleted else None, card_id))

    # --- versions ----------------------------------------------------------------

    def versions(self, deck_id: int) -> list[dict]:
        return self.query(
            "SELECT v.*, "
            "(SELECT COUNT(*) FROM version_cards c WHERE c.version_id = v.version_id "
            " AND c.deleted_at IS NULL) AS active, "
            "(SELECT COUNT(*) FROM version_cards c WHERE c.version_id = v.version_id "
            " AND c.deleted_at IS NOT NULL) AS deleted, "
            "(SELECT COUNT(*) FROM version_cards c WHERE c.version_id = v.version_id "
            " AND c.deleted_at IS NULL AND c.picture IS NOT NULL) AS with_picture "
            "FROM versions v WHERE v.deck_id = ? ORDER BY v.version_id", (deck_id,))

    def version(self, deck_id: int, ref: str) -> dict | None:
        """A version by its label (v1) or its custom name."""
        return self.one("SELECT * FROM versions WHERE deck_id = ? AND (label = ? OR name = ?)",
                        (deck_id, ref, ref))

    def commit_version(self, deck_id: int, name: str | None = None) -> dict:
        """Freeze the deck's draft as the next version v<N>, optionally with a name."""
        labels = {row["label"] for row in self.query(
            "SELECT label FROM versions WHERE deck_id = ?", (deck_id,))}
        label = f"v{len(labels) + 1}"
        while label in labels:
            label = f"v{int(label[1:]) + 1}"
        if name is not None:
            name = self._check_version_name(deck_id, name)
        version_id = self.run("INSERT INTO versions (deck_id, label, name, created_at) "
                              "VALUES (?, ?, ?, ?)", (deck_id, label, name, now()))
        self.run(f"INSERT INTO version_cards (version_id, {_CARD_COLUMNS}) "
                 f"SELECT ?, {_CARD_COLUMNS} FROM cards WHERE deck_id = ?",
                 (version_id, deck_id))
        return self.one("SELECT * FROM versions WHERE version_id = ?", (version_id,))

    def rename_version(self, deck_id: int, version_id: int, name: str | None) -> str | None:
        """Give a version another name, or None for only its label (v1, v2 ...)."""
        if name is not None:
            name = self._check_version_name(deck_id, name, version_id)
        self.run("UPDATE versions SET name = ? WHERE version_id = ?", (name, version_id))
        return name

    def _check_version_name(self, deck_id: int, name: str, version_id: int | None = None) -> str:
        name = check_name(name, "version")
        folded = name.casefold()  # Windows and macOS see Draft and draft as one folder
        if folded in RESERVED_VERSION_NAMES or AUTO_LABEL_RE.fullmatch(folded):
            raise InvalidName(f"version name {name!r} is reserved: v1, v2 ... are the names the "
                              f"builder gives, and {', '.join(RESERVED_VERSION_NAMES)} are "
                              f"folders of other print runs")
        other = self.version(deck_id, name)
        if other is not None and other["version_id"] != version_id:
            raise InvalidName(f"deck already has a version named {name!r}")
        return name

    def version_cards(self, version_id: int, deleted: bool = False) -> list[dict]:
        condition = "IS NOT NULL" if deleted else "IS NULL"
        return self.query(f"SELECT * FROM version_cards WHERE version_id = ? "
                          f"AND deleted_at {condition} ORDER BY card_number", (version_id,))

    def rewind(self, deck_id: int, version_id: int) -> None:
        """Replace the deck's draft by the cards of one of its versions."""
        self.run("DELETE FROM cards WHERE deck_id = ?", (deck_id,))
        self.run(f"INSERT INTO cards (deck_id, created_at, {_CARD_COLUMNS}) "
                 f"SELECT ?, ?, {_CARD_COLUMNS} FROM version_cards WHERE version_id = ?",
                 (deck_id, now(), version_id))

    # --- the player ----------------------------------------------------------------

    def playable_card(self, token: str) -> dict | None:
        """The card behind a QR code, with its song file and deck picture folder.

        A card plays while it is active in its deck's draft or in any committed
        version: printed versions keep working after the draft moves on.
        """
        card = self.one(
            "SELECT c.*, d.picture_folder FROM cards c JOIN decks d ON d.deck_id = c.deck_id "
            "WHERE c.token = ? AND c.deleted_at IS NULL", (token,))
        if card is None:
            card = self.one(
                "SELECT c.*, d.picture_folder FROM version_cards c "
                "JOIN versions v ON v.version_id = c.version_id "
                "JOIN decks d ON d.deck_id = v.deck_id "
                "WHERE c.token = ? AND c.deleted_at IS NULL "
                "ORDER BY c.version_id DESC LIMIT 1", (token,))
        if card is None:
            return None
        song = self.song(card["content_hash"])
        return {**card, "path": song["path"], "kind": song["kind"]} if song else None

    # --- pictures --------------------------------------------------------------

    def picture_use(self, deck_id: int) -> dict[str, int]:
        """How many active cards of the deck show each picture."""
        rows = self.query("SELECT picture, COUNT(*) AS n FROM cards WHERE deck_id = ? "
                          "AND deleted_at IS NULL AND picture IS NOT NULL GROUP BY picture",
                          (deck_id,))
        return {row["picture"]: row["n"] for row in rows}
