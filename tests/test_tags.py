"""Reading song tags: the year on a card is the song's original year."""

import mutagen
from mutagen.flac import FLAC as FLACFile
from mutagen.id3 import TDOR, TDRC, TPE1, TXXX
from mutagen.mp4 import MP4, MP4FreeForm

from hitstar_extended import tags
from tests import helpers
from tests.helpers import MUSIC


def read(path):
    found = tags.read(path)
    return (found["artist"], found["title"], found["album"], found["year"])


def test_tags_of_every_test_format():
    assert read(MUSIC / "Grauwerk/Betonblumen/01. Regen über Köln.flac") == \
        ("Grauwerk", "Regen über Köln", "Betonblumen", 1994)
    assert read(helpers.M4A)[1] == "Les Néons de Minuit"
    assert read(helpers.OGG)[3] == 2000
    assert read(MUSIC / "The Paper Comets/Satellite Lullabies/01 Millennium Bug Blues.mp3"
                )[3] == 2000  # from "2000-03-17"
    assert read(MUSIC / "Neon Avenue/Midnight Signals (1985)/01 - Radio Heartbeat.mp3"
                )[3] == 1985  # ID3v2.3
    single = tags.read(MUSIC / "Singles/Unknown Garage Band - Demo Take 3.mp3")
    assert single["year"] is None and tags.missing(single) == ["year"]


def test_mp3_original_date_beats_the_remaster_date(tmp_path):
    path = helpers.copy(helpers.MP3, tmp_path)
    song = mutagen.File(path)
    song.tags.add(TDRC(encoding=3, text=["2011-05-01"]))
    song.tags.add(TDOR(encoding=3, text=["1985"]))
    song.save()
    assert read(path)[3] == 1985
    song = mutagen.File(path)
    song.tags.delall("TDOR")
    song.tags.add(TXXX(encoding=3, desc="originalyear", text=["1979"]))
    song.save()
    assert read(path)[3] == 1979


def test_mp3_id3v23_original_year_is_read(tmp_path):
    path = tmp_path / "old.mp3"
    path.write_bytes(helpers.id3v23_tag({"TPE1": "Band", "TIT2": "Song", "TYER": "2011",
                                         "TORY": "1972"}) + helpers.mp3_frames())
    assert read(path) == ("Band", "Song", None, 1972)


def test_flac_and_ogg_original_date(tmp_path):
    flac = helpers.copy(helpers.FLAC, tmp_path)
    song = FLACFile(flac)
    song["originaldate"] = "1975-02-03"
    song.save()
    assert read(flac)[3] == 1975


def test_m4a_original_date_freeform(tmp_path):
    path = helpers.copy(helpers.M4A, tmp_path)
    song = MP4(path)
    song["----:com.apple.iTunes:ORIGINALDATE"] = [MP4FreeForm(b"1969-07-20")]
    song.save()
    assert read(path)[3] == 1969


def test_unusable_original_date_falls_back_to_the_release_date(tmp_path):
    path = helpers.copy(helpers.FLAC, tmp_path)
    song = FLACFile(path)
    song["originaldate"] = "unknown"
    song.save()
    assert read(path)[3] == 1994


def test_missing_or_impossible_tags_are_missing(tmp_path):
    path = helpers.copy(helpers.FLAC, tmp_path)
    song = FLACFile(path)
    song["date"] = "1850"
    song.save()
    found = tags.read(path)
    assert (found["year"], found["year_text"]) == (None, "1850")
    assert tags.missing(found) == ["year"]
    del song["artist"]
    song.save()
    assert tags.missing(tags.read(path)) == ["artist", "year"]
    song.delete()
    assert tags.missing(tags.read(path)) == ["artist", "title", "year"]


def test_several_artists_are_joined(tmp_path):
    path = helpers.copy(helpers.MP3, tmp_path)
    song = mutagen.File(path)
    song.tags.add(TPE1(encoding=3, text=["Ana", "Ben"]))
    song.save()
    assert read(path)[0] == "Ana, Ben"


def test_files_that_cant_be_songs_say_why(tmp_path):
    text = tmp_path / "notes.mp3"
    text.write_text("not a song")
    wav = tmp_path / "song.wav"
    wav.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
                    b"\x40\x1f\x00\x00\x80\x3e\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00")
    assert tags.read(text)["problem"] in ("unsupported", "unreadable")
    assert tags.read(wav)["problem"] == "unsupported"
    assert "MP3, M4A (AAC), FLAC" in tags.read(wav)["message"]
