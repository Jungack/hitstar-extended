"""Scanning music folders: which files are songs, their tags, and new cards for them."""

import os
import random
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path, PurePosixPath

import mutagen
from mutagen.id3 import ID3

from . import audio, pictures
from .patterns import matches

# Extensions of audio files that players can't use: reported, so nothing vanishes silently.
AUDIO_LIKE = {".mp3", ".mp2", ".flac", ".m4a", ".m4b", ".mp4", ".aac", ".alac", ".ogg", ".oga",
              ".opus", ".spx", ".wav", ".aif", ".aiff", ".aifc", ".caf", ".wma", ".asf",
              ".ape", ".mpc", ".wv", ".tta", ".ofr", ".mka", ".webm", ".dsf", ".dff", ".ac3",
              ".amr"}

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

FIRST_YEAR = 1900


@dataclass
class Tags:
    artist: str
    title: str
    album: str | None
    year: int


@dataclass
class ScanReport:
    created: list[dict] = field(default_factory=list)    # new cards
    existing: list[dict] = field(default_factory=list)   # cards of songs found again
    moved: list[tuple[str, str]] = field(default_factory=list)       # (old path, new path)
    unplayable: list[tuple[int, str, str]] = field(default_factory=list)  # (number, song, path)
    skipped: list[tuple[str, str]] = field(default_factory=list)     # (path, reason)
    excluded: list[str] = field(default_factory=list)
    unpicked: int = 0                                    # songs without a card, not picked
    copies: list[tuple[str, str]] = field(default_factory=list)      # (path, path it copies)
    deleted: list[tuple[str, int]] = field(default_factory=list)     # (path, card number)
    similar: list[tuple[str, str]] = field(default_factory=list)     # (path, what it resembles)
    changed: list[tuple[int, str]] = field(default_factory=list)     # (card number, new tags)
    missing_folders: list[str] = field(default_factory=list)
    picture_notes: list[str] = field(default_factory=list)


def new_token() -> str:
    """The secret part of a card's QR code URL."""
    return secrets.token_urlsafe(16)


def describe(card) -> str:
    return f"{card['artist']} - {card['title']} ({card['year']})"


# --- tags ------------------------------------------------------------------------------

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


def _year(text: str) -> int | None:
    match = re.match(r"(\d{4})", text) or re.search(r"(?<!\d)(\d{4})(?!\d)", text)
    year = int(match.group(1)) if match else None
    return year if year and FIRST_YEAR <= year <= date.today().year + 1 else None


def read_tags(audio_file) -> Tags | str:
    """The card fields of an opened audio file, or why it can't get a card."""
    tags = audio_file.tags
    if not tags:
        return "no tags"
    column = 0 if isinstance(tags, ID3) else 2 if audio.kind_of(audio_file) == "m4a" else 1

    def texts(name):
        return [t for key in _KEYS[name][column] for t in _texts(tags, key)]

    artist, title, album, years = texts("artist"), texts("title"), texts("album"), texts("year")
    if not artist:
        return "no artist tag"
    if not title:
        return "no title tag"
    if not years:
        return "no year tag"
    year = next((y for y in map(_year, years) if y), None)
    if year is None:
        return (f"year tag {years[0]!r} is not a year from {FIRST_YEAR} "
                f"to {date.today().year + 1}")
    return Tags(artist=", ".join(dict.fromkeys(artist)), title=title[0],
                album=album[0] if album else None, year=year)


# --- files -----------------------------------------------------------------------------

def _picked(path: Path, folder: Path, only, since: date | None) -> bool:
    """Is it one of the files that only and since pick? Without them, every file is."""
    if only and not matches(path, folder, only):
        return False
    try:
        return since is None or date.fromtimestamp(path.stat().st_mtime) >= since
    except OSError:  # a broken link
        return False


def walk(folder: Path):
    """Every file under folder in a stable order, without hidden files and folders."""
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            if not name.startswith("."):
                yield Path(root) / name


def identify(store, path: Path, kind: str) -> str:
    """The audio hash of a file, remembered by path, size and modification time."""
    stat = path.stat()
    cached = store.cached_hash(path, stat.st_size, stat.st_mtime_ns)
    if cached and cached["kind"] == kind:
        return cached["content_hash"]
    content_hash = audio.audio_hash(path, kind)
    store.save_hash(path, stat.st_size, stat.st_mtime_ns, kind, content_hash)
    return content_hash


def _holds(store, path: Path, kind: str, content_hash: str) -> bool:
    try:
        return path.is_file() and identify(store, path, kind) == content_hash
    except (OSError, audio.AudioError):
        return False


