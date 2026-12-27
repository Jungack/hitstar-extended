import os
import shutil
import wave
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import mutagen
import pytest
from mutagen.flac import FLAC as FLACFile
from mutagen.id3 import TDOR, TDRC, TIT2, TPE1, TXXX
from mutagen.mp4 import MP4, MP4FreeForm
from PIL import Image

from hitstar_extended import library, pictures
from hitstar_extended.patterns import matches
from tests import helpers
from tests.helpers import MUSIC, MUSIC_LATER, PICTURES


def scan(store, config, folders, **options):
    deck = store.deck("default") or store.create_deck("default")
    return library.scan(store, deck, folders, config, **options)


def by_title(store, title):
    cards = [c for c in store.cards(store.deck("default")["deck_id"]) if c["title"] == title]
    assert len(cards) == 1, title
    return cards[0]


def spread(store, year):
    use = pictures.distribution(store.cards(store.deck("default")["deck_id"])).get(year, {})
    return sorted(use.values(), reverse=True)


# --- tags (lead 8: the original year wins) -----------------------------------------

def tags_of(path):
    return library.read_tags(mutagen.File(path))


def test_tags_of_every_test_format():
    assert tags_of(MUSIC / "Grauwerk/Betonblumen/01. Regen über Köln.flac") == library.Tags(
        "Grauwerk", "Regen über Köln", "Betonblumen", 1994)
    assert tags_of(helpers.M4A).title == "Les Néons de Minuit"
    assert tags_of(helpers.OGG).year == 2000
    millennium = MUSIC / "The Paper Comets/Satellite Lullabies/01 Millennium Bug Blues.mp3"
    assert tags_of(millennium).year == 2000  # from "2000-03-17"
    assert tags_of(MUSIC / "Neon Avenue/Midnight Signals (1985)/01 - Radio Heartbeat.mp3"
                   ).year == 1985  # ID3v2.3
    assert tags_of(MUSIC / "Singles/Unknown Garage Band - Demo Take 3.mp3") == "no year tag"


def test_mp3_original_date_beats_the_remaster_date(tmp_path):
    path = helpers.copy(helpers.MP3, tmp_path)
    tags = mutagen.File(path)
    tags.tags.add(TDRC(encoding=3, text=["2011-05-01"]))
    tags.tags.add(TDOR(encoding=3, text=["1985"]))
    tags.save()
    assert tags_of(path).year == 1985
    tags = mutagen.File(path)
    tags.tags.delall("TDOR")
    tags.tags.add(TXXX(encoding=3, desc="originalyear", text=["1979"]))
    tags.save()
    assert tags_of(path).year == 1979


def test_mp3_id3v23_original_year_is_read(tmp_path):
    path = tmp_path / "old.mp3"
    path.write_bytes(helpers.id3v23_tag({"TPE1": "Band", "TIT2": "Song", "TYER": "2011",
                                         "TORY": "1972"}) + helpers.mp3_frames())
    assert tags_of(path) == library.Tags("Band", "Song", None, 1972)


def test_flac_and_ogg_original_date(tmp_path):
    flac = helpers.copy(helpers.FLAC, tmp_path)
    tags = FLACFile(flac)
    tags["originaldate"] = "1975-02-03"
    tags.save()
    assert tags_of(flac).year == 1975


def test_m4a_original_date_freeform(tmp_path):
    path = helpers.copy(helpers.M4A, tmp_path)
    tags = MP4(path)
    tags["----:com.apple.iTunes:ORIGINALDATE"] = [MP4FreeForm(b"1969-07-20")]
    tags.save()
    assert tags_of(path).year == 1969


def test_unusable_original_date_falls_back_to_the_release_date(tmp_path):
    path = helpers.copy(helpers.FLAC, tmp_path)
    tags = FLACFile(path)
    tags["originaldate"] = "unknown"
    tags.save()
    assert tags_of(path).year == 1994


def test_missing_or_impossible_fields_are_reasons(tmp_path):
    path = helpers.copy(helpers.FLAC, tmp_path)
    tags = FLACFile(path)
    tags["date"] = "1850"
    tags.save()
    assert "not a year" in tags_of(path)
    del tags["artist"]
    tags.save()
    assert tags_of(path) == "no artist tag"
    tags.delete()
    assert tags_of(path) == "no tags"


