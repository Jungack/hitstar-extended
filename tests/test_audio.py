import io
import threading

import mutagen
import pytest
from mutagen.flac import FLAC as FLACFile
from mutagen.flac import Picture
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
from mutagen.ogg import OggPage
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from hitstar_extended import audio
from tests import helpers
from tests.helpers import SECRET


def clean_of(path, kind):
    return audio.parse(path.read_bytes(), kind)


def assert_no_secret(data: bytes):
    assert SECRET.encode() not in data
    assert b"Secret" not in data


@pytest.mark.parametrize("kind, path", [
    ("mp3", helpers.MP3), ("flac", helpers.FLAC), ("ogg", helpers.OGG), ("m4a", helpers.M4A),
])
def test_test_songs_lose_all_tags_and_keep_their_length(kind, path):
    original = mutagen.File(path)
    clean, digest = clean_of(path, kind)
    stripped = mutagen.File(io.BytesIO(clean))
    assert audio.kind_of(stripped) == kind
    assert not stripped.tags
    assert stripped.info.length == pytest.approx(original.info.length, abs=0.05)
    for text in ("Hollow", "Grauwerk", "Café", "Lisbon", "Köln", "Binaire", "Néons"):
        assert text.encode() not in clean
    # A tag-free file is its own tag-free copy and keeps the same identity.
    assert audio.parse(clean, kind) == (clean, digest)


# --- lead 2: tags that the old stripper missed ----------------------------------

def test_mp3_every_kind_of_tag_is_removed_and_identity_kept():
    frames = helpers.mp3_frames()
    tagged = (helpers.id3v2_tag() + helpers.id3v2_tag("Another Spoiler 2001")  # two at the start
              + frames
              + helpers.apev2_tag() + helpers.lyrics3v2_tag()
              + helpers.id3v2_tag(footer=True) + helpers.id3v1_tag())
    assert audio.parse(tagged, "mp3") == audio.parse(frames, "mp3")
    assert_no_secret(audio.parse(tagged, "mp3")[0])


def test_mp3_lyrics3_v1_and_extended_id3v1_are_removed():
    frames = helpers.mp3_frames()
    extended = b"TAG+" + SECRET.encode().ljust(223, b"\x00")
    tagged = frames + helpers.lyrics3v1_tag() + extended + helpers.id3v1_tag()
    assert audio.parse(tagged, "mp3") == audio.parse(frames, "mp3")


def test_mp3_junk_between_frames_is_dropped():
    frames = helpers.mp3_frames()
    middle = len(frames) // 2
    # Find a frame boundary near the middle by re-parsing the second half.
    start = frames.index(b"\xff", middle)
    while audio.parse(frames[start:], "mp3")[0] != frames[start:]:
        start = frames.index(b"\xff", start + 1)
    tagged = frames[:start] + helpers.id3v2_tag() + frames[start:]
    assert audio.parse(tagged, "mp3") == audio.parse(frames, "mp3")


def test_mp3_without_frames_is_rejected():
    with pytest.raises(audio.AudioError):
        audio.parse(helpers.id3v2_tag() + b"no audio here" * 100, "mp3")


def test_flac_keeps_only_streaminfo_and_seektable(tmp_path):
    path = helpers.copy(helpers.FLAC, tmp_path)
    flac = FLACFile(path)
    flac["title"] = SECRET
    picture = Picture()
    picture.data, picture.mime, picture.desc = b"\xff\xd8 fake jpeg", "image/jpeg", SECRET
    flac.add_picture(picture)
    flac.save()
    tagged = helpers.id3v2_tag() + path.read_bytes() + helpers.id3v1_tag()
    clean, digest = audio.parse(tagged, "flac")
    assert_no_secret(clean)
    blocks = FLACFile(io.BytesIO(clean)).metadata_blocks
    assert [type(b).__name__ for b in blocks] == ["StreamInfo", "SeekTable"]
    assert digest == clean_of(helpers.FLAC, "flac")[1]


