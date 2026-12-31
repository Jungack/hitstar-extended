"""Library folders, song tags, songs and photos."""

import os
import shutil
from pathlib import Path

import mutagen
import pytest
from mutagen.id3 import ID3, TDOR, TDRC
from PIL import Image

from hitstar_extended import audio, db, photos, songs, tags
from hitstar_extended.errors import UserError
from hitstar_extended.files import Library, library_of
from tests import helpers
from tests.conftest import make_config
from tests.helpers import FLAC, M4A, MP3, OGG, TEST_DATA

# --- library folders --------------------------------------------------------------------


def test_only_paths_inside_the_library_folders_are_allowed(tmp_path):
    root = tmp_path / "library"
    (root / "music").mkdir(parents=True)
    (root / ".hidden").mkdir()
    (root / "music" / "song.mp3").write_bytes(b"x")
    outside = tmp_path / "secret"
    outside.mkdir()
    (root / "music" / "escape").symlink_to(outside, target_is_directory=True)
    library = Library([root])
    assert library.check(root / "music" / "song.mp3") == root / "music" / "song.mp3"
    assert library.check(f"{root}/music/../music/song.mp3") == root / "music" / "song.mp3"
    for path, code in ((tmp_path / "secret", "path.outside"),
                       (f"{root}/../secret", "path.outside"),
                       (root / "music" / "escape", "path.outside"),
                       (root / ".hidden", "path.hidden"),
                       ("music/song.mp3", "path.invalid"),
                       (root / "music" / "gone.mp3", "path.missing"),
                       ("", "path.invalid")):
        with pytest.raises(UserError) as error:
            library.check(path)
        assert error.value.code == code, path


def test_listing_shows_folders_and_files_of_a_kind(tmp_path):
    root = tmp_path / "library"
    folder = root / "mix"
    (folder / "Disc 10").mkdir(parents=True)
    (folder / "Disc 2").mkdir()
    (folder / ".trash").mkdir()
    for name in ("b.mp3", "a.flac", "c.wav", "cover.jpg", "notes.txt", ".hidden.mp3"):
        (folder / name).write_bytes(b"x")
    listing = Library([root]).listing(folder, "music")
    assert [f["name"] for f in listing["folders"]] == ["Disc 2", "Disc 10"]
    assert [(f["name"], f["usable"]) for f in listing["files"]] == \
        [("a.flac", True), ("b.mp3", True), ("c.wav", False)]
    assert listing["others"] == 2 and listing["parent"] == str(root)
    photos_listing = Library([root]).listing(folder, "photos")
    assert [f["name"] for f in photos_listing["files"]] == ["cover.jpg"]
    assert Library([root]).listing(root, "music")["parent"] is None


def test_walking_a_folder_finds_its_files_in_name_order(tmp_path):
    root = tmp_path / "library"
    for name in ("x/Track 10.mp3", "x/Track 2.mp3", "x/.cache/hidden.mp3", "y/a.ogg"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"x")
    (root / "link").symlink_to(root / "y", target_is_directory=True)
    found = [p.relative_to(root).as_posix() for p in Library([root]).walk(root, "music")]
    assert found == ["x/Track 2.mp3", "x/Track 10.mp3", "y/a.ogg"]


def test_the_programs_own_folders_never_show(tmp_path):
    """A library folder may hold the data folder: its thumbnails and printed pages are no
    photos for cards."""
    root = tmp_path / "hitstar"
    config = make_config(root / "data", root, output_dir=root / "output")
    for name in ("pictures/beach.jpg", "data/cache/thumbs/beach.jpg",
                 "output/Family/v1/page-01-back.jpg"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"x")
    (root / "pictures" / "prints").symlink_to(root / "output", target_is_directory=True)
    library = library_of(config)
    assert [f["name"] for f in library.listing(root, "photos")["folders"]] == \
        ["data", "pictures"]
    assert library.listing(root / "data", "photos")["folders"] == []
    assert [p.relative_to(root).as_posix() for p in library.walk(root, "photos")] == \
        ["pictures/beach.jpg"]
    for path in (root / "output" / "Family", root / "data" / "cache" / "thumbs" / "beach.jpg",
                 root / "pictures" / "prints"):
        with pytest.raises(UserError) as error:
            library.check(path)
        assert error.value.code == "path.own", path
    assert Library([root]).check(root / "output") == root / "output"


# --- tags -------------------------------------------------------------------------------

@pytest.mark.parametrize("source", [MP3, FLAC, OGG, M4A], ids=lambda p: p.suffix)
def test_tags_are_written_and_the_song_stays_the_same(tmp_path, source):
    path = helpers.copy(source, tmp_path)
    kind = tags.open_audio(path)[1]
    before = audio.audio_hash(path, kind)
    after = tags.write(path, {"artist": "Né Pas", "title": "Ça ira", "album": "", "year": "1971"})
    assert (after["artist"], after["title"], after["album"], after["year"]) == \
        ("Né Pas", "Ça ira", None, 1971)
    assert audio.audio_hash(path, kind) == before


