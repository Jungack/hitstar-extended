import sqlite3

import pytest

from hitstar_extended import db
from tests.conftest import make_config


def add(store, deck, number, song="a", **fields):
    values = {"token": f"tok-{deck['name']}-{number}", "content_hash": song * 64,
              "year": 2000, "artist": "Artist", "title": f"Song {number}"}
    values.update(fields)
    return store.add_card(deck["deck_id"], number, **values)


def test_schema_is_created_once_and_reopened(config):
    with db.opened(config) as store:
        store.create_deck("default")
    with db.opened(config) as store:
        assert store.deck("default")["picture_folder"] is None


def test_database_of_the_old_version_is_refused(tmp_path):
    config = make_config(tmp_path)
    conn = sqlite3.connect(config.db_path)
    conn.execute("CREATE TABLE cards (card_id INTEGER PRIMARY KEY, audio_path TEXT)")
    conn.commit()
    conn.close()
    with pytest.raises(db.DatabaseError, match="delete it"):
        db.open_store(config)


def test_changes_roll_back_when_a_command_fails(config):
    with pytest.raises(RuntimeError), db.opened(config) as store:
        store.create_deck("half-done")
        raise RuntimeError("boom")
    with db.opened(config) as store:
        assert store.deck("half-done") is None


def test_long_paths_and_unicode_fit_every_backend(store):
    """Lead 1: MariaDB index limits; utf8mb4 text."""
    long_path = "/music/" + "ü" * 600 + "/song.mp3"
    store.save_hash(long_path, 1, 2, "mp3", "f" * 64)
    assert store.cached_hash(long_path, 1, 2) == {"kind": "mp3", "content_hash": "f" * 64}
    assert store.cached_hash(long_path, 1, 3) is None
    store.replace_skipped([(long_path, "missing year tag")])
    assert store.skipped() == [{"path": long_path, "reason": "missing year tag"}]
    store.save_song("f" * 64, long_path, "mp3")
    store.save_song("f" * 64, long_path + "x", "mp3")  # replaces
    assert store.song("f" * 64)["path"] == long_path + "x"
    deck = store.create_deck("default")
    card = add(store, deck, 1, artist="Céline 🎵", title="Straße")
    assert (card["artist"], card["title"]) == ("Céline 🎵", "Straße")


@pytest.mark.parametrize("name", ["", "..", ".", "../x", "a/b", "a\\b", ".hidden", "x.",
                                  " lead", "trail ", "a:b", "x*", "a?", "tab\tx", "new\nline",
                                  "x" * 101, "-x"])
def test_deck_names_that_are_no_safe_folder_name_are_refused(store, name):
    """Lead 7: names become folders under output/."""
    with pytest.raises(ValueError):
        store.create_deck(name)
    store.create_deck("ok")
    with pytest.raises(ValueError):
        store.rename_deck(store.deck("ok")["deck_id"], name)


def test_deck_names_may_have_spaces_accents_and_punctuation(store):
    for name in ("Les tubes de la famille Dupont", "Noël d'été (2026)", "Rock & Roll, vol. 2!",
                 "Ünal’s mix + more", "x" * 100, "東京"):
        assert store.create_deck(name)["name"] == name
    deck = store.create_deck("Noe\u0308l")  # e and a separate ¨, as some keyboards type it
    assert deck["name"] == "Noël" and store.deck("Noël")["deck_id"] == deck["deck_id"]
    assert store.rename_deck(deck["deck_id"], "Fe\u0302te") == "Fête"


def test_versions_get_labels_and_names_that_never_collide(store):
    """Lead 5: names like v3 or draft would collide with labels and the draft folder."""
    deck = store.create_deck("party")
    add(store, deck, 1)
    v1 = store.commit_version(deck["deck_id"], "summer")
    assert (v1["label"], v1["name"]) == ("v1", "summer")
    for bad in ("draft", "v2", "v1", "v99", "summer", "../x"):
        with pytest.raises(ValueError):
            store.commit_version(deck["deck_id"], bad)
    v2 = store.commit_version(deck["deck_id"])
    assert v2["label"] == "v2"
    assert store.version(deck["deck_id"], "summer")["version_id"] == v1["version_id"]
    assert store.version(deck["deck_id"], "v2")["version_id"] == v2["version_id"]
    assert store.version(deck["deck_id"], "v3") is None
    assert [v["active"] for v in store.versions(deck["deck_id"])] == [1, 1]


