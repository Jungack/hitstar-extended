"""Decks and versions: drafts, commits, cards that come back, and what keeps playing."""

import random
import shutil
from collections import Counter
from pathlib import Path

import pytest

from hitstar_extended import db, decks, matching, photos, server, songs
from hitstar_extended.errors import Conflict, NotFound, UserError
from hitstar_extended.files import Library
from tests.helpers import GOOD_SONGS, cards_of, new_deck

NACHTZUG = "music/Grauwerk/Betonblumen/03. Nachtzug.flac"


def card_titled(cards, title, artist=None):
    return next(c for c in cards if c["title"] == title and (artist is None or c["artist"] == artist))


def draft_of(config, deck):
    with db.opened(config) as store:
        return decks.draft(store, deck["deck_id"])


def new_draft(config, deck, base=None):
    with db.opened(config) as store:
        return decks.new_draft(store, config, deck, base)


def commit(config, version, name=None, seed=2):
    with db.opened(config) as store:
        return decks.commit(store, config, decks.version(store, version["version_id"]), name,
                            random.Random(seed))["version"]


def check(config, version):
    with db.opened(config) as store:
        return decks.check(store, decks.version(store, version["version_id"]))


def test_a_new_deck_has_an_empty_draft_with_the_configs_settings(config):
    config.photo_match, config.rows, config.cols = "random", 2, 2
    with db.opened(config) as store:
        deck = decks.create_deck(store, config, "Family hits")
        draft = decks.draft(store, deck["deck_id"])
        assert decks.latest(store, deck["deck_id"]) is None
        with pytest.raises(Conflict):
            decks.create_deck(store, config, "Family hits")
    assert (draft["settings"].match, draft["settings"].rows, draft["settings"].cols) == \
        ("random", 2, 2)
    report = check(config, draft)
    assert report["needs"] == [{"code": "version.empty"}]


def test_songs_get_photos_of_their_year_spread_evenly(config):
    made = new_deck(config)
    assert made["songs"]["added"] == GOOD_SONGS and made["songs"]["problems"] == []
    assert made["photos"]["added"] == 10  # Thumbs.db is no photo
    cards = cards_of(config, made["version"]["version_id"])
    assert len(cards) == GOOD_SONGS and all(c["photo_id"] for c in cards)
    for card in cards:
        if card["year"] in (1985, 2000, 2012):
            assert card["photo_year"] == card["year"], card["title"]
        else:  # 1994: the nearest year with photos is 2000
            assert (card["year"], card["photo_year"]) == (1994, 2000)
    use = Counter(c["photo_id"] for c in cards if c["photo_year"] == 1985)
    assert sorted(use.values()) == [2, 2]  # 4 songs of 1985, 2 photos of 1985


def test_commit_numbers_new_cards_in_random_order_and_they_play(config):
    made = new_deck(config, commit=True)
    cards = cards_of(config, made["version"]["version_id"])
    assert sorted(c["card_number"] for c in cards) == list(range(1, GOOD_SONGS + 1))
    assert len({c["token"] for c in cards}) == GOOD_SONGS
    by_name = [c["card_number"] for c in sorted(cards, key=lambda c: (c["artist"], c["title"]))]
    assert by_name != sorted(by_name)  # numbers say nothing about the songs
    with db.opened(config) as store:
        for card in cards:
            assert server.playable_card(store, card["token"])["title"] == card["title"]
        assert made["version"]["label"] == "v1" and decks.draft(store, made["deck"]["deck_id"]) is None


def test_a_draft_needs_tags_and_songs_before_it_commits(config):
    made = new_deck(config, music=("music/Singles", "music/Neon Avenue"))
    report = check(config, made["version"])
    assert [n["code"] for n in report["needs"]] == ["card.missing_tags"]
    assert report["needs"][0]["tags"] == ["year"]
    with pytest.raises(UserError) as error:
        commit(config, made["version"])
    assert error.value.code == "version.not_ready"
    # Fixing the file's year is enough.
    with db.opened(config) as store:
        songs.write_tags(store, Path(report["needs"][0]["path"]), {"year": "1999"})
    assert commit(config, made["version"])["number"] == 1


