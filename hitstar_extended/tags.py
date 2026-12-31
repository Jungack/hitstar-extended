"""Song tags: reading artist, title, album and year, and writing them back into the file.

A card shows the artist, the title and the year of its song, so a song needs those
three tags. The year is the song's original release when the file says so: a remaster
keeps its song's year. Writing changes only these tags; the audio, and so the song
(see audio.py), stays the same.
"""

import re
from datetime import date
from pathlib import Path

import mutagen
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4FreeForm

from . import audio, files
from .errors import UserError

FIRST_YEAR = 1900
FIELDS = ("artist", "title", "album", "year")
NEEDED = ("artist", "title", "year")  # what a card shows

# Tag keys per format, upper case: (ID3, Vorbis comment, MP4).
_KEYS = {
    "artist": (("TPE1",), ("ARTIST",), ("©ART",)),
    "title": (("TIT2",), ("TITLE",), ("©NAM",)),
    "album": (("TALB",), ("ALBUM",), ("©ALB",)),
    # The original release date comes first, so a remaster keeps the song's year.
    "year": (("TDOR", "TORY", "TXXX:ORIGINALDATE", "TXXX:ORIGINALYEAR", "TDRC", "TYER"),
             ("ORIGINALDATE", "ORIGINALYEAR", "DATE", "YEAR"),
             ("----:COM.APPLE.ITUNES:ORIGINALDATE", "----:COM.APPLE.ITUNES:ORIGINALYEAR",
              "©DAY")),
}


def last_year() -> int:
    return date.today().year + 1


def _texts(tags, key: str) -> list[str]:
    if isinstance(tags, ID3):
        if key.startswith("TXXX:"):
            frames = [f for f in tags.getall("TXXX") if f.desc.upper() == key[5:]]
        else:
            frames = tags.getall(key)
        values = [text for frame in frames for text in frame.text]
    else:  # Vorbis comments and MP4 tags; MP4 freeform values are bytes
        # .keys() is needed: iterating Vorbis comments gives (key, value) pairs.
        values = [v for k in tags.keys() if k.upper() == key for v in tags[k]]  # noqa: SIM118
    texts = [v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in values]
    return [t for t in (re.sub(r"\s+", " ", t).strip() for t in texts) if t]


def parse_year(text) -> int | None:
    match = re.match(r"(\d{4})", str(text)) or re.search(r"(?<!\d)(\d{4})(?!\d)", str(text))
    year = int(match.group(1)) if match else None
    return year if year and FIRST_YEAR <= year <= last_year() else None


def _column(audio_file) -> int:
    tags = audio_file.tags
    return 0 if isinstance(tags, ID3) else 2 if audio.kind_of(audio_file) == "m4a" else 1


def tags_of(audio_file) -> dict:
    """artist, title, album and year of an opened audio file, None for each one missing;
    year_text is the year tag as written, also when it isn't a year."""
    result = dict.fromkeys(("artist", "title", "album", "year", "year_text"))
    tags = audio_file.tags
    if not tags:
        return result
    column = _column(audio_file)

    def texts(name):
        return [t for key in _KEYS[name][column] for t in _texts(tags, key)]

    artist, title, album, years = texts("artist"), texts("title"), texts("album"), texts("year")
    result["artist"] = ", ".join(dict.fromkeys(artist)) or None
    result["title"] = title[0] if title else None
    result["album"] = album[0] if album else None
    result["year_text"] = years[0] if years else None
    result["year"] = next((y for y in map(parse_year, years) if y), None)
    return result


def missing(tags: dict) -> list[str]:
    """The tags a card needs that the song lacks: artist, title, year."""
    return [name for name in NEEDED if not tags.get(name)]


def open_audio(path) -> tuple:
    """(mutagen file, kind) for a song file, or (None, problem code, message)."""
    path = Path(path)
    looks_like_audio = path.suffix.lower() in files.AUDIO_LIKE
    try:
        opened = mutagen.File(path)
    except Exception as exc:  # noqa: BLE001 - mutagen raises many kinds on damaged files
        return None, "unreadable", f"unreadable: {exc}"
    if opened is None:
        return (None, "unsupported", "not a supported audio format") if looks_like_audio \
            else (None, "not_audio", "not an audio file")
    kind = audio.kind_of(opened)
    if kind is None:
        return None, "unsupported", (f"{type(opened).__name__} files can't be played in "
                                     f"browsers: use MP3, M4A (AAC), FLAC, Ogg Vorbis or Opus")
    return opened, kind


