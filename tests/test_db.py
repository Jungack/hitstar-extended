"""The database: schema, names, the version-1 check, and both backends."""

import sqlite3

import pytest

from hitstar_extended import db, decks, settings
from hitstar_extended.errors import UserError
from tests.conftest import make_config


def test_schema_is_created_once_and_reopened(config):
    with db.opened(config) as store:
        decks.create_deck(store, config, "default")
        assert store.tables() >= db.TABLE_NAMES
    with db.opened(config) as store:
        assert decks.deck_named(store, "default")["name"] == "default"
        assert store.value("SELECT value FROM meta WHERE name = 'schema_version'") == "3"


def test_tables_a_later_release_adds_are_created(tmp_path):
    config = make_config(tmp_path)
    with db.opened(config) as store:
        store.run("DROP TABLE tag_cache")
    with db.opened(config) as store:
        assert "tag_cache" in store.tables()


def test_an_early_unfinished_database_is_refused(tmp_path):
    config = make_config(tmp_path)
    conn = sqlite3.connect(config.db_path)
    conn.execute("CREATE TABLE cards (card_id INTEGER PRIMARY KEY, audio_path TEXT)")
    conn.commit()
    conn.close()
    with pytest.raises(db.DatabaseError, match="delete it"):
        db.open_store(config)


def test_a_database_of_version_1_needs_migrate(tmp_path):
    config = make_config(tmp_path)
    conn = sqlite3.connect(config.db_path)
    conn.execute("CREATE TABLE songs (content_hash TEXT)")
    conn.execute("CREATE TABLE cards (card_id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO meta VALUES ('schema_version', '2')")
    conn.commit()
    conn.close()
    with pytest.raises(db.NeedsMigration, match="hitstar-extended migrate"):
        db.open_store(config)
    store = db.open_store(config, allow_old=True)
    assert store.schema == "2"
    store.close()


def test_changes_roll_back_when_a_command_fails(config):
    with pytest.raises(RuntimeError), db.opened(config) as store:
        decks.create_deck(store, config, "half-done")
        raise RuntimeError("boom")
    with db.opened(config) as store, pytest.raises(UserError):
        decks.deck_named(store, "half-done")


def test_long_paths_and_unicode_fit_every_backend(store):
    """MariaDB's index limits: paths are indexed by their SHA-256; text is utf8mb4."""
    long_path = "/music/" + "ü" * 600 + "/Céline 🎵 Straße.mp3"
    store.insert("songs", content_hash="f" * 64, path=long_path, path_key=db.path_key(long_path),
                 kind="mp3", artist="Céline 🎵", title="Straße", album=None, year=1999,
                 file_size=1, file_mtime_ns=2)
    store.insert("photos", path=long_path + ".jpg", path_key=db.path_key(long_path + ".jpg"),
                 year=None, year_source=None)
    row = store.one("SELECT * FROM songs WHERE path_key = ?", (db.path_key(long_path),))
    assert (row["path"], row["artist"]) == (long_path, "Céline 🎵")


@pytest.mark.parametrize("name", ["", "..", ".", "../x", "a/b", "a\\b", ".hidden", "x.",
                                  "a:b", "x*", "a?", "tab\tx", "new\nline", "x" * 101, "-x"])
def test_names_that_are_no_safe_folder_name_are_refused(name):
    with pytest.raises(UserError):
        db.check_name(name, "deck")


def test_names_may_have_spaces_accents_and_punctuation():
    for name in ("Les tubes de la famille Dupont", "Noël d'été (2026)", "Rock & Roll, vol. 2!",
                 "Ünal’s mix + more", "x" * 100, "東京"):
        assert db.check_name(name, "deck") == name
    assert db.check_name("Noe\u0308l", "deck") == "Noël"  # e and a separate ¨
    assert db.check_name("  padded  ", "deck") == "padded"


def test_saved_settings_survive_other_releases():
    saved = settings.Settings(rows=2, match="random").to_json()
    assert settings.from_json(saved) == settings.Settings(rows=2, match="random")
    assert settings.from_json('{"rows": 4, "colour": "red"}').rows == 4  # unknown: left out
    assert settings.from_json("") == settings.Settings()


@pytest.mark.parametrize("name, value, expected", [
    ("page", "letter", "Letter"), ("page", "GRID", "grid"), ("qr_error_correction", "h", "H"),
    ("rows", "2", 2), ("rows", 2.0, 2), ("margin_mm", "2.5", 2.5), ("match", " Year ", "year"),
])
def test_settings_from_text(name, value, expected):
    assert settings.convert(name, value) == expected


@pytest.mark.parametrize("name, value", [("rows", "2.5"), ("rows", True), ("rows", "x"),
                                         ("page", 3), ("size", "1")])
def test_settings_of_the_wrong_kind_are_refused(name, value):
    with pytest.raises(UserError):
        settings.convert(name, value)