def test_a_copy_of_a_song_is_the_same_song(config):
    made = new_deck(config, music=("music/Neon Avenue", "music/Unsorted"))
    assert (made["songs"]["added"], made["songs"]["already"]) == (4, 1)


def test_a_song_taken_out_comes_back_with_its_card_and_photo(config):
    made = new_deck(config, commit=True)
    v1 = cards_of(config, made["version"]["version_id"])
    old = card_titled(v1, "Nachtzug", "Grauwerk")
    draft = new_draft(config, made["deck"])
    with db.opened(config) as store:
        assert decks.remove_cards(store, draft, [old["card_id"]]) == 1
    v2 = commit(config, draft)
    report = check(config, v2)
    assert report["counts"]["removed"] == 1 and report["removed"][0]["card_id"] == old["card_id"]
    draft = new_draft(config, made["deck"])
    root = Path(config.library_folders[0])
    with db.opened(config) as store:
        assert decks.add_songs(store, config, draft, [root / NACHTZUG]) == \
            {"added": 0, "back": 1, "already": 0, "problems": []}
    back = card_titled(check(config, draft)["cards"], "Nachtzug", "Grauwerk")
    assert (back["card_id"], back["card_number"], back["token"]) == \
        (old["card_id"], old["card_number"], old["token"])
    assert back["photo_id"] == old["photo_id"]
    assert (back["status"], back["as_in"]) == ("back", "v1")


def test_every_committed_version_keeps_playing(config):
    made = new_deck(config, commit=True)
    v1 = cards_of(config, made["version"]["version_id"])
    gone = card_titled(v1, "Nachtzug", "Grauwerk")
    draft = new_draft(config, made["deck"])
    root = Path(config.library_folders[0])
    with db.opened(config) as store:
        decks.remove_cards(store, draft, [gone["card_id"]])
    decks.add_files(config, draft["version_id"], "music", [root / "music-later/Static Bloom"])
    new = card_titled(cards_of(config, draft["version_id"]), "Modem Song")
    with db.opened(config) as store:
        assert server.playable_card(store, gone["token"]) is not None  # v1 has it
        assert new["token"] is None  # a draft's new card has no QR code yet
    commit(config, draft)
    new = card_titled(cards_of(config, draft["version_id"]), "Modem Song")
    with db.opened(config) as store:
        assert server.playable_card(store, gone["token"])["title"] == "Nachtzug"
        assert server.playable_card(store, new["token"])["title"] == "Modem Song"
        assert new["card_number"] == GOOD_SONGS + 1  # numbers are never reused


def test_reveal_shows_the_newest_committed_version_of_a_card(config):
    made = new_deck(config, commit=True)
    card = card_titled(cards_of(config, made["version"]["version_id"]), "Radio Heartbeat")
    draft = new_draft(config, made["deck"])
    with db.opened(config) as store:
        songs.write_tags(store, Path(card["song_path"]), {"title": "Radio Heartbeat (Remix)"})
        assert server.playable_card(store, card["token"])["title"] == "Radio Heartbeat"
    report = check(config, draft)
    assert card_titled(report["cards"], "Radio Heartbeat (Remix)")["status"] == "changed"
    commit(config, draft)
    with db.opened(config) as store:
        assert server.playable_card(store, card["token"])["title"] == "Radio Heartbeat (Remix)"
        v1 = decks.version(store, made["version"]["version_id"])
        assert card_titled(decks.card_rows(store, v1["version_id"]), "Radio Heartbeat")


def test_what_counts_as_changed(config):
    made = new_deck(config, commit=True)
    draft = new_draft(config, made["deck"])
    report = check(config, draft)
    assert report["counts"]["same"] == GOOD_SONGS and report["base"] == "v1"
    cards = report["cards"]
    other = next(p for p in report["photos"] if p["photo_id"] != cards[0]["photo_id"])
    with db.opened(config) as store:
        decks.set_photo(store, draft, cards[0]["card_id"], other["photo_id"])
    report = check(config, draft)
    assert (report["counts"]["changed"], report["counts"]["pinned"]) == (1, 1)
    with db.opened(config) as store:
        decks.set_settings(store, draft, {"rows": 2})  # the layout: cards look the same
    assert check(config, draft)["counts"]["changed"] == 1
    with db.opened(config) as store:
        decks.set_settings(store, decks.version(store, draft["version_id"]), {"crop": "smart"})
    assert check(config, draft)["counts"]["changed"] == GOOD_SONGS