def read(path) -> dict:
    """What the admin page shows of a music file: its kind and tags, or its problem."""
    opened = open_audio(path)
    if opened[0] is None:
        return {"kind": None, "problem": opened[1], "message": opened[2],
                **dict.fromkeys(("artist", "title", "album", "year", "year_text"))}
    return {"kind": opened[1], "problem": None, "message": None, **tags_of(opened[0])}


# --- writing ---------------------------------------------------------------------------

def clean(changes: dict) -> dict:
    """The changes to write, checked: artist, title and a year from FIRST_YEAR to next
    year can't be empty; album can (it is then removed)."""
    result = {}
    for name, value in changes.items():
        if name not in FIELDS:
            raise UserError("tags.unknown", f"unknown tag {name!r}", name=name)
        value = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
        if name == "year":
            if not re.fullmatch(r"\d{4}", value) or parse_year(value) is None:
                raise UserError("tags.year", f"the year must be a year from {FIRST_YEAR} "
                                f"to {last_year()}, got {value!r}", first=FIRST_YEAR,
                                last=last_year(), value=value)
            result[name] = int(value)
        elif not value and name != "album":
            raise UserError("tags.empty", f"the {name} can't be empty", name=name)
        elif len(value) > 500:
            raise UserError("tags.long", f"the {name} is too long", name=name)
        else:
            result[name] = value or None
    return result


def write(path, changes: dict) -> dict:
    """Write tags into a song file; returns its tags as they read afterwards."""
    changes = clean(changes)
    opened = open_audio(path)
    if opened[0] is None:
        raise UserError("tags.unusable", f"{path}: {opened[2]}", path=str(path))
    audio_file, kind = opened
    try:
        if kind == "mp3":
            _write_id3(Path(path), changes)
        elif kind == "m4a":
            _write_mp4(audio_file, changes)
        else:
            _write_vorbis(audio_file, changes)
    except (OSError, mutagen.MutagenError) as exc:
        raise UserError("tags.write_failed", f"can't write the tags of {path}: {exc}",
                        path=str(path)) from None
    return read(path)


def _write_id3(path: Path, changes: dict) -> None:
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    frames = {"artist": TPE1, "title": TIT2, "album": TALB}
    for name, frame in frames.items():
        if name in changes:
            tags.delall(frame.__name__)
            if changes[name]:
                tags.add(frame(encoding=3, text=[changes[name]]))
    if "year" in changes:
        year = str(changes["year"])
        for frame_id in ("TDOR", "TORY", "TYER"):  # other years would win over the new one
            for frame in tags.getall(frame_id):
                frame.text = [year]
        for frame in tags.getall("TXXX"):
            if frame.desc.upper() in ("ORIGINALDATE", "ORIGINALYEAR"):
                frame.text = [year]
        tags.delall("TDRC")
        tags.add(TDRC(encoding=3, text=[year]))
    version = tags.version[1] if tags.version[1] in (3, 4) else 4
    tags.save(path, v2_version=version)


def _write_vorbis(audio_file, changes: dict) -> None:
    if audio_file.tags is None:
        audio_file.add_tags()
    tags = audio_file.tags
    for name, key in (("artist", "ARTIST"), ("title", "TITLE"), ("album", "ALBUM")):
        if name in changes:
            for old in [k for k in tags.keys() if k.upper() == key]:  # noqa: SIM118
                del tags[old]
            if changes[name]:
                tags[key] = [changes[name]]
    if "year" in changes:
        year = str(changes["year"])
        for old in [k for k in tags.keys() if k.upper() in ("DATE", "ORIGINALDATE",  # noqa: SIM118
                                                             "ORIGINALYEAR", "YEAR")]:
            tags[old] = [year]
        if not any(k.upper() == "DATE" for k in tags.keys()):  # noqa: SIM118
            tags["DATE"] = [year]
    audio_file.save()


def _write_mp4(audio_file: MP4, changes: dict) -> None:
    if audio_file.tags is None:
        audio_file.add_tags()
    tags = audio_file.tags
    for name, key in (("artist", "\xa9ART"), ("title", "\xa9nam"), ("album", "\xa9alb")):
        if name in changes:
            tags.pop(key, None)
            if changes[name]:
                tags[key] = [changes[name]]
    if "year" in changes:
        year = str(changes["year"])
        tags["\xa9day"] = [year]
        for key in list(tags.keys()):
            if key.upper() in ("----:COM.APPLE.ITUNES:ORIGINALDATE",
                               "----:COM.APPLE.ITUNES:ORIGINALYEAR"):
                tags[key] = [MP4FreeForm(year.encode())]
    audio_file.save()


def describe(tags: dict) -> str:
    return (f"{tags.get('artist') or '?'} - {tags.get('title') or '?'} "
            f"({tags.get('year') or '?'})")