def _open_audio(path: Path):
    """(mutagen file, kind) for songs, (None, reason) for audio we can't use, None otherwise."""
    looks_like_audio = path.suffix.lower() in AUDIO_LIKE
    try:
        opened = mutagen.File(path)
    except Exception as exc:  # noqa: BLE001 - mutagen raises many kinds on damaged files
        return (None, f"unreadable: {exc}") if looks_like_audio else None
    if opened is None:
        return (None, "not a supported audio format") if looks_like_audio else None
    kind = audio.kind_of(opened)
    if kind is None:
        name = type(opened).__name__
        return None, (f"{name} files can't be played in browsers: use MP3, M4A (AAC), FLAC, "
                      f"Ogg Vorbis or Opus")
    return opened, kind


# --- where songs are -------------------------------------------------------------------
#
# A song in one of the music folders is remembered by its path inside that folder
# (Artist/Album/song.m4a), like a card's picture by its path inside the pictures folder.
# So the music can move to another folder or computer and only music_folders changes.
# A song scanned from elsewhere (scan --folder outside music_folders) keeps its full path.

def song_path(path: Path, music_folders) -> str:
    """How the database remembers the song file at path."""
    path = Path(os.path.abspath(path))
    for folder in map(os.path.abspath, music_folders):
        if path.is_relative_to(folder):
            return path.relative_to(folder).as_posix()
    return str(path)


def song_files(path: str, music_folders) -> list[Path]:
    """The files a remembered song path can be, in the order to try them."""
    if os.path.isabs(path):
        return [Path(path)]
    if ".." in PurePosixPath(path).parts:  # scans never write one; don't leave the folders
        return []
    return [Path(folder) / path for folder in music_folders]


def song_file(store, song: dict, music_folders) -> Path | None:
    """The file that holds the song's audio now, if any."""
    return next((path for path in song_files(song["path"], music_folders)
                 if _holds(store, path, song["kind"], song["content_hash"])), None)


# --- scanning --------------------------------------------------------------------------

def _convert_for_players(new: list, cache_dir: Path, report: ScanReport) -> list:
    """Convert new Ogg songs for the player now, in parallel, so no phone waits for it.

    The player converts on demand too (audio.player_file); this only moves the work
    to the scan. Songs ffmpeg can't convert are skipped like any other unusable file.
    """
    def problem(song) -> str | None:
        content_hash, _tags, path, kind = song
        if audio.SERVED_AS[kind] == kind:
            return None
        try:
            audio.player_file([path], kind, content_hash, cache_dir)
        except (OSError, audio.AudioError) as exc:
            return f"can't convert this {kind} file for phones: {exc}"
        return None

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
        problems = list(pool.map(problem, new))
    report.skipped += [(str(song[2]), text)
                       for song, text in zip(new, problems, strict=True) if text]
    return [song for song, text in zip(new, problems, strict=True) if text is None]