def test_ogg_comment_spanning_pages_is_replaced_without_breaking_pages(tmp_path):
    path = helpers.copy(helpers.OGG, tmp_path)
    vorbis = OggVorbis(path)
    vorbis["title"] = SECRET
    vorbis["comment"] = "x" * 20000  # the comment packet now spans several pages
    vorbis.save()
    assert sum(1 for _ in _pages(path.read_bytes())) > sum(1 for _ in _pages(helpers.OGG.read_bytes()))

    clean, digest = audio.parse(path.read_bytes(), "ogg")
    assert_no_secret(clean)
    assert digest == clean_of(helpers.OGG, "ogg")[1]
    _assert_valid_ogg(clean, path.read_bytes())
    stripped = OggVorbis(io.BytesIO(clean))
    assert not stripped.tags
    assert stripped.tags.vendor == ""


def test_opus_tags_are_removed(tmp_path):
    path = helpers.write_opus(tmp_path / "song.opus", comments={"TITLE": SECRET})
    assert audio.kind_of(mutagen.File(path)) == "opus"
    clean, digest = audio.parse(path.read_bytes(), "opus")
    assert_no_secret(clean)
    _assert_valid_ogg(clean, path.read_bytes())
    assert not OggOpus(io.BytesIO(clean)).tags
    plain = helpers.write_opus(tmp_path / "plain.opus")
    assert digest == audio.parse(plain.read_bytes(), "opus")[1]


def test_ogg_with_two_streams_is_rejected(tmp_path):
    one = helpers.write_opus(tmp_path / "a.opus", serial=1).read_bytes()
    two = helpers.write_opus(tmp_path / "b.opus", serial=2).read_bytes()
    with pytest.raises(audio.AudioError):
        audio.parse(one + two, "opus")


def test_mp4_metadata_boxes_and_dates_are_blanked(tmp_path):
    path = helpers.copy(helpers.M4A, tmp_path)
    mp4 = MP4(path)
    mp4["\xa9nam"] = SECRET
    mp4["covr"] = [MP4Cover(b"\xff\xd8 fake jpeg " + SECRET.encode())]
    mp4["----:com.apple.iTunes:ORIGINALDATE"] = [MP4FreeForm(SECRET.encode())]
    mp4.save()
    clean, digest = audio.parse(path.read_bytes(), "m4a")
    assert_no_secret(clean)
    assert len(clean) == len(path.read_bytes())  # blanked in place: offsets stay valid
    stripped = MP4(io.BytesIO(clean))
    assert not stripped.tags
    assert stripped.info.length == pytest.approx(MP4(helpers.M4A).info.length)
    assert digest == clean_of(helpers.M4A, "m4a")[1]
    mvhd = clean.index(b"mvhd")
    assert clean[mvhd + 8:mvhd + 16] == bytes(8)  # creation and modification time


def test_retagging_keeps_the_identity(tmp_path):
    path = helpers.copy(helpers.MP3, tmp_path)
    before = audio.audio_hash(path, "mp3")
    tags = mutagen.File(path)
    tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=["Renamed"])
    tags.save()
    assert audio.audio_hash(path, "mp3") == before


# --- tag-free copies for the player ---------------------------------------------

def test_player_file_is_cached_by_hash(tmp_path):
    src = helpers.copy(helpers.MP3, tmp_path)
    digest = audio.audio_hash(src, "mp3")
    out = audio.player_file([src], "mp3", digest, tmp_path / "cache")
    assert out == tmp_path / "cache" / "audio" / f"{digest}.mp3"
    assert out.read_bytes() == helpers.mp3_frames()
    src.unlink()  # once cached, the copy no longer needs the original
    assert audio.player_file([src], "mp3", digest, tmp_path / "cache") == out


def test_player_file_refuses_a_file_with_other_audio(tmp_path):
    src = helpers.copy(helpers.MP3, tmp_path)
    with pytest.raises(audio.AudioError):
        audio.player_file([src], "mp3", "0" * 64, tmp_path / "cache")
    assert not list((tmp_path / "cache" / "audio").glob("*"))