def test_opus_tags_are_written_too(tmp_path):
    path = helpers.write_opus(tmp_path / "song.opus", comments={"ARTIST": "A", "TITLE": "T"})
    after = tags.write(path, {"year": "2003"})
    assert (after["kind"], after["artist"], after["year"]) == ("opus", "A", 2003)


def test_a_new_year_wins_over_the_original_date(tmp_path):
    """A remaster's file says when the song first came out; writing a year sets that too."""
    path = helpers.copy(MP3, tmp_path)
    id3 = ID3(path)
    id3.add(TDOR(encoding=3, text=["1972"]))
    id3.add(TDRC(encoding=3, text=["2011"]))
    id3.save(path)
    assert tags.read(path)["year"] == 1972
    assert tags.write(path, {"year": "1975"})["year"] == 1975
    assert str(ID3(path).getall("TDOR")[0].text[0]) == "1975"
    flac = helpers.copy(FLAC, tmp_path)
    file = mutagen.File(flac)
    file["ORIGINALDATE"] = ["1980-05-01"]
    file.save()
    assert tags.write(flac, {"year": "1981"})["year"] == 1981


@pytest.mark.parametrize("changes, code", [
    ({"year": "85"}, "tags.year"), ({"year": "1850"}, "tags.year"), ({"year": "3000"}, "tags.year"),
    ({"artist": "  "}, "tags.empty"), ({"title": ""}, "tags.empty"), ({"genre": "pop"}, "tags.unknown"),
])
def test_bad_tags_are_refused(changes, code):
    with pytest.raises(UserError) as error:
        tags.clean(changes)
    assert error.value.code == code


def test_tag_changes_can_be_undone(tmp_path):
    config = make_config(tmp_path, library=tmp_path)
    path = helpers.copy(MP3, tmp_path / "music")
    with db.opened(config) as store:
        song = songs.of_file(store, path)
        assert song["title"] == "Paper Planes Over Lisbon"
        songs.write_tags(store, path, {"title": "Paper Planes", "year": "2013"})
        assert songs.get(store, song["content_hash"])["title"] == "Paper Planes"
        edit = songs.tag_edits(store)[0]
        assert edit["old_tags"] == {"title": "Paper Planes Over Lisbon", "year": 2012}
        after = songs.undo_tag_edit(store, edit["edit_id"])
        assert (after["title"], after["year"]) == ("Paper Planes Over Lisbon", 2012)
        with pytest.raises(UserError):
            songs.undo_tag_edit(store, edit["edit_id"])
        assert songs.get(store, song["content_hash"])["year"] == 2012


# --- songs ------------------------------------------------------------------------------

def test_a_copy_doesnt_take_the_song_until_the_original_is_gone(tmp_path):
    config = make_config(tmp_path, library=tmp_path)
    first = helpers.copy(MP3, tmp_path / "a")
    second = helpers.copy(MP3, tmp_path / "b")
    with db.opened(config) as store:
        song = songs.of_file(store, first)
        assert songs.of_file(store, second)["path"] == str(first)
        first.unlink()
        assert songs.of_file(store, second)["path"] == str(second)
        assert song["content_hash"] == songs.get(store, song["content_hash"])["content_hash"]


def test_songs_notice_changed_and_missing_files(tmp_path):
    config = make_config(tmp_path, library=tmp_path)
    one = helpers.copy(MP3, tmp_path / "music")
    two = helpers.copy(FLAC, tmp_path / "music")
    three = helpers.copy(OGG, tmp_path / "music")
    with db.opened(config) as store:
        hashes = [songs.of_file(store, p)["content_hash"] for p in (one, two, three)]
    tags.write(one, {"title": "Renamed"})
    two.unlink()
    shutil.copyfile(OGG.parent / "01 Les Néons de Minuit.m4a", three)  # other audio, same name
    with db.opened(config) as store:
        problems = songs.refresh(store, hashes)
        assert problems == {hashes[1]: "missing", hashes[2]: "changed"}
        assert songs.get(store, hashes[0])["title"] == "Renamed"


# --- photos -----------------------------------------------------------------------------

