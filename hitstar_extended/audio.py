"""Audio files: what identifies a song, and the file the player gets.

Supported formats, stored per song as its "kind", and what players get:

    mp3   MPEG audio layer III    the same, without tags    audio/mpeg
    flac  FLAC                    the same, without tags    audio/flac
    m4a   MP4 with AAC            the same, without tags    audio/mp4
    ogg   Ogg Vorbis              converted to M4A (AAC)    audio/mp4
    opus  Ogg Opus                converted to M4A (AAC)    audio/mp4

Ogg is converted because iPhones play it only from iOS 18.4 on. The ffmpeg
that does it comes with the imageio-ffmpeg package.

One parser per format serves two jobs:

- A song's identity is the SHA-256 of its audio data alone, without any tags,
  so retagging, moving or renaming a file never turns it into a new song.
- Players get a copy that keeps only what playback needs, so no tag reaches a
  phone before Reveal: ID3v1 and ID3v2 (also repeated or appended), APEv2,
  Lyrics3, Vorbis comments, FLAC pictures, MP4 metadata boxes and encoding dates.
"""

import hashlib
import io
import os
import struct
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from mutagen.flac import FLAC
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4
from mutagen.ogg import OggPage
from mutagen.ogg import error as OggError
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

SERVED_AS = {"mp3": "mp3", "flac": "flac", "m4a": "m4a", "ogg": "m4a", "opus": "m4a"}
MEDIA_TYPES = {"mp3": "audio/mpeg", "flac": "audio/flac", "m4a": "audio/mp4"}
AAC_BITRATE = "192k"


class AudioError(ValueError):
    """The file can't be read well enough to play it without its tags."""


def kind_of(audio) -> str | None:
    """The kind of a file opened with mutagen.File, or None if players can't use it."""
    if isinstance(audio, MP3):
        return "mp3" if audio.info.layer == 3 else None
    if isinstance(audio, FLAC):
        return "flac"
    if isinstance(audio, MP4):
        return "m4a" if (audio.info.codec or "").startswith("mp4a") else None
    if isinstance(audio, OggVorbis):
        return "ogg"
    if isinstance(audio, OggOpus):
        return "opus"
    return None


def parse(data: bytes, kind: str) -> tuple[bytes, str]:
    """Return the file without its tags, and the hash that identifies its audio."""
    clean, audio_parts = _PARSERS[kind](data, kind)
    digest = hashlib.sha256()
    for part in audio_parts:
        digest.update(part)
    return clean, digest.hexdigest()


def audio_hash(path: Path, kind: str) -> str:
    return parse(Path(path).read_bytes(), kind)[1]


def player_file(sources, kind: str, content_hash: str, cache_dir: Path) -> Path:
    """The file players get for a song, made the first time it is played, then cached.

    It is the song without tags, in a format every phone plays (see SERVED_AS), made
    from the first of sources (the places its file can be) that holds the song's audio.
    It is written under a unique temporary name and then renamed, so two phones
    playing the same new song at once can't break each other's copy.
    """
    out = Path(cache_dir) / "audio" / f"{content_hash}.{SERVED_AS[kind]}"
    if out.is_file():
        return out
    problems = []
    for src in sources:
        try:
            clean, digest = parse(Path(src).read_bytes(), kind)
        except (OSError, AudioError) as exc:
            problems.append(str(exc))
            continue
        if digest == content_hash:
            break
        problems.append(f"{src} holds other audio than this card's song")
    else:
        raise AudioError("; ".join(problems) or "no music folder to look in")
    out.parent.mkdir(parents=True, exist_ok=True)
    if SERVED_AS[kind] != kind:
        clean = _to_m4a(clean, out.parent)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(clean)
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return out


