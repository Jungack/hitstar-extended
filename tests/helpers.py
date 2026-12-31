"""Builders for test files and decks: extra tags on copies of the test songs, Ogg Opus,
decks made from the test data.

test-data/ is read-only: every helper writes a new file under a pytest tmp_path.
"""

import contextlib
import random
import shutil
import socket
import struct
import threading
import time
from pathlib import Path

import uvicorn
from mutagen.ogg import OggPage

from hitstar_extended import audio, db, decks

TEST_DATA = Path(__file__).resolve().parents[1] / "test-data"
MUSIC = TEST_DATA / "music"
MUSIC_LATER = TEST_DATA / "music-later"
PICTURES = TEST_DATA / "pictures"

MP3 = MUSIC / "Hollow Pines/Static Season/01 Paper Planes Over Lisbon.mp3"
FLAC = MUSIC / "Grauwerk/Betonblumen/01. Regen über Köln.flac"
OGG = MUSIC / "Café Électrique/Rue des Ondes/03 Boulevard Binaire.ogg"
M4A = MUSIC / "Café Électrique/Rue des Ondes/01 Les Néons de Minuit.m4a"

SECRET = "Secret Spoiler 1999"  # tag text that must never reach a player

# Every test song with artist, title and year (the Singles folder's song has no year).
GOOD_MUSIC = ("music/Café Électrique", "music/Grauwerk", "music/Hollow Pines",
              "music/Mira Solenne", "music/Neon Avenue", "music/The Paper Comets")
GOOD_SONGS = 18  # songs in GOOD_MUSIC


def copy(src: Path, dest_dir: Path, name: str | None = None) -> Path:
    dest = Path(dest_dir) / (name or src.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    return dest


def copy_tree(src: Path, dest: Path) -> Path:
    """Copy a folder of the read-only test data as a writable folder."""
    for path in sorted(Path(src).rglob("*")):
        target = Path(dest) / path.relative_to(src)
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    Path(dest).mkdir(parents=True, exist_ok=True)
    return Path(dest)


def synchsafe(n: int) -> bytes:
    return bytes(((n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F))


def id3v2_tag(text: str = SECRET, footer: bool = False) -> bytes:
    """An ID3v2.4 tag with one title frame, optionally with a footer (for appending)."""
    body = b"\x03" + text.encode()
    frame = b"TIT2" + synchsafe(len(body)) + b"\x00\x00" + body
    flags = b"\x10" if footer else b"\x00"
    tag = b"ID3\x04\x00" + flags + synchsafe(len(frame)) + frame
    if footer:
        tag += b"3DI\x04\x00" + flags + synchsafe(len(frame))
    return tag


def id3v23_tag(frames: dict[str, str]) -> bytes:
    """An ID3v2.3 tag with Latin-1 text frames, e.g. {"TYER": "2011", "TORY": "1972"}."""
    body = b""
    for frame_id, text in frames.items():
        data = b"\x00" + text.encode("latin-1")
        body += frame_id.encode() + struct.pack(">I", len(data)) + b"\x00\x00" + data
    return b"ID3\x03\x00\x00" + synchsafe(len(body)) + body


def id3v1_tag(text: str = SECRET) -> bytes:
    return b"TAG" + text.encode().ljust(30, b"\x00")[:30] + bytes(94) + b"\xff"


def apev2_tag(text: str = SECRET) -> bytes:
    value = text.encode()
    item = struct.pack("<II", len(value), 0) + b"Title\x00" + value
    size = len(item) + 32

    def block(flags: int) -> bytes:
        return b"APETAGEX" + struct.pack("<IIII", 2000, size, 1, flags) + bytes(8)

    return block(0xA0000000) + item + block(0x80000000)


def lyrics3v2_tag(text: str = SECRET) -> bytes:
    field = b"LYR" + b"%05d" % len(text) + text.encode()
    body = b"LYRICSBEGIN" + b"IND00002" + b"11" + field
    return body + b"%06d" % len(body) + b"LYRICS200"


def lyrics3v1_tag(text: str = SECRET) -> bytes:
    return b"LYRICSBEGIN" + text.encode() + b"LYRICSEND"


def mp3_frames() -> bytes:
    """The MPEG frames of the test MP3, without any tag."""
    return audio.parse(MP3.read_bytes(), "mp3")[0]


def write_opus(path: Path, packets: int = 50, comments: dict | None = None,
               serial: int = 0x1234, channels: int = 1) -> Path:
    """A small Ogg Opus file: 20 ms packets of silence (one TOC byte each)."""
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, channels, 312, 48000, 0, 0)
    vendor = b"test encoder"
    items = [f"{k}={v}".encode() for k, v in (comments or {}).items()]
    tags = b"OpusTags" + struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(items))
    for item in items:
        tags += struct.pack("<I", len(item)) + item

    pages = []
    first = OggPage()
    first.first, first.packets = True, [head]
    pages.append(first)
    pages += OggPage.from_packets([tags], sequence=1)
    sequence = pages[-1].sequence + 1
    for start in range(0, packets, 10):
        page = OggPage()
        page.sequence = sequence
        page.packets = [b"\xf8"] * min(10, packets - start)
        page.position = 312 + 960 * (start + len(page.packets))
        sequence += 1
        pages.append(page)
    pages[-1].last = True
    for page in pages:
        page.serial = serial
    path.write_bytes(b"".join(page.write() for page in pages))
    return path


def writable_copy(src: Path, dest: Path) -> Path:
    """A copy of read-only test data that tests may change (tags, moves)."""
    return copy_tree(src, dest)


def new_deck(config, name="Family", music=GOOD_MUSIC, photos=("pictures",), commit=False,
             seed=1) -> dict:
    """A deck whose draft has the songs and photos of these library folders (relative to
    the first library folder); committed with commit. Returns deck and version rows."""
    root = Path(config.library_folders[0])
    with db.opened(config) as store:
        deck = decks.create_deck(store, config, name)
        draft = decks.draft(store, deck["deck_id"])
    random.seed(seed)
    songs = decks.add_files(config, draft["version_id"], "music", [root / m for m in music])
    pictures = decks.add_files(config, draft["version_id"], "photos",
                               [root / p for p in photos])
    version = draft
    if commit:
        with db.opened(config) as store:
            version = decks.commit(store, config, decks.version(store, draft["version_id"]),
                                   rng=random.Random(seed))["version"]
    return {"deck": deck, "version": version, "songs": songs, "photos": pictures}


def cards_of(config, version_id) -> list[dict]:
    with db.opened(config) as store:
        return decks.card_rows(store, version_id)


@contextlib.contextmanager
def serving(app, **options):
    """Run a web app on a free local port in a thread (uvicorn options as given); yields
    its address and stops it at the end."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", **options))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("the test server did not start")
            time.sleep(0.05)
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(timeout=20)
        sock.close()