def test_several_artists_are_joined(tmp_path):
    path = helpers.copy(helpers.MP3, tmp_path)
    tags = mutagen.File(path)
    tags.tags.add(TPE1(encoding=3, text=["Ana", "Ben"]))
    tags.save()
    assert tags_of(path).artist == "Ana, Ben"


# --- scanning the test data ------------------------------------------------------

def test_first_batch(store, config):
    report = scan(store, config, [MUSIC])
    assert len(report.created) == 18
    assert [Path(p).name for p, _ in report.skipped] == ["Unknown Garage Band - Demo Take 3.mp3"]
    assert [(Path(a).parent.name, Path(b).parent.name) for a, b in report.copies] == \
        [("Unsorted", "Midnight Signals (1985)")]
    assert sorted(c["card_number"] for c in report.created) == list(range(1, 19))
    nachtzug = [c for c in report.created if c["title"] == "Nachtzug"]
    assert sorted(c["artist"] for c in nachtzug) == ["Grauwerk", "Hollow Pines"]
    assert by_title(store, "Millennium Bug Blues")["year"] == 2000
    assert spread(store, 1985) == [2, 2]
    assert spread(store, 2000) == [2, 2, 2, 2, 1]
    assert spread(store, 2012) == [1, 1]
    assert spread(store, 1994) == [3]  # (no picture): no 1994 folder
    assert any("1994" in note for note in report.picture_notes)
    assert store.skipped()[0]["reason"] == "no year tag"


def test_second_batch_adds_cards_without_changing_old_ones(store, config):
    scan(store, config, [MUSIC])
    before = {c["token"]: c for c in store.cards(store.deck("default")["deck_id"])}
    report = scan(store, config, [MUSIC_LATER])
    assert sorted(c["title"] for c in report.created) == \
        ["Harbour Lights", "Last Disc of the Century", "Modem Song"]
    assert sorted(c["card_number"] for c in report.created) == [19, 20, 21]
    after = {c["token"]: c for c in store.cards(store.deck("default")["deck_id"])}
    assert all(after[token] == card for token, card in before.items())
    assert spread(store, 2000) == [3, 2, 2, 2, 2]
    assert spread(store, 2012) == [1, 1, 1]


def test_rescans_make_no_new_cards(store, config):
    scan(store, config, [MUSIC, MUSIC_LATER])
    report = scan(store, config, [MUSIC, MUSIC_LATER])
    assert report.created == [] and len(report.existing) == 21
    assert report.moved == [] and report.picture_notes[-1].startswith("no pictures")


def test_numbers_follow_a_shuffle_not_the_folder_order(store, config, monkeypatch):
    monkeypatch.setattr(library.random, "shuffle", lambda items: items.reverse())
    report = scan(store, config, [MUSIC])
    first = next(c for c in report.created if c["card_number"] == 1)
    assert first["title"] == "Pixel Heart"  # the last song in folder order


def test_copied_and_renamed_library_makes_no_new_cards(store, config, tmp_path):
    copy = tmp_path / "library"
    helpers.copy_tree(MUSIC, copy)
    (copy / "Neon Avenue").rename(copy / "80s")
    scan(store, config, [MUSIC])
    report = scan(store, config, [copy])
    assert report.created == [] and len(report.existing) == 18
    assert report.moved == []  # the original files are still there


def test_moved_files_keep_their_card_and_the_player_follows(store, config, tmp_path):
    old = tmp_path / "old"
    helpers.copy_tree(MUSIC / "Neon Avenue", old)
    scan(store, config, [old])
    card = by_title(store, "Chrome Horizon")
    new = tmp_path / "new"
    old.rename(new)
    report = scan(store, config, [new])
    assert report.created == []
    assert len(report.moved) == 4
    assert report.unplayable == []
    assert store.playable_card(card["token"])["path"] == \
        str(new / "Midnight Signals (1985)/02 - Chrome Horizon.mp3")


