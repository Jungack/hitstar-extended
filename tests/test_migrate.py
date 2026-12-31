"""Bringing a database of hitstar-extended 1 up to date: every printed card keeps its
number, QR code, text and photo, and plays.

The old databases are written here with version 1's own table layout and the way it
saved versions (a copy of all the deck's cards, deleted ones included).
"""

import itertools
import sqlite3
from pathlib import Path

import pytest

from hitstar_extended import audio, db, decks, migrate, photos, server
from hitstar_extended.files import Library
from tests.conftest import make_config, use_mariadb

OLD_TABLES = """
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
DIALECTS = {
    "sqlite": {"id": "INTEGER PRIMARY KEY", "options": ""},
    "mariadb": {"id": "INT AUTO_INCREMENT PRIMARY KEY",
                "options": " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"},
}
KINDS = {".mp3": "mp3", ".flac": "flac", ".m4a": "m4a", ".ogg": "ogg"}

REGEN = "Grauwerk/Betonblumen/01. Regen über Köln.flac"
PLANES = "Hollow Pines/Static Season/01 Paper Planes Over Lisbon.mp3"
NEONS = "Café Électrique/Rue des Ondes/01 Les Néons de Minuit.m4a"
BOULEVARD = "Café Électrique/Rue des Ondes/03 Boulevard Binaire.ogg"
RADIO = "Neon Avenue/Midnight Signals (1985)/01 - Radio Heartbeat.mp3"
PHOTOS_IN_TEST_DATA = 10  # photo files in test-data/pictures (Thumbs.db is none)


class Version1:
    """A database as hitstar-extended 1 left it, written with its own tables."""

    def __init__(self, config):
        if config.db_backend == "mariadb":
            import pymysql
            from pymysql.cursors import DictCursor
            conn = pymysql.connect(unix_socket=config.db_socket, user=config.db_user,
                                   database=config.db_name, charset="utf8mb4",
                                   cursorclass=DictCursor)
        else:
            conn = sqlite3.connect(config.db_path)
            conn.row_factory = sqlite3.Row
        self.store = db.Store(config.db_backend, conn)
        self.music = Path(config.music_folders[0])
        for statement in OLD_TABLES.format(**DIALECTS[config.db_backend]).split(";"):
            if statement.strip():
                self.store.run(statement)
        self.store.run("INSERT INTO meta (name, value) VALUES ('schema_version', '2')")
        self.numbers = itertools.count(1)

    def deck(self, name, picture_folder=None) -> int:
        return self.store.insert("decks", name=name, picture_folder=picture_folder and
                                 str(picture_folder), created_at="2026-01-01T10:00:00+00:00")

    def card(self, deck_id, number, song, year, picture=None, artist=None, title=None,
             album=None) -> dict:
        """A card of the deck's draft for a song of the music folder (path inside it)."""
        kind = KINDS[Path(song).suffix]
        content_hash = audio.audio_hash(self.music / song, kind)
        if not self.store.one("SELECT 1 AS x FROM songs WHERE content_hash = ?",
                              (content_hash,)):
            self.store.insert("songs", content_hash=content_hash, path=song, kind=kind)
        token = f"OldCardToken{next(self.numbers):08d}"
        row = {"deck_id": deck_id, "card_number": number, "token": token,
               "content_hash": content_hash, "year": year,
               "artist": artist or song.split("/")[0], "title": title or Path(song).stem,
               "album": album, "picture": picture, "created_at": "2026-01-02T10:00:00+00:00",
               "deleted_at": None}
        self.store.insert("cards", **row)
        return row

    def change(self, deck_id, number, **values) -> None:
        self.store.update("cards", {"deck_id": deck_id, "card_number": number}, **values)

    def delete(self, deck_id, number) -> None:
        self.change(deck_id, number, deleted_at="2026-02-01T10:00:00+00:00")

    def commit(self, deck_id, label, name=None) -> int:
        """Version 1's commit: a copy of all the deck's cards, deleted ones too."""
        version_id = self.store.insert("versions", deck_id=deck_id, label=label, name=name,
                                       created_at=f"2026-03-0{label[1:]}T10:00:00+00:00")
        columns = "card_number, token, content_hash, year, artist, title, album, picture, " \
                  "deleted_at"
        self.store.run(f"INSERT INTO version_cards (version_id, {columns}) SELECT ?, "
                       f"{columns} FROM cards WHERE deck_id = ?", (version_id, deck_id))
        return version_id

    def close(self) -> None:
        self.store.commit()
        self.store.close()