def test_discarding_a_draft_forgets_only_cards_never_committed(config):
    made = new_deck(config, commit=True)
    draft = new_draft(config, made["deck"])
    root = Path(config.library_folders[0])
    decks.add_files(config, draft["version_id"], "music", [root / "music-later/Static Bloom"])
    with db.opened(config) as store:
        assert store.value("SELECT COUNT(*) AS n FROM cards") == GOOD_SONGS + 2
        decks.discard_draft(store, draft)
        assert store.value("SELECT COUNT(*) AS n FROM cards") == GOOD_SONGS
        assert decks.draft(store, made["deck"]["deck_id"]) is None


def test_drafts_start_from_any_committed_version_one_at_a_time(config):
    made = new_deck(config, commit=True)
    draft = new_draft(config, made["deck"])
    with db.opened(config) as store:
        decks.remove_cards(store, draft, [cards_of(config, draft["version_id"])[0]["card_id"]])
        with pytest.raises(Conflict):
            decks.new_draft(store, config, made["deck"])
    v2 = commit(config, draft)
    with db.opened(config) as store:
        v1 = decks.find_version(store, made["deck"], "v1")
        old = decks.new_draft(store, config, made["deck"], v1)
        assert old["based_on"] == v1["version_id"]
        assert decks.summary_row(store, old)["cards"] == GOOD_SONGS
        assert decks.find_version(store, made["deck"], "draft")["version_id"] == old["version_id"]
        assert decks.find_version(store, made["deck"], "2")["version_id"] == v2["version_id"]
        assert decks.find_version(store, made["deck"], None)["version_id"] == old["version_id"]
        with pytest.raises(NotFound):
            decks.find_version(store, made["deck"], "v9")


def test_committed_versions_never_change(config):
    made = new_deck(config, commit=True)
    root = Path(config.library_folders[0])
    with db.opened(config) as store:
        version = decks.version(store, made["version"]["version_id"])
        for action in (lambda: decks.add_songs(store, config, version, [root / NACHTZUG]),
                       lambda: decks.remove_cards(store, version, [1]),
                       lambda: decks.set_settings(store, version, {"rows": 1}),
                       lambda: decks.shuffle(store, version),
                       lambda: decks.discard_draft(store, version)):
            with pytest.raises(UserError) as error:
                action()
            assert error.value.code == "version.committed"


@pytest.mark.parametrize("name", ["draft", "Draft", "v3", "changes", "test-sheet", "a/b", "x.",
                                  ".x", "x\ny", ""])
def test_version_names_that_mean_other_folders_are_refused(config, name):
    made = new_deck(config, commit=True)
    with db.opened(config) as store, pytest.raises(UserError):
        decks.rename_version(store, config, decks.version(store, made["version"]["version_id"]),
                             name or "-")


def test_renaming_moves_the_folders_of_prints(config):
    made = new_deck(config, commit=True)
    old = Path(config.output_dir) / "Family" / "v1"
    old.mkdir(parents=True)
    (old / "cards.pdf").write_bytes(b"%PDF")
    with db.opened(config) as store:
        version = decks.rename_version(store, config,
                                       decks.version(store, made["version"]["version_id"]),
                                       "Noël 2026")
        deck = decks.rename_deck(store, config, made["deck"], "Les tubes")
    assert (Path(config.output_dir) / "Les tubes" / "Noël 2026" / "cards.pdf").is_file()
    assert (version["name"], deck["name"]) == ("Noël 2026", "Les tubes")
    with db.opened(config) as store:
        assert decks.rename_version(store, config, version, None)["name"] is None
    assert (Path(config.output_dir) / "Les tubes" / "v1" / "cards.pdf").is_file()


def test_deleting_a_deck_stops_its_cards(config):
    made = new_deck(config, commit=True)
    token = cards_of(config, made["version"]["version_id"])[0]["token"]
    with db.opened(config) as store:
        decks.delete_deck(store, made["deck"])
        assert server.playable_card(store, token) is None
        assert store.value("SELECT COUNT(*) AS n FROM version_cards") == 0