def _to_m4a(ogg: bytes, folder: Path) -> bytes:
    """Tag-free Ogg Vorbis or Opus as tag-free M4A (AAC), converted by ffmpeg."""
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".m4a.tmp")
    os.close(fd)
    try:
        try:
            command = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-hide_banner",
                       "-loglevel", "error", "-f", "ogg", "-i", "pipe:0", "-map", "0:a:0",
                       "-map_metadata", "-1", "-map_chapters", "-1", "-c:a", "aac",
                       "-b:a", AAC_BITRATE, "-fflags", "+bitexact", "-flags:a", "+bitexact",
                       "-movflags", "+faststart", "-f", "mp4", "-y", tmp]
            result = subprocess.run(command, input=ogg, capture_output=True, timeout=600,
                                    check=False)  # the return code is read below
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            raise AudioError(f"can't convert Ogg to M4A: {exc}") from None
        if result.returncode:
            lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
            raise AudioError(f"ffmpeg: {lines[-1] if lines else 'failed'}")
        return parse(Path(tmp).read_bytes(), "m4a")[0]  # blank whatever the encoder wrote
    finally:
        os.unlink(tmp)


# --- tags that can sit before or after the audio of any file ---------------------------

def _synchsafe(four: bytes) -> int:
    return (four[0] << 21) | (four[1] << 14) | (four[2] << 7) | four[3]


def _skip_id3v2(data: bytes, pos: int = 0) -> int:
    """Position after the ID3v2 tags at pos (some files carry several)."""
    while data[pos:pos + 3] == b"ID3" and len(data) >= pos + 10:
        size = data[pos + 6:pos + 10]
        if any(b & 0x80 for b in size):
            break
        footer = 10 if data[pos + 5] & 0x10 else 0
        pos += 10 + _synchsafe(size) + footer
    return min(pos, len(data))


def _audio_end(data: bytes) -> int:
    """Where the audio ends: before ID3v1, APEv2, Lyrics3 and appended ID3v2 tags."""
    end = len(data)

    def tail(n: int) -> bytes:
        return data[end - n:end] if end >= n else b""

    while True:
        if tail(128)[:3] == b"TAG":  # ID3v1, maybe with an extended TAG+ block before it
            end -= 128
            if tail(227)[:4] == b"TAG+":
                end -= 227
        elif tail(32)[:8] == b"APETAGEX":
            size, _items, flags = struct.unpack("<III", tail(32)[12:24])
            total = size + (32 if flags & 0x80000000 else 0)
            if not 32 <= total <= end:
                raise AudioError("damaged APE tag")
            end -= total
        elif tail(9) == b"LYRICS200":
            size = tail(15)[:6]
            start = end - 15 - int(size) if size.isdigit() else -1
            if start < 0 or data[start:start + 11] != b"LYRICSBEGIN":
                raise AudioError("damaged Lyrics3 tag")
            end = start
        elif tail(9) == b"LYRICSEND":
            start = data.rfind(b"LYRICSBEGIN", max(0, end - 5200), end)
            if start < 0:
                raise AudioError("damaged Lyrics3 tag")
            end = start
        elif tail(10)[:3] == b"3DI":  # footer of an ID3v2 tag appended at the end
            start = end - 20 - _synchsafe(tail(4))
            if start < 0 or data[start:start + 3] != b"ID3":
                raise AudioError("damaged appended ID3v2 tag")
            end = start
        else:
            return end


# --- MP3: keep the MPEG audio frames and nothing else ----------------------------------