def test_reserved_version_names_are_refused_in_any_case(store):
    """Each would share a folder with another print run (on Windows and macOS also as
    Draft or V2)."""
    deck = store.create_deck("party")
    add(store, deck, 1)
    for bad in ("batch", "reprint", "test-sheet", "Draft", "V3", "TEST-SHEET"):
        with pytest.raises(db.InvalidName, match="reserved"):
            store.commit_version(deck["deck_id"], bad)
    assert store.versions(deck["deck_id"]) == []


def test_versions_can_be_renamed_and_lose_their_name(store):
    deck = store.create_deck("party")
    add(store, deck, 1)
    v1 = store.commit_version(deck["deck_id"], "summer")
    v2 = store.commit_version(deck["deck_id"])
    assert store.rename_version(deck["deck_id"], v2["version_id"], "Noël 2026") == "Noël 2026"
    assert store.version(deck["deck_id"], "Noël 2026")["label"] == "v2"
    for bad in ("summer", "v1", "draft", "batch", "a/b"):  # summer: v1's name
        with pytest.raises(db.InvalidName):
            store.rename_version(deck["deck_id"], v2["version_id"], bad)
    store.rename_version(deck["deck_id"], v1["version_id"], "summer")  # its own name: fine
    assert store.rename_version(deck["deck_id"], v1["version_id"], None) is None
    assert store.version(deck["deck_id"], "summer") is None
    assert [(v["label"], v["name"]) for v in store.versions(deck["deck_id"])] == \
        [("v1", None), ("v2", "Noël 2026")]
    assert [c["token"] for c in store.version_cards(v1["version_id"])] == ["tok-party-1"]


def test_versions_are_snapshots_and_rewind_restores_them(store):
    deck = store.create_deck("party")
    first = add(store, deck, 1)
    v1 = store.commit_version(deck["deck_id"])
    store.set_deleted(first["card_id"], True)
    add(store, deck, 2, song="b")
    assert [c["card_number"] for c in store.version_cards(v1["version_id"])] == [1]
    store.rewind(deck["deck_id"], v1["version_id"])
    cards = store.cards(deck["deck_id"])
    assert [(c["card_number"], c["token"]) for c in cards] == [(1, first["token"])]
    assert store.cards(deck["deck_id"], deleted=True) == []


def test_printed_versions_keep_playing(store):
    """Lead 3: a card that left the draft still plays if a committed version has it."""
    deck = store.create_deck("party", "/pics")
    store.save_song("a" * 64, "/music/a.mp3", "mp3")
    store.save_song("b" * 64, "/music/b.mp3", "mp3")
    kept = add(store, deck, 1)
    gone = add(store, deck, 2, song="b")
    store.commit_version(deck["deck_id"])
    never_committed = add(store, deck, 3, song="c")
    for card in (kept, gone, never_committed):
        store.set_deleted(card["card_id"], True)

    assert store.playable_card(kept["token"])["path"] == "/music/a.mp3"
    played = store.playable_card(gone["token"])
    assert (played["title"], played["kind"], played["picture_folder"]) == \
        ("Song 2", "mp3", "/pics")
    assert store.playable_card(never_committed["token"]) is None
    assert store.playable_card("unknown") is None
    store.delete_deck(deck["deck_id"])
    assert store.playable_card(kept["token"]) is None


def test_deck_summary_and_picture_use(store):
    deck = store.create_deck("party")
    add(store, deck, 1, picture="2000/a.jpg")
    add(store, deck, 2, song="b", picture="2000/a.jpg")
    deleted = add(store, deck, 3, song="c", picture="2000/b.jpg")
    store.set_deleted(deleted["card_id"], True)
    assert store.picture_use(deck["deck_id"]) == {"2000/a.jpg": 2}
    summary = store.decks()[0]
    assert (summary["active"], summary["deleted"], summary["with_picture"]) == (2, 1, 2)
    assert store.next_card_number(deck["deck_id"]) == 4
    store.log(deck["deck_id"], "scan", "created 3")
    assert store.logs(deck["deck_id"], 5)[0]["summary"] == "created 3"