def test_another_file_for_a_card_keeps_its_number_and_qr_code(config):
    made = new_deck(config, commit=True)
    root = Path(config.library_folders[0])
    card = card_titled(cards_of(config, made["version"]["version_id"]), "Nachtzug", "Grauwerk")
    draft = new_draft(config, made["deck"])
    better = root / "music-later/Hollow Pines/Static Season/03 Harbour Lights.flac"
    with db.opened(config) as store:
        decks.replace_song_file(store, config, draft, card["card_id"], better)
        played = server.playable_card(store, card["token"])
        assert (played["path"], played["title"]) == (str(better), "Nachtzug")  # v1's text
        with pytest.raises(Conflict):  # a song that has a card of its own
            decks.replace_song_file(store, config, draft, card["card_id"],
                                    root / "music/Neon Avenue/Midnight Signals (1985)/"
                                           "01 - Radio Heartbeat.mp3")
    now = card_titled(cards_of(config, draft["version_id"]), "Harbour Lights")
    assert (now["card_id"], now["card_number"], now["token"]) == \
        (card["card_id"], card["card_number"], card["token"])


def test_problems_are_reported_and_long_adds_can_stop(config):
    made = new_deck(config, music=(), photos=())
    root = Path(config.library_folders[0])
    (root / "music/broken.mp3").write_bytes(b"not audio at all" * 100)
    calls = []

    def progress(step, done, total):
        calls.append((step, done, total))
        if step == "adding" and done == 3:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        decks.add_files(config, made["version"]["version_id"], "music",
                        [root / "music/Neon Avenue"], progress)
    assert len(cards_of(config, made["version"]["version_id"])) == 3  # kept what was done
    report = decks.add_files(config, made["version"]["version_id"], "music", [root / "music"])
    assert report["problems_count"] == 1 and report["problems"][0]["path"].endswith("broken.mp3")
    assert report["already"] == 4  # the 3 added before, and the copy in Unsorted


def test_settings_belong_to_each_version(config):
    made = new_deck(config, commit=True)
    draft = new_draft(config, made["deck"])
    with db.opened(config) as store:
        new = decks.set_settings(store, draft, {"rows": "2", "cols": 2, "match": "Random"})
        assert (new.rows, new.cols, new.match) == (2, 2, "random")
        assert decks.version(store, made["version"]["version_id"])["settings"].rows == 3
        for bad in ({"rows": 0}, {"match": "colour"}, {"page": "A3"}, {"nope": 1},
                    {"rows": 9}):  # 9 rows don't fit on A4
            with pytest.raises(UserError):
                decks.set_settings(store, decks.version(store, draft["version_id"]), bad)
    v2 = commit(config, draft)
    assert new_draft(config, made["deck"])["settings"].rows == 2
    assert v2["settings"].match == "random"


def test_photos_taken_out_hand_their_cards_to_other_photos(config):
    made = new_deck(config)
    draft = made["version"]
    report = check(config, draft)
    scans = [p["photo_id"] for p in report["photos"] if p["year"] == 1985]
    with db.opened(config) as store:
        result = decks.remove_photos(store, draft, scans)
    assert result == {"removed": 2, "changes": 4}
    cards = cards_of(config, draft["version_id"])
    assert all(c["photo_id"] not in scans and c["photo_id"] for c in cards)


def test_moved_song_files_are_found_again(config):
    made = new_deck(config, commit=True)
    root = Path(config.library_folders[0])
    old = root / "music/Grauwerk"
    new = root / "elsewhere/Grauwerk"
    new.parent.mkdir()
    shutil.move(old, new)
    draft = new_draft(config, made["deck"])
    report = check(config, draft)
    assert sorted(n["code"] for n in report["needs"]) == ["card.song_missing"] * 3
    with db.opened(config) as store:
        assert server.playable_card(store, cards_of(config, draft["version_id"])[0]["token"])
    wanted = {c["content_hash"] for c in report["cards"] if c["song_problem"]}
    found = songs.relink(config, Library(config.library_folders), [root], wanted)
    assert len(found) == 3 and all(path.startswith(str(new)) for _, path in found)
    assert check(config, draft)["needs"] == []