def test_cards_whose_song_file_is_gone_are_reported(store, config, tmp_path):
    old = helpers.copy_tree(MUSIC / "Neon Avenue", tmp_path / "old")
    scan(store, config, [old])
    deck_id = store.deck("default")["deck_id"]
    store.set_deleted(by_title(store, "Radio Heartbeat")["card_id"], True)  # never printed
    store.commit_version(deck_id)
    in_v1 = by_title(store, "Cassette Kids")
    store.set_deleted(in_v1["card_id"], True)  # out of the draft, still plays from v1
    gone = by_title(store, "Chrome Horizon")
    album = old.rename(tmp_path / "new") / "Midnight Signals (1985)"
    for name in ("01 - Radio Heartbeat", "02 - Chrome Horizon", "04 - Cassette Kids"):
        (album / f"{name}.mp3").unlink()
    report = scan(store, config, [tmp_path / "new"])
    assert len(report.moved) == 1  # Telephone Summer
    assert [number for number, _, _ in report.unplayable] == \
        sorted([gone["card_number"], in_v1["card_number"]])
    assert all(path.startswith(str(old)) for _, _, path in report.unplayable)


REGEN = "Grauwerk/Betonblumen/01. Regen über Köln.flac"


def test_songs_in_a_music_folder_are_saved_by_their_path_inside_it(store, config, tmp_path):
    home = helpers.copy_tree(MUSIC, tmp_path / "music")
    elsewhere = helpers.copy_tree(MUSIC_LATER, tmp_path / "elsewhere")
    config.music_folders = [home]
    scan(store, config, [home, elsewhere])
    regen = by_title(store, "Regen über Köln")
    assert store.song(regen["content_hash"])["path"] == REGEN
    modem = store.song(by_title(store, "Modem Song")["content_hash"])
    assert modem["path"].startswith(f"{elsewhere}/")  # outside the music folders: full path
    (home / "Grauwerk/Betonblumen").rename(home / "Grauwerk/Beton")
    report = scan(store, config, [home])
    assert (REGEN, "Grauwerk/Beton/01. Regen über Köln.flac") in report.moved
    assert report.created == [] and report.unplayable == []


def test_the_music_folder_can_move_like_the_pictures_folder(store, config, tmp_path):
    """On a server the music sits in another folder, next to other music: only
    music_folders changes there, without a scan."""
    home = helpers.copy_tree(MUSIC, tmp_path / "home" / "Music")
    config.music_folders = [home]
    scan(store, config, [home])
    deck_id = store.deck("default")["deck_id"]
    shared = helpers.copy_tree(home, tmp_path / "server" / "music")
    helpers.copy_tree(MUSIC_LATER, shared)  # other music in the same folders
    shutil.rmtree(home)
    assert len(library.unplayable(store, deck_id, [home])) == 18
    assert library.unplayable(store, deck_id, [shared]) == []
    (shared / REGEN).unlink()
    assert [song for _, song, _ in library.unplayable(store, deck_id, [shared])] == \
        [library.describe(by_title(store, "Regen über Köln"))]


def test_songs_saved_by_their_full_path_are_saved_the_new_way_by_the_next_scan(
        store, config, tmp_path):
    """Databases from before still play, and the next scan changes them without a report."""
    home = helpers.copy_tree(MUSIC, tmp_path / "music")
    config.music_folders = []  # songs are saved by their full path, as before
    scan(store, config, [home])
    regen = by_title(store, "Regen über Köln")
    assert store.song(regen["content_hash"])["path"] == str(home / REGEN)
    deck_id = store.deck("default")["deck_id"]
    assert library.unplayable(store, deck_id, [home]) == []
    config.music_folders = [home]
    report = scan(store, config, [home])
    assert report.created == [] and report.moved == [] and report.unplayable == []
    assert store.song(regen["content_hash"])["path"] == REGEN