_MPEG_KBPS = {  # (MPEG-1?, layer) -> bitrate for header index 1..14
    (True, 1): (32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (True, 2): (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (True, 3): (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (False, 1): (32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (False, 2): (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (False, 3): (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_MPEG_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
_CHAIN = 4  # frames in a row that make a frame sync trustworthy


def _mpeg_frame(data: bytes, pos: int):
    """(length, stream signature) of the MPEG audio frame at pos, or None."""
    if data[pos:pos + 1] != b"\xff" or len(data) < pos + 4 or data[pos + 1] & 0xE0 != 0xE0:
        return None
    b1, b2 = data[pos + 1], data[pos + 2]
    version = (b1 >> 3) & 3          # 3 = MPEG-1, 2 = MPEG-2, 0 = MPEG-2.5
    layer = 4 - ((b1 >> 1) & 3)      # 4 = reserved
    bitrate_index, rate_index = b2 >> 4, (b2 >> 2) & 3
    if version == 1 or layer == 4 or bitrate_index in (0, 15) or rate_index == 3:
        return None
    mpeg1 = version == 3
    bitrate = _MPEG_KBPS[(mpeg1, layer)][bitrate_index - 1] * 1000
    rate = _MPEG_RATES[version][rate_index]
    padding = (b2 >> 1) & 1
    if layer == 1:
        length = (12 * bitrate // rate + padding) * 4
    elif layer == 3 and not mpeg1:
        length = 72 * bitrate // rate + padding
    else:
        length = 144 * bitrate // rate + padding
    return length, (version, layer, rate_index)


def _frame_chain_start(data: bytes, pos: int, end: int, signature=None):
    """First position from pos where a chain of consistent frames begins."""
    while (pos := data.find(b"\xff", pos, end)) >= 0:
        first = _mpeg_frame(data, pos)
        if first and signature in (None, first[1]):
            at, count = pos, 0
            while count < _CHAIN and at < end:
                frame = _mpeg_frame(data, at)
                if not frame or frame[1] != first[1] or at + frame[0] > end:
                    break
                at, count = at + frame[0], count + 1
            if count == _CHAIN or (count and at == end):
                return pos
        pos += 1
    return None


def _parse_mp3(data: bytes, kind: str):
    end = _audio_end(data)
    pos = _frame_chain_start(data, _skip_id3v2(data), end)
    if pos is None:
        raise AudioError("no MPEG audio frames found")
    signature = _mpeg_frame(data, pos)[1]
    spans: list[list[int]] = []
    while pos is not None:
        while (frame := _mpeg_frame(data, pos)) and frame[1] == signature \
                and pos + frame[0] <= end:
            if spans and spans[-1][1] == pos:
                spans[-1][1] += frame[0]
            else:
                spans.append([pos, pos + frame[0]])
            pos += frame[0]
        # Anything else (a tag, junk) ends the chain: look for the next frames.
        pos = _frame_chain_start(data, pos, end, signature)
    clean = b"".join(data[a:b] for a, b in spans)
    return clean, [clean]


# --- FLAC: keep STREAMINFO, the seek table and the audio frames ------------------------

_FLAC_KEEP = (0, 3)  # STREAMINFO, SEEKTABLE; drops comments, pictures, cue sheets ...


def _parse_flac(data: bytes, kind: str):
    pos = _skip_id3v2(data)
    if data[pos:pos + 4] != b"fLaC":
        raise AudioError("not a FLAC stream")
    pos += 4
    blocks = []
    while True:
        if pos + 4 > len(data):
            raise AudioError("damaged FLAC metadata")
        last, block_type = data[pos] & 0x80, data[pos] & 0x7F
        size = int.from_bytes(data[pos + 1:pos + 4], "big")
        if block_type in _FLAC_KEEP:
            blocks.append((block_type, data[pos + 4:pos + 4 + size]))
        pos += 4 + size
        if last:
            break
    end = _audio_end(data)
    if not blocks or blocks[0][0] != 0 or len(blocks[0][1]) != 34 or pos >= end:
        raise AudioError("damaged FLAC metadata")
    header = bytearray(b"fLaC")
    for index, (block_type, body) in enumerate(blocks):
        header.append(block_type | (0x80 if index == len(blocks) - 1 else 0))
        header += len(body).to_bytes(3, "big") + body
    audio = data[pos:end]
    return bytes(header) + audio, [audio]


# --- Ogg Vorbis and Ogg Opus: replace the comment packet -------------------------------

_OGG_HEADERS = {
    "ogg": (b"\x01vorbis", b"\x03vorbis", b"\x05vorbis"),
    "opus": (b"OpusHead", b"OpusTags"),
}


def _parse_ogg(data: bytes, kind: str):
    stream = io.BytesIO(data)
    stream.seek(_skip_id3v2(data))
    pages = []
    while True:
        try:
            pages.append(OggPage(stream))
        except (EOFError, OggError):  # the end, or junk appended after the last page
            break
    if not pages:
        raise AudioError("not an Ogg stream")
    if any(page.serial != pages[0].serial for page in pages):
        raise AudioError("Ogg files with more than one stream are not supported")

    signatures = _OGG_HEADERS[kind]
    for count in range(1, len(pages) + 1):
        if pages[count - 1].complete:
            try:
                headers = OggPage.to_packets(pages[:count])
            except ValueError as exc:
                raise AudioError(f"damaged Ogg stream: {exc}") from None
            if len(headers) >= len(signatures):
                break
    else:
        raise AudioError("incomplete Ogg headers")
    audio_pages = pages[count:]
    if len(headers) > len(signatures) or not audio_pages or audio_pages[0].continued:
        raise AudioError("unexpected Ogg page layout")
    if not all(packet.startswith(sig) for packet, sig in zip(headers, signatures, strict=True)):
        raise AudioError(f"not an Ogg {'Vorbis' if kind == 'ogg' else 'Opus'} stream")

    # Replace the comment packet by an empty one: no encoder name, no comments.
    empty = signatures[1] + struct.pack("<II", 0, 0)
    if kind == "ogg":
        empty += b"\x01"  # Vorbis framing bit

    first = OggPage()
    first.first, first.serial, first.packets = True, pages[0].serial, [headers[0]]
    rest = OggPage.from_packets([empty, *headers[2:]], sequence=1)
    for page in rest:
        page.serial = first.serial
    for sequence, page in enumerate(audio_pages, start=1 + len(rest)):
        page.sequence = sequence
    clean = b"".join(page.write() for page in (first, *rest, *audio_pages))
    audio_parts = [headers[0], *headers[2:], *(p for page in audio_pages for p in page.packets)]
    return clean, audio_parts


# --- MP4: blank out metadata boxes in place, so all offsets stay valid -----------------

_MP4_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf",
                   b"mvex", b"moof", b"traf"}
_MP4_METADATA = {b"udta", b"meta", b"ilst", b"uuid", b"ID32", b"XMP_",
                 b"free", b"skip", b"wide"}  # padding boxes may hold old tags
_MP4_DATED = {b"mvhd", b"tkhd", b"mdhd"}   # creation and modification times


def _mp4_boxes(data: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size, box_type = struct.unpack_from(">I4s", data, pos)
        header = 8
        if size == 1 and pos + 16 <= end:
            size, header = struct.unpack_from(">Q", data, pos + 8)[0], 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            raise AudioError("damaged MP4 box structure")
        yield box_type, pos, pos + header, pos + size
        pos += size


def _parse_mp4(data: bytes, kind: str):
    out = bytearray(data)
    audio = []

    def clean_boxes(start: int, end: int, top: bool) -> None:
        for box_type, box, body, box_end in _mp4_boxes(data, start, end):
            if box_type in _MP4_METADATA:
                out[box + 4:box + 8] = b"free"
                out[body:box_end] = bytes(box_end - body)
            elif box_type in _MP4_CONTAINERS:
                clean_boxes(body, box_end, top=False)
            elif box_type in _MP4_DATED and body < box_end:
                times = 16 if data[body] == 1 else 8
                out[body + 4:body + 4 + times] = bytes(times)
            elif box_type == b"mdat" and top:
                audio.append(data[body:box_end])

    end = _audio_end(data)
    clean_boxes(0, end, top=True)
    if not audio:
        raise AudioError("no audio data in MP4 file")
    return bytes(out[:end]), audio


_PARSERS = {"mp3": _parse_mp3, "flac": _parse_flac, "m4a": _parse_mp4,
            "ogg": _parse_ogg, "opus": _parse_ogg}