@pytest.fixture(params=["sqlite", "mariadb"])
def old_config(request, tmp_path, library):
    """The config of a site that used version 1: its music folder and pictures folder."""
    config = make_config(tmp_path, library, music_folders=[library / "music"],
                         pictures_folder=library / "pictures", photo_match="random",
                         photo_year_fallback="any", photo_crop="center", page="grid",
                         rows=2, cols=2, card_w_cm=7.5, card_h_cm=5.0, margin_mm=0.0,
                         spacing_mm=0.0, corner_radius_mm=0.0)
    if request.param == "mariadb":
        use_mariadb(request, config)
    return config


@pytest.fixture
def sqlite_config(tmp_path, library):
    return make_config(tmp_path, library, music_folders=[library / "music"],
                       pictures_folder=library / "pictures")


def run(config, check_only=False):
    said = []
    result = migrate.migrate(config, check_only=check_only, say=said.append)
    return result, "\n".join(said)


def state(config, deck_name="Family"):
    with db.opened(config) as store:
        deck = decks.deck_named(store, deck_name)
        versions = decks.versions(store, deck["deck_id"])
        return {"deck": deck, "versions": versions,
                "cards": {decks.label(v): decks.card_rows(store, v["version_id"])
                          for v in versions},
                "photos": {decks.label(v): decks.photo_rows(store, v["version_id"])
                           for v in versions}}


def played(config, token):
    with db.opened(config) as store:
        return server.playable_card(store, token)


def test_every_printed_card_keeps_its_number_token_text_and_photo(old_config):
    old = Version1(old_config)
    deck = old.deck("Family")
    regen = old.card(deck, 1, REGEN, 1998, "1985/scan_1985_001.jpg", album="Betonblumen")
    planes = old.card(deck, 2, PLANES, 2007, "2000/IMG_2041.jpg")
    neons = old.card(deck, 3, NEONS, 1984)
    boulevard = old.card(deck, 4, BOULEVARD, 2012, "2012/beach.png")
    old.commit(deck, "v1")
    old.delete(deck, 4)
    old.change(deck, 1, year=1997, picture="2012/IMG_0001.jpg")
    old.commit(deck, "v2", "Noël 2025")
    old.close()

    result, said = run(old_config)
    assert result["done"]
    assert "v1: 4 card(s)" in said and "v2 (Noël 2025): 3 card(s)" in said
    if old_config.db_backend == "sqlite":
        assert result["backup"] == Path(f"{old_config.db_path}.before-2.0")
        assert result["backup"].is_file()

    now = state(old_config)
    assert [(v["number"], v["name"], v["status"]) for v in now["versions"]] == \
        [(1, None, "committed"), (2, "Noël 2025", "committed")]  # no draft: v2 is the latest
    pictures = Path(old_config.pictures_folder)
    v1 = {c["card_number"]: c for c in now["cards"]["v1"]}
    v2 = {c["card_number"]: c for c in now["cards"]["v2"]}
    assert sorted(v1) == [1, 2, 3, 4] and sorted(v2) == [1, 2, 3]
    for card in (regen, planes, neons, boulevard):
        assert v1[card["card_number"]]["token"] == card["token"]
        assert v1[card["card_number"]]["content_hash"] == card["content_hash"]
    assert (v1[1]["year"], v1[1]["artist"], v1[1]["title"], v1[1]["album"]) == \
        (1998, "Grauwerk", "01. Regen über Köln", "Betonblumen")  # the text as printed
    assert v1[1]["photo_path"] == str(pictures / "1985/scan_1985_001.jpg")
    assert (v2[1]["year"], v2[1]["photo_path"]) == (1997, str(pictures / "2012/IMG_0001.jpg"))
    assert v1[3]["photo_path"] is None and not any(c["pinned"] for c in v1.values())
    assert v1[1]["song_path"] == str(Path(old_config.music_folders[0]) / REGEN)
    # Every version may use every photo of the pictures folder.
    assert len(now["photos"]["v1"]) == len(now["photos"]["v2"]) == PHOTOS_IN_TEST_DATA
    with db.opened(old_config) as store:
        settings = decks.version(store, now["versions"][0]["version_id"])["settings"]
        assert (settings.match, settings.year_fallback, settings.page, settings.rows,
                settings.card_w_cm) == ("random", "any", "grid", 2, 7.5)
        assert "migrate" in [log["action"] for log in store.logs(now["deck"]["deck_id"])]
        song = store.one("SELECT * FROM songs WHERE content_hash = ?", (regen["content_hash"],))
        assert song["path"] == str(Path(old_config.music_folders[0]) / REGEN)
        assert (song["title"], song["year"]) == ("Regen über Köln", 1994)  # from the file
        assert {"skipped", "songs_v2old"}.isdisjoint(store.tables())

    # The removed card still plays as v1 printed it; the others show v2's text.
    assert played(old_config, boulevard["token"])["year"] == 2012
    assert (played(old_config, regen["token"])["year"],
            played(old_config, regen["token"])["photo"]) == \
        (1997, str(pictures / "2012/IMG_0001.jpg"))

    again, said = run(old_config)
    assert not again["done"] and "up to date" in said