def test_player_file_takes_the_first_place_that_holds_the_song(tmp_path):
    """A song inside a music folder can be in each of the music folders: try them in order."""
    song = helpers.copy(helpers.MP3, tmp_path / "second")
    digest = audio.audio_hash(song, "mp3")
    missing = tmp_path / "first" / song.name
    other = helpers.copy(helpers.MUSIC / "Neon Avenue/Midnight Signals (1985)/"
                         "01 - Radio Heartbeat.mp3", tmp_path / "other", song.name)
    with pytest.raises(audio.AudioError, match="holds other audio"):
        audio.player_file([missing, other], "mp3", digest, tmp_path / "cache")
    out = audio.player_file([missing, other, song], "mp3", digest, tmp_path / "cache")
    assert out.read_bytes() == helpers.mp3_frames()
    with pytest.raises(audio.AudioError, match="no music folder"):
        audio.player_file([], "mp3", "0" * 64, tmp_path / "cache")


@pytest.mark.parametrize("kind", ["ogg", "opus"])
def test_ogg_and_opus_reach_players_as_tag_free_m4a(tmp_path, kind):
    """iPhones before iOS 18.4 can't play Ogg, so players get M4A (AAC) instead."""
    if kind == "ogg":
        src = helpers.copy(helpers.OGG, tmp_path)
        tagged = OggVorbis(src)
        tagged["ARTIST"], tagged["TITLE"] = ["Secret Artist"], [SECRET]
        tagged.save()
    else:
        src = helpers.write_opus(tmp_path / "song.opus", packets=500,
                                 comments={"ARTIST": "Secret Artist", "TITLE": SECRET})
    original = mutagen.File(src)
    digest = audio.audio_hash(src, kind)
    out = audio.player_file([src], kind, digest, tmp_path / "cache")
    assert out == tmp_path / "cache" / "audio" / f"{digest}.m4a"
    converted = mutagen.File(out)
    assert audio.kind_of(converted) == "m4a" and not converted.tags
    assert converted.info.length == pytest.approx(original.info.length, abs=0.1)
    assert_no_secret(out.read_bytes())
    assert b"Lavf" not in out.read_bytes()  # no encoder name either
    assert sorted(p.name for p in out.parent.iterdir()) == [out.name]  # no temp files left


def test_two_first_plays_at_once_both_get_the_file(tmp_path, monkeypatch):
    """Lead 4: two phones start the same new song at the same moment."""
    src = helpers.copy(helpers.MP3, tmp_path)
    digest = audio.audio_hash(src, "mp3")
    both_written = threading.Barrier(2, timeout=10)
    real_replace = audio.os.replace

    def replace_when_both_wrote(a, b):
        both_written.wait()
        real_replace(a, b)

    monkeypatch.setattr(audio.os, "replace", replace_when_both_wrote)
    results, errors = [], []

    def play():
        try:
            results.append(audio.player_file([src], "mp3", digest, tmp_path / "cache"))
        except Exception as exc:  # noqa: BLE001 - the test reports any failure
            errors.append(exc)

    threads = [threading.Thread(target=play) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(results) == 2 and results[0] == results[1]
    assert results[0].read_bytes() == helpers.mp3_frames()
    assert [p.name for p in (tmp_path / "cache" / "audio").iterdir()] == [results[0].name]


# --- helpers ---------------------------------------------------------------------

def _pages(data: bytes):
    stream = io.BytesIO(data)
    while True:
        try:
            yield OggPage(stream)
        except EOFError:
            return


def _assert_valid_ogg(clean: bytes, original: bytes):
    """Checksums, numbering, granule positions and audio packets survive."""
    pages = list(_pages(clean))
    stream = io.BytesIO(clean)
    for page in pages:
        raw = stream.read(page.size)
        assert page.write() == raw  # write() recomputes the CRC: it must match
    assert [p.sequence for p in pages] == list(range(len(pages)))
    assert len({p.serial for p in pages}) == 1
    assert pages[0].first and pages[-1].last

    def audio_part(all_pages):
        packets = OggPage.to_packets(all_pages)
        headers = 3 if packets[0].startswith(b"\x01vorbis") else 2
        return packets[headers:], [p.position for p in all_pages if p.position > 0]

    assert audio_part(pages) == audio_part(list(_pages(original)))