def test_moved_and_renamed_photos_are_found_again(config):
    made = new_deck(config, commit=True)
    v1 = made["version"]
    root = Path(config.library_folders[0])
    old, new = root / "pictures", root / "Nextcloud/Anna/Photos"
    new.parent.mkdir(parents=True)
    shutil.move(old, new)
    (new / "2012/beach.png").rename(new / "2012/At the beach.png")
    before = {c["card_id"]: (c["photo_id"], c["photo_path"])
              for c in cards_of(config, v1["version_id"])}
    report = check(config, v1)
    assert report["counts"]["photos_missing"] == report["counts"]["photos"] == 10
    with db.opened(config) as store:
        gone = photos.gone(store)
    assert len(gone) == 10 and all(row["content_hash"] for row in gone)
    found = photos.relink(config, Library(config.library_folders), [root], gone)
    assert len(found) == 10
    renamed = {str(old / "2012/beach.png"): str(new / "2012/At the beach.png")}
    after = {c["card_id"]: (c["photo_id"], c["photo_path"])
             for c in cards_of(config, v1["version_id"])}
    assert after == {card_id: (photo_id, renamed.get(path, path.replace(str(old), str(new)))
                               if path else None)
                     for card_id, (photo_id, path) in before.items()}
    assert check(config, v1)["counts"]["photos_missing"] == 0
    with db.opened(config) as store:
        assert photos.gone(store) == []
        shown = [server.playable_card(store, c["token"])["photo"]
                 for c in cards_of(config, v1["version_id"]) if c["photo_path"]]
    assert shown and all(Path(path).is_file() for path in shown)
    # Nothing left to find: the second look reads no file.
    assert photos.relink(config, Library(config.library_folders), [root], []) == []


def test_adding_a_moved_photo_again_brings_back_its_cards(config):
    made = new_deck(config, photos=("pictures/1985",), commit=True)
    root = Path(config.library_folders[0])
    photo = root / "pictures/1985/scan_1985_001.jpg"
    elsewhere = root / "scans/scan from 1985.jpg"
    elsewhere.parent.mkdir()
    photo.rename(elsewhere)
    draft = new_draft(config, made["deck"])
    with db.opened(config) as store:
        known = photos.at_path(store, photo)
        decks.add_photos(store, config, draft, [elsewhere])
        again = photos.at_path(store, elsewhere)
    assert again["photo_id"] == known["photo_id"] and again["year"] == 1985
    assert check(config, made["version"])["counts"]["photos_missing"] == 0
    assert len(check(config, draft)["photos"]) == 2  # still the same two photos


def test_a_moved_photo_known_twice_becomes_one(config):
    made = new_deck(config, photos=("pictures/2012",), commit=True)
    root = Path(config.library_folders[0])
    photo = root / "pictures/2012/IMG_0001.jpg"
    copy = root / "copies/IMG_0001.jpg"
    copy.parent.mkdir()
    shutil.copy2(photo, copy)
    draft = new_draft(config, made["deck"])
    with db.opened(config) as store:
        decks.add_photos(store, config, draft, [copy])  # the photo is there: another one
        first, second = photos.at_path(store, photo), photos.at_path(store, copy)
        photos.set_year(store, Library(config.library_folders), second["photo_id"], 1999)
    assert first["photo_id"] != second["photo_id"]
    photo.unlink()
    with db.opened(config) as store:
        gone = photos.gone(store)
    assert [row["photo_id"] for row in gone] == [first["photo_id"]]
    found = photos.relink(config, Library(config.library_folders), [root], gone)
    assert found == [(str(photo), str(copy))]
    with db.opened(config) as store:
        now = photos.at_path(store, copy)
        assert (now["photo_id"], now["year"], now["year_source"]) == \
            (first["photo_id"], 1999, "manual")  # the year set by hand stays
        assert store.one("SELECT * FROM photos WHERE photo_id = ?",
                         (second["photo_id"],)) is None
    pool = {p["photo_id"] for p in check(config, draft)["photos"]}
    assert first["photo_id"] in pool and second["photo_id"] not in pool
    assert all(c["photo_id"] != second["photo_id"]
               for c in cards_of(config, draft["version_id"]))
    assert check(config, made["version"])["counts"]["photos_missing"] == 0