def test_a_draft_with_cards_no_version_has_is_committed_so_they_keep_playing(sqlite_config):
    old = Version1(sqlite_config)
    deck = old.deck("Family")
    old.card(deck, 1, REGEN, 2003)
    old.card(deck, 2, PLANES, 2007)
    old.commit(deck, "v1")
    added = old.card(deck, 3, RADIO, 1985, "1985/scan_1985_002.jpg")  # 'batch' printed it
    old.close()

    _, said = run(sqlite_config)
    assert "committed: they keep playing" in said
    now = state(sqlite_config)
    assert [(v["number"], v["status"]) for v in now["versions"]] == \
        [(1, "committed"), (2, "committed")]
    assert [c["card_number"] for c in now["cards"]["v2"]] == [1, 2, 3]
    assert played(sqlite_config, added["token"])["title"] == "01 - Radio Heartbeat"


def test_a_changed_draft_becomes_the_draft(sqlite_config):
    old = Version1(sqlite_config)
    deck = old.deck("Family")
    old.card(deck, 1, REGEN, 2003, "1985/scan_1985_001.jpg")
    old.card(deck, 2, PLANES, 2007)
    gone = old.card(deck, 3, NEONS, 1984)
    old.commit(deck, "v1")
    old.change(deck, 1, picture="2000/PARTY.JPG")
    old.delete(deck, 3)
    old.close()

    _, said = run(sqlite_config)
    assert "with changes to look at and commit" in said
    now = state(sqlite_config)
    assert [(v["number"], v["status"]) for v in now["versions"]] == \
        [(1, "committed"), (None, "draft")]
    draft = {c["card_number"]: c for c in now["cards"]["draft"]}
    assert sorted(draft) == [1, 2]
    assert draft[1]["photo_path"].endswith("2000/PARTY.JPG")
    assert played(sqlite_config, gone["token"]) is not None  # v1 has it
    with db.opened(sqlite_config) as store:  # the draft compares with v1 as usual
        report = decks.compare(store, decks.draft(store, now["deck"]["deck_id"]))
        assert len(report["removed"]) == 1
        assert sorted(report["status"].values()) == ["changed", "same"]