def test_the_same_path_in_two_music_folders_finds_the_right_song(store, config, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    song = helpers.copy(helpers.MP3, second / "Artist", "song.mp3")
    helpers.copy(MUSIC / "Neon Avenue/Midnight Signals (1985)/01 - Radio Heartbeat.mp3",
                 first / "Artist", "song.mp3")  # other audio
    config.music_folders = [first, second]
    scan(store, config, [second])
    known = store.song(by_title(store, "Paper Planes Over Lisbon")["content_hash"])
    assert known["path"] == "Artist/song.mp3"
    assert library.song_file(store, known, config.music_folders) == song


def test_retagged_file_keeps_its_card_and_the_change_is_reported(store, config, tmp_path):
    path = helpers.copy(helpers.MP3, tmp_path / "lib")
    scan(store, config, [tmp_path / "lib"])
    tags = mutagen.File(path)
    tags.tags.add(TIT2(encoding=3, text=["Paper Planes (Remastered)"]))
    tags.save()
    report = scan(store, config, [tmp_path / "lib"])
    assert report.created == []
    assert report.changed == [(1, "Hollow Pines - Paper Planes (Remastered) (2012)")]
    assert by_title(store, "Paper Planes Over Lisbon")["card_number"] == 1


def test_every_audio_file_is_used_or_reported(store, config, tmp_path):
    """Lead 9: other audio formats were skipped silently."""
    lib = tmp_path / "lib"
    helpers.copy(helpers.MP3, lib, "LOUD.MP3")
    helpers.write_opus(lib / "song.opus", comments={"ARTIST": "Opus Band", "TITLE": "Opus Song",
                                                    "DATE": "2012"})
    with wave.open(str(lib / "take.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000), w.writeframes(bytes(800))
    (lib / "broken.mp3").write_bytes(b"\x00" * 5000)
    helpers.write_opus(lib / "no-channels.opus", channels=0,  # ffmpeg can't decode it
                       comments={"ARTIST": "Bad", "TITLE": "Bad", "DATE": "2012"})
    (lib / "notes.txt").write_text("not music")
    helpers.copy(PICTURES / "2012/IMG_0001.jpg", lib)
    report = scan(store, config, [lib])
    assert sorted(c["title"] for c in report.created) == ["Opus Song", "Paper Planes Over Lisbon"]
    reasons = {Path(p).name: reason for p, reason in report.skipped}
    assert set(reasons) == {"take.wav", "broken.mp3", "no-channels.opus"}
    assert reasons["no-channels.opus"].startswith("can't convert this opus file for phones")
    assert "can't be played in browsers" in reasons["take.wav"]
    assert store.song(by_title(store, "Opus Song")["content_hash"])["kind"] == "opus"


def test_new_ogg_songs_are_converted_for_phones_during_the_scan(store, config):
    report = scan(store, config, [MUSIC / "Café Électrique"])
    ogg = next(card for card in report.created if card["title"] == "Boulevard Binaire")
    assert (config.cache_dir / "audio" / f"{ogg['content_hash']}.m4a").is_file()


def test_hidden_files_and_folders_are_ignored(store, config, tmp_path):
    lib = tmp_path / "lib"
    helpers.copy(helpers.MP3, lib / ".Trash")
    (lib / "._song.mp3").write_bytes(b"\x00\x05\x16\x07" + bytes(100))  # macOS resource fork
    report = scan(store, config, [lib])
    assert report.created == [] and report.skipped == []


def test_missing_folders_are_reported_and_missing_pictures_stop_the_scan(store, config,
                                                                          tmp_path):
    report = scan(store, config, [tmp_path / "nowhere", MUSIC_LATER])
    assert report.missing_folders == [str(tmp_path / "nowhere")]
    assert len(report.created) == 3
    config.pictures_folder = tmp_path / "no-pictures"
    with pytest.raises(FileNotFoundError, match="no-pictures"):
        scan(store, config, [MUSIC])


def test_excluded_files(store, config):
    report = scan(store, config, [MUSIC], music_excludes=["*Demo*", "Unsorted/*"])
    assert len(report.excluded) == 2 and report.skipped == [] and report.copies == []


@pytest.mark.parametrize("pattern, expected", [
    ("queen/*", True),                 # its path inside the folder; case doesn't matter
    ("*QUEEN*", True),
    ("*/Queen/*", True),
    ("02 - Été*", True),               # its name
    ("*music*", False),                # the folder itself doesn't count ...
    ("/srv/Music/Queen/*", True),      # ... unless the pattern is a full path
    ("/srv/Music/ABBA/*", False),
    ("Queen", False),                  # the whole name, not a part of it
])
def test_patterns(pattern, expected):
    folder = Path("/srv/Music")
    assert matches(folder / "Queen/Jazz/02 - été.mp3", folder, [pattern]) is expected


def test_only_picks_songs_by_artist_or_title(store, config):
    report = scan(store, config, [MUSIC], only=["grauwerk/*", "*paper planes*"])
    assert {card["artist"] for card in report.created} == {"Grauwerk", "Hollow Pines"}
    assert [card["title"] for card in report.created if card["artist"] == "Hollow Pines"] == \
        ["Paper Planes Over Lisbon"]
    assert report.skipped == [] and report.unpicked == 0  # the other files weren't looked at


def test_since_picks_songs_by_the_day_of_their_file(store, config, tmp_path):
    lib = tmp_path / "lib"
    old, new = helpers.copy(helpers.MP3, lib), helpers.copy(helpers.FLAC, lib)
    (lib / "broken link.mp3").symlink_to(tmp_path / "gone.mp3")
    today = date.today()
    midnight = datetime.combine(today, datetime.min.time()).timestamp()
    os.utime(old, (midnight - 1, midnight - 1))
    os.utime(new, (midnight, midnight))
    assert scan(store, config, [lib], since=today + timedelta(days=1)).created == []
    assert [c["title"] for c in scan(store, config, [lib], since=today).created] == \
        ["Regen über Köln"]
    assert len(scan(store, config, [lib], since=today - timedelta(days=1)).created) == 1


def test_without_new_cards_a_scan_only_finds_the_deck_again(store, config, tmp_path):
    """A big shared library: its other songs get no card and no lines in the report."""
    lib = helpers.copy_tree(MUSIC, tmp_path / "lib")
    config.music_folders = [lib]
    scan(store, config, [lib], only=["Grauwerk/*"])
    before = by_title(store, "Regen über Köln")
    (lib / "Moved").mkdir()
    next(lib.rglob("01. Regen über Köln.flac")).rename(lib / "Moved" / "Regen.flac")

    report = scan(store, config, [lib], new_cards=False)
    assert report.created == [] and report.skipped == [] and report.copies == []
    assert [new for _, new in report.moved] == ["Moved/Regen.flac"] and report.unplayable == []
    assert by_title(store, "Regen über Köln") == before
    songs = len(scan(store, config, [lib]).created)
    assert report.unpicked == songs + 1  # the one without a year can't get a card anyway


def test_a_scan_for_one_deck_finds_the_moved_songs_of_the_others(store, config, tmp_path):
    """Two decks on one library: songs that only the second deck has move, and a scan
    for the first deck, which makes no cards, finds them again for both."""
    lib = helpers.copy_tree(MUSIC, tmp_path / "lib")
    config.music_folders = [lib]
    scan(store, config, [lib], only=["Grauwerk/*"])
    other = store.create_deck("second")
    made = library.scan(store, other, [lib / "Hollow Pines"], config).created
    assert len(made) == 2
    (lib / "Hollow Pines").rename(lib / "HP")
    assert len(library.unplayable(store, other["deck_id"], [lib])) == 2

    report = scan(store, config, [lib], new_cards=False)
    assert report.created == [] and len(report.moved) == 2
    assert library.unplayable(store, other["deck_id"], [lib]) == []
    assert all(store.playable_card(card["token"])["path"].startswith("HP/") for card in made)
    assert len(store.cards(store.deck("default")["deck_id"])) == 3  # Grauwerk only


def test_a_new_card_for_a_song_of_another_deck_leaves_its_file(store, config, tmp_path):
    """The second deck's copy of a song can go: the first deck keeps playing its own file."""
    lib = helpers.copy_tree(MUSIC, tmp_path / "lib")
    config.music_folders = [lib]
    scan(store, config, [lib], only=["Grauwerk/*"])
    regen = by_title(store, "Regen über Köln")
    copy = helpers.copy(lib / REGEN, lib / "Second" / "Grauwerk")
    other = store.create_deck("second")
    report = library.scan(store, other, [lib / "Second"], config)
    assert [card["title"] for card in report.created] == ["Regen über Köln"]
    assert report.moved == []
    assert store.song(regen["content_hash"])["path"] == REGEN
    copy.unlink()
    for deck in (store.deck("default"), other):
        assert library.unplayable(store, deck["deck_id"], [lib]) == []


def test_deleted_cards_stay_deleted(store, config):
    scan(store, config, [MUSIC_LATER])
    card = by_title(store, "Modem Song")
    store.set_deleted(card["card_id"], True)
    report = scan(store, config, [MUSIC_LATER])
    assert report.created == []
    assert [number for _, number in report.deleted] == [card["card_number"]]


def test_same_artist_and_title_with_other_audio_is_reported(store, config, tmp_path):
    lib = tmp_path / "lib"
    helpers.copy(MUSIC / "Hollow Pines/Static Season/02 Nachtzug.mp3", lib, "a.mp3")
    other = helpers.copy(helpers.MP3, lib, "b.mp3")
    tags = mutagen.File(other)
    tags.tags.add(TIT2(encoding=3, text=["Nachtzug"]))
    tags.save()
    report = scan(store, config, [lib])
    assert len(report.created) == 2
    assert [Path(p).name for p, _ in report.similar] == ["b.mp3"]


# --- pictures ------------------------------------------------------------------------

def copy_pictures(tmp_path, *years):
    folder = tmp_path / "pictures"
    for year in years:
        helpers.copy_tree(PICTURES / str(year), folder / str(year))
    folder.mkdir(exist_ok=True)
    return folder


def test_any_year_fallback_borrows_pictures(store, config):
    """Lead 6: the fallback used to crash on missing folders."""
    config.picture_any_year_fallback = True
    report = scan(store, config, [MUSIC])
    for card in store.cards(store.deck("default")["deck_id"]):
        assert card["picture"], card
        if card["year"] == 1994:
            assert not card["picture"].startswith("1994/")
    assert sum("borrowed" in note for note in report.picture_notes) == 3


def test_missing_picture_files_are_kept_until_replacing_is_asked_for(store, config, tmp_path):
    config.pictures_folder = copy_pictures(tmp_path, 2012)
    scan(store, config, [MUSIC / "Hollow Pines"])
    card = by_title(store, "Nachtzug")
    (config.pictures_folder / card["picture"]).unlink()
    report = scan(store, config, [MUSIC / "Hollow Pines"])
    assert by_title(store, "Nachtzug")["picture"] == card["picture"]
    assert any(f"{card['picture']} is missing" in note for note in report.picture_notes)
    report = scan(store, config, [MUSIC / "Hollow Pines"], replace_missing_pictures=True)
    new_picture = by_title(store, "Nachtzug")["picture"]
    assert new_picture and new_picture != card["picture"]
    assert any("is gone" in note for note in report.picture_notes)


def test_a_missing_year_folder_takes_no_pictures_away(store, config, tmp_path):
    config.pictures_folder = copy_pictures(tmp_path, 2012)
    scan(store, config, [MUSIC / "Hollow Pines"])
    before = {c["card_number"]: c["picture"] for c in store.cards(store.deck("default")["deck_id"])}
    shutil.rmtree(config.pictures_folder / "2012")  # e.g. a folder not copied to a new server
    report = scan(store, config, [MUSIC / "Hollow Pines"])
    assert {c["card_number"]: c["picture"]
            for c in store.cards(store.deck("default")["deck_id"])} == before
    assert sum("is missing" in note for note in report.picture_notes) == 2


def test_cards_without_picture_get_one_when_pictures_arrive(store, config, tmp_path):
    config.pictures_folder = copy_pictures(tmp_path)
    scan(store, config, [MUSIC / "Hollow Pines"])
    assert spread(store, 2012) == [2]  # both without picture
    helpers.copy_tree(PICTURES / "2012", config.pictures_folder / "2012")
    report = scan(store, config, [MUSIC / "Hollow Pines"])
    assert spread(store, 2012) == [1, 1]
    assert sum("had no picture" in note for note in report.picture_notes) == 2


def test_rebalance_spreads_again(store, config, tmp_path):
    config.pictures_folder = copy_pictures(tmp_path, 2000)
    scan(store, config, [MUSIC / "The Paper Comets"])
    for name in ("PARTY.JPG", "old_webcam.jpeg", "Screenshot 2000-07-14.png"):
        (config.pictures_folder / "2000" / name).unlink()
    scan(store, config, [MUSIC / "The Paper Comets"], rebalance=True)
    assert spread(store, 2000) == [2, 2]


def flat_pictures(tmp_path) -> Path:
    """The 10 test pictures in one folder without years, one of them in a folder inside it,
    next to a file that isn't a picture and a hidden folder."""
    folder = tmp_path / "flat"
    for path in sorted(PICTURES.rglob("*")):
        if path.is_file():
            helpers.copy(path, folder, f"{path.parent.name}-{path.name}")
    (folder / "Trip").mkdir()
    (folder / "2012-beach.png").rename(folder / "Trip" / "beach.png")
    helpers.copy(PICTURES / "2000" / "PARTY.JPG", folder / ".thumbnails")
    return folder


def deck_pictures(store):
    return Counter(card["picture"] for card in store.cards(store.deck("default")["deck_id"]))


def test_pictures_without_years_go_on_any_card(store, config, tmp_path):
    config.pictures_folder = flat_pictures(tmp_path)
    config.pictures_by_year = False
    report = scan(store, config, [MUSIC])
    use = deck_pictures(store)
    assert sorted(use) == pictures.all_pictures(config.pictures_folder)
    assert "Trip/beach.png" in use and len(use) == 10
    assert sorted(use.values()) == [1, 1] + [2] * 8  # 18 cards, spread evenly
    assert report.picture_notes == []


def test_turning_years_off_later_gives_pictures_only_to_cards_without(store, config):
    scan(store, config, [MUSIC])  # by year: 1994 has no pictures
    before = deck_pictures(store)
    assert before[None] == 3
    config.pictures_by_year = False
    report = scan(store, config, [MUSIC])
    after = deck_pictures(store)
    assert None not in after
    assert sum(after.values()) == 18 and all(after[p] >= n for p, n in before.items() if p)
    assert sum("had no picture" in note for note in report.picture_notes) == 3
    assert not any("borrowed" in note for note in report.picture_notes)


def test_a_folder_without_year_folders_is_explained(store, config, tmp_path):
    config.pictures_folder = flat_pictures(tmp_path)
    report = scan(store, config, [MUSIC])
    assert deck_pictures(store) == {None: 18}
    assert report.picture_notes == [(
        f"{config.pictures_folder} has no year folders (1985, 2000 ...), so 18 card(s) get a "
        f"back without picture. Put the pictures in year folders, or set pictures_by_year: "
        f"false in the config to use them for songs of any year.")]


def test_without_years_an_empty_folder_gives_one_note(store, config, tmp_path):
    config.pictures_folder = tmp_path / "empty"
    config.pictures_folder.mkdir()
    config.pictures_by_year = False
    report = scan(store, config, [MUSIC])
    assert report.picture_notes == [
        f"no pictures in {config.pictures_folder}: 18 card(s) get a back without picture"]


def test_only_real_pictures_count(tmp_path):
    folder = copy_pictures(tmp_path, 1985)
    (folder / "1985" / "._scan_1985_001.jpg").write_bytes(b"\x00\x05\x16\x07")
    (folder / "1985" / "broken.jpg").write_bytes(b"not a picture")
    assert pictures.year_pictures(folder, 1985) == ["1985/scan_1985_001.jpg",
                                                     "1985/scan_1985_002.jpg"]
    assert pictures.year_pictures(folder, 1985, excludes=["*001*"]) == ["1985/scan_1985_002.jpg"]
    assert pictures.year_pictures(folder, 1999) == []


def test_pictures_in_folders_inside_a_year_count(tmp_path):
    folder = copy_pictures(tmp_path, 1985)
    trip = folder / "1985" / "London" / "day 2"
    trip.mkdir(parents=True)
    helpers.copy(PICTURES / "1985" / "scan_1985_001.jpg", trip, "tower.jpg")
    helpers.copy(PICTURES / "1985" / "scan_1985_001.jpg", folder / "1985" / ".thumbs", "t.jpg")
    assert pictures.year_pictures(folder, 1985) == [
        "1985/London/day 2/tower.jpg", "1985/scan_1985_001.jpg", "1985/scan_1985_002.jpg"]
    assert pictures.year_pictures(folder, 1985, excludes=["1985/London/*"]) == [
        "1985/scan_1985_001.jpg", "1985/scan_1985_002.jpg"]


def test_pictures_open_upright_and_without_transparency(tmp_path):
    rotated = PICTURES / "2000/IMG_2041.jpg"
    with Image.open(rotated) as raw:
        assert raw.size == (4000, 3000) and raw.getexif().get(0x0112) == 6
    assert pictures.open_upright(rotated).size == (3000, 4000)
    png = tmp_path / "clear.png"
    Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(png)
    assert pictures.open_upright(png).getpixel((5, 5)) == (255, 255, 255)
    assert pictures.upright_size(rotated) == (3000, 4000)  # from the header alone
    assert pictures.cropped(rotated, (0, 0.25, 1, 0.75), (600, 400)).size == (600, 400)
    assert pictures.cropped(png, (0, 0, 1, 1), (100, 100)).size == (10, 10)  # not blown up


def test_player_pictures_are_small_and_carry_no_exif(tmp_path):
    data = pictures.display_jpeg(PICTURES / "2000/IMG_2041.jpg")
    out = tmp_path / "shown.jpg"
    out.write_bytes(data)
    with Image.open(out) as shown:
        assert shown.size == (900, 1200)
        assert not shown.getexif()