def test_photo_years_come_from_folders_names_and_the_camera(tmp_path):
    root = tmp_path / "photos"
    library = Library([root])
    cases = {
        "1985/scan.jpg": (1985, "folder"),
        "1999 Summer/beach/IMG_1.jpg": (1999, "folder"),
        "1985-07 trip/x.jpg": (1985, "folder"),
        "misc/IMG_20120714_101010.jpg": (2012, "name"),
        "misc/2003-02-01 party.png": (2003, "name"),
        "misc/DSC00042.jpg": (None, None),
        "1800/old.jpg": (None, None),
    }
    for name, expected in cases.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (8, 8)).save(path)
        assert photos.detect_year(path, library) == expected, name
    camera = root / "misc/camera.jpg"
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = "2007:08:09 10:11:12"
    Image.new("RGB", (8, 8)).save(camera, exif=exif)
    assert photos.detect_year(camera, library) == (2007, "exif")


def test_photo_years_can_be_set_by_hand(tmp_path):
    config = make_config(tmp_path, library=TEST_DATA)
    library = Library(config.library_folders)
    with db.opened(config) as store:
        photo = photos.of_file(store, library, TEST_DATA / "pictures/2000/PARTY.JPG")
        assert (photo["year"], photo["year_source"]) == (2000, "folder")
        changed = photos.set_year(store, library, photo["photo_id"], "1996")
        assert (changed["year"], changed["year_source"]) == (1996, "manual")
        assert photos.set_year(store, library, photo["photo_id"], None)["year"] == 2000
        with pytest.raises(UserError):
            photos.set_year(store, library, photo["photo_id"], "96")


def test_thumbnails_are_upright_small_and_made_once(tmp_path):
    upright = TEST_DATA / "pictures/2000/IMG_2041.jpg"  # stored sideways, turned by EXIF
    first = photos.thumbnail(upright, 300, tmp_path)
    with Image.open(first) as img:
        assert img.height == 320 and img.width < img.height
    stamp = first.stat().st_mtime_ns
    assert photos.thumbnail(upright, 320, tmp_path) == first
    assert first.stat().st_mtime_ns == stamp
    with pytest.raises(UserError):
        broken = tmp_path / "broken.jpg"
        broken.write_bytes(b"not a photo")
        photos.thumbnail(broken, 160, tmp_path)


def test_thumbnail_keys_change_with_the_file(tmp_path):
    path = tmp_path / "p.png"
    Image.new("RGB", (40, 30), "red").save(path)
    first = photos.thumbnail(path, 160, tmp_path / "cache")
    Image.new("RGB", (40, 30), "blue").save(path)
    os.utime(path, ns=(1, 1))
    assert photos.thumbnail(path, 160, tmp_path / "cache") != first
    assert Path(first).is_file()


def test_only_real_photos_are_added(tmp_path):
    writable = helpers.writable_copy(TEST_DATA / "pictures/1985", tmp_path / "photos/1985")
    (writable / "._scan_1985_001.jpg").write_bytes(b"\x00\x05\x16\x07")  # a Mac's extra file
    (writable / "broken.jpg").write_bytes(b"not a photo")
    trip = writable / "London" / "day 2"
    trip.mkdir(parents=True)
    helpers.copy(TEST_DATA / "pictures/1985/scan_1985_001.jpg", trip, "tower.jpg")
    helpers.copy(TEST_DATA / "pictures/1985/scan_1985_001.jpg", writable / ".thumbs", "t.jpg")
    config = make_config(tmp_path, library=tmp_path / "photos")
    library = Library(config.library_folders)
    assert [p.relative_to(writable).as_posix() for p in library.walk(writable, "photos")] == [
        "broken.jpg", "scan_1985_001.jpg", "scan_1985_002.jpg", "London/day 2/tower.jpg"]
    with db.opened(config) as store:
        with pytest.raises(UserError) as caught:
            photos.of_file(store, library, writable / "broken.jpg")
        assert caught.value.code == "photo.unreadable"
        assert photos.of_file(store, library, trip / "tower.jpg")["year"] == 1985


def test_photos_open_upright_and_without_transparency(tmp_path):
    rotated = TEST_DATA / "pictures/2000/IMG_2041.jpg"
    with Image.open(rotated) as raw:
        assert raw.size == (4000, 3000) and raw.getexif().get(0x0112) == 6
    assert photos.open_upright(rotated).size == (3000, 4000)
    png = tmp_path / "clear.png"
    Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(png)
    assert photos.open_upright(png).getpixel((5, 5)) == (255, 255, 255)
    assert photos.upright_size(rotated) == (3000, 4000)  # from the header alone
    assert photos.cropped(rotated, (0, 0.25, 1, 0.75), (600, 400)).size == (600, 400)
    assert photos.cropped(png, (0, 0, 1, 1), (100, 100)).size == (10, 10)  # not blown up


def test_player_photos_are_small_and_carry_no_exif(tmp_path):
    out = tmp_path / "shown.jpg"
    out.write_bytes(photos.display_jpeg(TEST_DATA / "pictures/2000/IMG_2041.jpg"))
    with Image.open(out) as shown:
        assert shown.size == (900, 1200)
        assert not shown.getexif()