def _two_copies(config):
    """A deck with pictures/2012, and a draft that also has a copy of IMG_0001.jpg in
    albums/2012 (a photo of its own, added later). Returns deck, draft and the two photo
    ids by path."""
    made = new_deck(config, photos=("pictures/2012",), commit=True)
    root = Path(config.library_folders[0])
    original = root / "pictures/2012/IMG_0001.jpg"
    copy = root / "albums/2012/IMG_0001.jpg"
    copy.parent.mkdir(parents=True)
    shutil.copy2(original, copy)
    draft = new_draft(config, made["deck"])
    with db.opened(config) as store:
        decks.add_photos(store, config, draft, [copy])
        ids = {path: photos.at_path(store, path)["photo_id"] for path in (original, copy)}
    assert len(set(ids.values())) == 2
    return made, draft, ids


def test_copies_of_a_photo_each_go_back_to_their_own_folder(config):
    made, draft, ids = _two_copies(config)
    root = Path(config.library_folders[0])
    shared = root / "Shared"
    shared.mkdir()
    for name in ("albums", "pictures"):  # albums/ is looked at first
        shutil.move(root / name, shared / name)
    with db.opened(config) as store:
        gone = photos.gone(store)
    assert set(ids.values()) <= {row["photo_id"] for row in gone}
    photos.relink(config, Library(config.library_folders), [shared], gone)
    with db.opened(config) as store:
        for path, photo_id in ids.items():
            assert photos.get(store, photo_id)["path"] == str(shared / path.relative_to(root))
    assert check(config, made["version"])["counts"]["photos_missing"] == 0
    assert check(config, draft)["counts"]["photos_missing"] == 0


def test_a_moved_photo_is_not_taken_for_its_copy_in_another_folder(config):
    made, _draft, ids = _two_copies(config)
    root = Path(config.library_folders[0])
    original, copy = ids
    renamed = root / "Family photos"  # looked at after albums/, which has the copy
    shutil.move(root / "pictures", renamed)
    with db.opened(config) as store:
        gone = photos.gone(store)
    found = photos.relink(config, Library(config.library_folders), [root], gone)
    assert (str(original), str(renamed / "2012/IMG_0001.jpg")) in found
    with db.opened(config) as store:
        assert photos.get(store, ids[original])["path"] == str(renamed / "2012/IMG_0001.jpg")
        assert photos.get(store, ids[copy])["path"] == str(copy)  # still a photo of its own
    assert check(config, made["version"])["counts"]["photos_missing"] == 0


def test_adding_a_moved_copy_finds_the_photo_of_its_folder(config):
    _made, draft, ids = _two_copies(config)
    root = Path(config.library_folders[0])
    original, copy = ids
    shared = root / "Shared"
    shared.mkdir()
    for name in ("albums", "pictures"):
        shutil.move(root / name, shared / name)
    with db.opened(config) as store:
        decks.add_photos(store, config, draft, [shared / "albums/2012/IMG_0001.jpg"])
        assert photos.at_path(store, shared / "albums/2012/IMG_0001.jpg")["photo_id"] == \
            ids[copy]
        assert photos.get(store, ids[original])["path"] == str(original)  # still gone


def test_matching_keeps_printed_cards_and_evens_out_new_ones(config):
    made = new_deck(config, music=("music/Neon Avenue",), photos=("pictures/1985",),
                    commit=True)
    draft = new_draft(config, made["deck"])
    before = {c["card_id"]: c["photo_id"] for c in cards_of(config, draft["version_id"])}
    root = Path(config.library_folders[0])
    extra = root / "pictures/1985/scan_1985_003.jpg"
    shutil.copyfile(root / "pictures/1985/scan_1985_001.jpg", extra)
    with db.opened(config) as store:
        decks.add_photos(store, config, draft, [extra])
    after = {c["card_id"]: c["photo_id"] for c in cards_of(config, draft["version_id"])}
    assert after == before  # printed cards keep their photos
    with db.opened(config) as store:
        assert decks.shuffle(store, draft, random.Random(5)) >= 1
    use = Counter(c["photo_id"] for c in cards_of(config, draft["version_id"]))
    assert sorted(use.values()) == [1, 1, 2]
    with db.opened(config) as store:
        assert matching.update(store, draft["version_id"], draft["settings"]) == []