def scan(store, deck: dict, folders, config, rebalance: bool = False,
         replace_missing_pictures: bool = False, music_excludes=(),
         picture_excludes=(), only=(), since: date | None = None,
         new_cards: bool = True) -> ScanReport:
    """Find songs in the folders and give each new one a card in the deck.

    only (patterns) and since (a day) pick the files to look at. Without new_cards, the
    scan only finds the songs of existing cards again and counts the others.

    Songs are recognised by their audio, so moved, renamed or retagged files
    keep their card. The decks share the songs, so a scan for one deck also finds
    the moved songs of the others. New cards are numbered in random order, so card
    numbers tell nothing about the year. Existing cards don't change, except that a
    card without a picture gets one once there is a picture for it (see pictures.assign).
    Songs are saved by their path inside config.music_folders where they can be
    (see song_path), also songs that were saved by their full path before.
    """
    music_folders = config.music_folders
    folders = [Path(os.path.abspath(folder)) for folder in folders]
    folder_of_pictures = pictures.deck_folder(deck, config)
    if not folder_of_pictures.is_dir():
        raise FileNotFoundError(f"pictures folder {folder_of_pictures} not found")
    report = ScanReport()
    deck_id = deck["deck_id"]
    seen: dict[str, str] = {}
    new: list[tuple[str, Tags, Path, str]] = []
    new_tags: dict[tuple[str, str], str] = {}

    for folder in folders:
        if not folder.is_dir():
            report.missing_folders.append(str(folder))
            continue
        for path in walk(folder):
            if not _picked(path, folder, only, since):
                continue
            if matches(path, folder, music_excludes):
                report.excluded.append(str(path))
                continue
            opened = _open_audio(path)
            if opened is None:
                continue
            audio_file, kind = opened
            if audio_file is None:
                report.skipped.append((str(path), kind))
                continue
            try:
                content_hash = identify(store, path, kind)
            except (OSError, audio.AudioError) as exc:
                report.skipped.append((str(path), f"damaged {kind} file: {exc}"))
                continue
            if content_hash in seen:
                report.copies.append((str(path), seen[content_hash]))
                continue
            seen[content_hash] = str(path)

            song = store.song(content_hash)
            if song is not None:  # the cards of every deck that has it play it
                _follow_move(store, song, path, kind, music_folders, report)
            card = store.card_for_song(deck_id, content_hash)
            tags = read_tags(audio_file)
            if card is None:
                if not new_cards:
                    report.unpicked += 1
                    continue
                if isinstance(tags, str):
                    report.skipped.append((str(path), tags))
                    continue
                key = (tags.artist.casefold(), tags.title.casefold())
                twins = store.cards_with_tags(deck_id, tags.artist, tags.title)
                if twins:
                    report.similar.append((str(path), f"card {twins[0]['card_number']}"))
                elif key in new_tags:
                    report.similar.append((str(path), new_tags[key]))
                new_tags[key] = str(path)
                new.append((content_hash, tags, path, kind))
                continue
            if card["deleted_at"]:
                report.deleted.append((str(path), card["card_number"]))
                continue
            report.existing.append(card)
            if isinstance(tags, Tags) and (tags.artist, tags.title, tags.year) != \
                    (card["artist"], card["title"], card["year"]):
                report.changed.append((card["card_number"],
                                       f"{tags.artist} - {tags.title} ({tags.year})"))

    if not new_cards:  # files that wouldn't get a card aren't worth a line then
        report.skipped, report.copies = [], []
    new = _convert_for_players(new, config.cache_dir, report)
    random.shuffle(new)
    number = store.next_card_number(deck_id)
    for content_hash, tags, path, kind in new:
        if store.song(content_hash) is None:  # a song of another deck keeps its file
            store.save_song(content_hash, song_path(path, music_folders), kind)
        report.created.append(store.add_card(
            deck_id, number, new_token(), content_hash, tags.year, tags.artist, tags.title,
            tags.album))
        number += 1
    report.created.sort(key=lambda card: card["card_number"])

    pictures.assign(store, deck, folder_of_pictures, by_year=config.pictures_by_year,
                    rebalance=rebalance,
                    replace_missing=replace_missing_pictures,
                    fallback=config.picture_any_year_fallback, excludes=picture_excludes,
                    new_ids={card["card_id"] for card in report.created},
                    notes=report.picture_notes)
    created = {card["card_id"]: card for card in store.cards(deck_id)}
    report.created = [created[card["card_id"]] for card in report.created]
    report.unplayable = unplayable(store, deck_id, music_folders)
    store.replace_skipped(report.skipped)
    store.log(deck_id, "scan", f"{len(report.created)} new, {len(report.existing)} existing, "
                               f"{len(report.skipped)} skipped, {len(report.moved)} moved")
    return report


def unplayable(store, deck_id: int, music_folders) -> list[tuple[int, str, str]]:
    """Cards that play (in the draft or a committed version) but whose song file is gone."""
    playing = {}
    for version in store.versions(deck_id):
        playing.update((card["content_hash"], card)
                       for card in store.version_cards(version["version_id"]))
    playing.update((card["content_hash"], card) for card in store.cards(deck_id))
    gone = []
    for content_hash, card in playing.items():
        path = store.song(content_hash)["path"]
        if not any(file.is_file() for file in song_files(path, music_folders)):
            gone.append((card["card_number"], describe(card), path))
    return sorted(gone)


def _follow_move(store, song: dict, path: Path, kind: str, music_folders,
                 report: ScanReport) -> None:
    """Point a known song at this file if its known file is gone or now holds other audio.

    Songs are shared by the decks, so the cards of every deck play the new file, whichever
    deck the scan was for. A song known by its full path while it is in a music folder
    (saved before songs were kept by their path inside the folder) is saved the new way,
    without a report.
    """
    stored = song_path(path, music_folders)
    if song["path"] == stored:
        return
    known = song_file(store, song, music_folders)
    if known is not None and not _same_file(known, path):
        return  # its known file still holds the song: this file is a copy
    store.save_song(song["content_hash"], stored, kind)
    if known is None:
        report.moved.append((song["path"], stored))


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False