def test_decks_with_their_own_pictures_folder_and_shared_songs(sqlite_config):
    pictures_2012 = Path(sqlite_config.pictures_folder) / "2012"
    old = Version1(sqlite_config)
    family = old.deck("Family")
    party = old.deck("Party", pictures_2012)
    old.card(family, 1, REGEN, 2003, "1985/scan_1985_001.jpg")
    shared = old.card(party, 1, REGEN, 2003, "beach.png")
    old.card(party, 2, PLANES, 2007, "IMG_0002.jpg")
    old.commit(family, "v1")
    old.commit(party, "v1")
    empty = old.deck("Empty")
    old.close()
    assert empty

    run(sqlite_config)
    party_now = state(sqlite_config, "Party")
    cards = {c["card_number"]: c for c in party_now["cards"]["v1"]}
    assert cards[1]["photo_path"] == str(pictures_2012 / "beach.png")
    assert cards[1]["token"] == shared["token"]
    assert len(party_now["photos"]["v1"]) == 3  # the photos of its own folder
    assert len(state(sqlite_config)["photos"]["v1"]) == PHOTOS_IN_TEST_DATA
    empty_now = state(sqlite_config, "Empty")
    assert [(v["status"], len(empty_now["cards"]["draft"])) for v in empty_now["versions"]] \
        == [("draft", 0)]
    with db.opened(sqlite_config) as store:
        assert store.value("SELECT COUNT(*) AS n FROM songs") == 2  # decks share songs


def test_the_photos_can_move_after_the_migration(sqlite_config, library):
    pictures = Path(sqlite_config.pictures_folder)
    old = Version1(sqlite_config)
    family = old.deck("Family")
    party = old.deck("Party", pictures / "2012")
    regen = old.card(family, 1, REGEN, 2003, "1985/scan_1985_001.jpg")
    planes = old.card(party, 1, PLANES, 2007, "IMG_0002.jpg")
    old.commit(family, "v1")
    old.commit(party, "v1")
    old.close()
    run(sqlite_config)
    moved = library / "shared/Anna/pictures"
    moved.parent.mkdir(parents=True)
    pictures.rename(moved)
    with db.opened(sqlite_config) as store:
        gone = photos.gone(store)
    assert len(gone) == PHOTOS_IN_TEST_DATA and all(row["content_hash"] for row in gone)
    found = photos.relink(sqlite_config, Library(sqlite_config.library_folders), [library],
                          gone)
    assert len(found) == PHOTOS_IN_TEST_DATA
    assert played(sqlite_config, regen["token"])["photo"] == \
        str(moved / "1985/scan_1985_001.jpg")
    assert played(sqlite_config, planes["token"])["photo"] == str(moved / "2012/IMG_0002.jpg")


def test_picture_excludes_of_version_1_still_count(tmp_path, library):
    config = make_config(tmp_path, library, music_folders=[library / "music"],
                         pictures_folder=library / "pictures",
                         picture_excludes=["Screenshot*", "/*/1985/*"])
    old = Version1(config)
    deck = old.deck("Family")
    old.card(deck, 1, REGEN, 2003, "1985/scan_1985_001.jpg")  # excluded, but on a card
    old.commit(deck, "v1")
    old.close()
    run(config)
    paths = [p["path"] for p in state(config)["photos"]["v1"]]
    assert len(paths) == PHOTOS_IN_TEST_DATA - 2  # 2 of 1985 and the screenshot are out,
    assert any(p.endswith("scan_1985_001.jpg") for p in paths)  # the card's photo is in


def test_missing_files_are_listed_and_the_cards_keep_their_text(sqlite_config):
    old = Version1(sqlite_config)
    deck = old.deck("Family")
    regen = old.card(deck, 1, REGEN, 1999, "1985/gone.jpg", artist="Grauwerk",
                     title="Regen über Köln")
    old.card(deck, 2, PLANES, 2007)
    old.commit(deck, "v1")
    old.store.insert("songs", content_hash="f" * 32, path="/gone/Old Music/song.mp3",
                     kind="mp3")  # a song no card has: its file doesn't matter
    old.close()
    (Path(sqlite_config.music_folders[0]) / REGEN).unlink()

    result, said = run(sqlite_config)
    assert "Song files not found (their cards can't play until" in said
    assert "Photo files not found" in said and "1985/gone.jpg" in said
    assert result["missing_songs"] == [str(Path(sqlite_config.music_folders[0]) / REGEN)]
    with db.opened(sqlite_config) as store:
        song = store.one("SELECT * FROM songs WHERE content_hash = ?", (regen["content_hash"],))
        assert (song["title"], song["year"], song["file_size"]) == ("Regen über Köln", 1999,
                                                                    None)
    assert played(sqlite_config, regen["token"])["year"] == 1999


def test_check_changes_nothing(sqlite_config, tmp_path):
    old = Version1(sqlite_config)
    old.card(old.deck("Family"), 1, REGEN, 2003)
    old.close()
    result, said = run(sqlite_config, check_only=True)
    assert not result["done"] and "Nothing changed (--check)." in said
    assert "Deck 'Family'" in said
    assert not list(tmp_path.glob("cards.db.before-2.0*"))
    with pytest.raises(db.NeedsMigration, match="hitstar-extended migrate"):
        db.open_store(sqlite_config)


def test_relative_song_paths_need_the_music_folders(sqlite_config, tmp_path):
    old = Version1(sqlite_config)
    old.card(old.deck("Family"), 1, REGEN, 2003)
    old.close()
    sqlite_config.music_folders = []
    with pytest.raises(migrate.MigrationError, match="Put back the music_folders setting"):
        run(sqlite_config)
    assert not list(tmp_path.glob("cards.db.before-2.0*"))
    with pytest.raises(db.NeedsMigration):
        db.open_store(sqlite_config)


def test_backups_never_overwrite_each_other(sqlite_config):
    first = migrate.backup_path(sqlite_config)
    first.write_text("older copy")
    assert migrate.backup_path(sqlite_config) == Path(f"{sqlite_config.db_path}.before-2.0-2")


def test_a_new_database_is_up_to_date(sqlite_config):
    result, said = run(sqlite_config)
    assert not result["done"] and "up to date already" in said


def test_a_migration_that_fails_half_way_changes_nothing(old_config, monkeypatch):
    old = Version1(old_config)
    deck = old.deck("Family")
    card = old.card(deck, 1, REGEN, 2003, "1985/scan_1985_001.jpg")
    old.commit(deck, "v1")
    old.close()

    def broken(self, *args):
        raise RuntimeError("the power went off")

    with monkeypatch.context() as patch:
        patch.setattr(db.Store, "log", broken)
        with pytest.raises(RuntimeError, match="power"):
            run(old_config)
    with pytest.raises(db.NeedsMigration):  # still version 1's database
        db.open_store(old_config)
    result, _ = run(old_config)  # MariaDB first puts the old tables back
    assert result["done"]
    assert [c["token"] for c in state(old_config)["cards"]["v1"]] == [card["token"]]


def test_a_mariadb_migration_stopped_while_dropping_the_old_tables_is_finished(
        old_config, monkeypatch):
    if old_config.db_backend != "mariadb":
        pytest.skip("on SQLite a migration is one transaction")
    old = Version1(old_config)
    deck = old.deck("Family")
    card = old.card(deck, 1, REGEN, 2003)
    old.commit(deck, "v1")
    old.close()
    real_run = db.Store.run
    drops = []

    def stop_after_first_drop(self, sql, params=()):
        if sql.startswith("DROP TABLE") and sql.endswith(migrate._PARKED):
            if drops:
                raise RuntimeError("the power went off")
            drops.append(sql)
        return real_run(self, sql, params)

    with monkeypatch.context() as patch:
        patch.setattr(db.Store, "run", stop_after_first_drop)
        with pytest.raises(RuntimeError, match="power"):
            run(old_config)
    result, said = run(old_config)
    assert not result["done"] and "up to date" in said
    with db.opened(old_config) as store:
        assert not [t for t in store.tables() if t.endswith(migrate._PARKED)]
    assert [c["token"] for c in state(old_config)["cards"]["v1"]] == [card["token"]]
