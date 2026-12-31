"""Songs: music files recognised by their audio, whatever their name, place or tags.

A song is the SHA-256 of its audio without tags (see audio.py), so moving, renaming or
retagging a file never makes it another song. The songs table remembers the file that
holds each song and that file's tags as last read.
"""

import contextlib
import json
import os
from pathlib import Path

from . import audio, db, tags
from .errors import UserError


def identify(store, path: Path, kind: str) -> str:
    """The audio hash of a file, remembered by path, size and modification time."""
    stat = Path(path).stat()
    cached = store.one("SELECT kind, content_hash FROM hash_cache "
                       "WHERE path_key = ? AND size = ? AND mtime_ns = ?",
                       (db.path_key(path), stat.st_size, stat.st_mtime_ns))
    if cached and cached["kind"] == kind:
        return cached["content_hash"]
    content_hash = audio.audio_hash(path, kind)
    store.run("REPLACE INTO hash_cache (path_key, size, mtime_ns, kind, content_hash) "
              "VALUES (?, ?, ?, ?, ?)",
              (db.path_key(path), stat.st_size, stat.st_mtime_ns, kind, content_hash))
    return content_hash


def holds(store, path: Path, kind: str, content_hash: str) -> bool:
    """Does the file at path hold this song's audio?"""
    try:
        return Path(path).is_file() and identify(store, path, kind) == content_hash
    except (OSError, audio.AudioError):
        return False


def cached_tags(store, path: Path) -> dict:
    """The tags of a music file for the admin page's lists, read again only when the
    file changes."""
    try:
        stat = path.stat()
    except OSError:
        return {**tags.read(path), "problem": "missing"}
    key = db.path_key(path)
    row = store.one("SELECT data FROM tag_cache WHERE path_key = ? AND size = ? AND "
                    "mtime_ns = ?", (key, stat.st_size, stat.st_mtime_ns))
    if row:
        return json.loads(row["data"])
    data = tags.read(path)
    store.run("REPLACE INTO tag_cache (path_key, size, mtime_ns, data) VALUES (?, ?, ?, ?)",
              (key, stat.st_size, stat.st_mtime_ns, json.dumps(data)))
    return data


def get(store, content_hash: str) -> dict | None:
    return store.one("SELECT * FROM songs WHERE content_hash = ?", (content_hash,))


def at_path(store, path) -> list[dict]:
    """The songs last seen in the file at path (usually one)."""
    return store.query("SELECT * FROM songs WHERE path_key = ?", (db.path_key(path),))


def _save(store, content_hash: str, path: Path, kind: str, found: dict, new: bool) -> None:
    stat = path.stat()
    values = {"path": str(path), "path_key": db.path_key(path), "kind": kind,
              "artist": found["artist"], "title": found["title"], "album": found["album"],
              "year": found["year"], "file_size": stat.st_size,
              "file_mtime_ns": stat.st_mtime_ns}
    if new:
        store.insert("songs", content_hash=content_hash, **values)
    else:
        store.update("songs", {"content_hash": content_hash}, **values)
    update_drafts(store, content_hash, found)


def update_drafts(store, content_hash: str, found: dict) -> None:
    """Drafts show a song's tags as they are now; committed versions keep theirs."""
    store.run("UPDATE version_cards SET year = ?, artist = ?, title = ?, album = ? "
              "WHERE card_id IN (SELECT card_id FROM cards WHERE content_hash = ?) "
              "AND version_id IN (SELECT version_id FROM versions WHERE status = 'draft')",
              (found["year"], found["artist"], found["title"], found["album"], content_hash))


def of_file(store, path: Path) -> dict:
    """The song in a file, saved with the file's tags. A file with the audio of a song
    whose file is still there is a copy: the song keeps its file. Raises UserError when
    the file can't be a song."""
    opened = tags.open_audio(path)
    if opened[0] is None:
        raise UserError(f"song.{opened[1]}", f"{path}: {opened[2]}", path=str(path))
    audio_file, kind = opened
    try:
        content_hash = identify(store, path, kind)
    except (OSError, audio.AudioError) as exc:
        raise UserError("song.damaged", f"{path}: damaged {kind} file: {exc}",
                        path=str(path)) from None
    song = get(store, content_hash)
    if song is not None and song["path"] != str(path) and \
            holds(store, Path(song["path"]), song["kind"], content_hash):
        return song  # a copy: the song stays with its file
    _save(store, content_hash, Path(path), kind, tags.tags_of(audio_file), new=song is None)
    return get(store, content_hash)


def refresh(store, content_hashes) -> dict[str, str]:
    """Read again the tags of the songs whose file changed since they were last read.
    Returns the songs that can't play, with why: 'missing' (no file) or 'changed' (the
    file holds other audio now)."""
    problems = {}
    for content_hash in content_hashes:
        song = get(store, content_hash)
        if song is None:
            problems[content_hash] = "missing"
            continue
        path = Path(song["path"])
        try:
            stat = path.stat()
        except OSError:
            problems[content_hash] = "missing"
            continue
        if (stat.st_size, stat.st_mtime_ns) == (song["file_size"], song["file_mtime_ns"]):
            continue
        opened = tags.open_audio(path)
        if opened[0] is None or not holds(store, path, opened[1], content_hash):
            problems[content_hash] = "changed"
            continue
        _save(store, content_hash, path, opened[1], tags.tags_of(opened[0]), new=False)
    return problems


def write_tags(store, path: Path, changes: dict) -> dict:
    """Write tags into a music file, keep the old ones to undo it, and update the song.
    Returns the file's tags afterwards."""
    before = tags.read(path)
    if before["problem"]:
        raise UserError("tags.unusable", f"{path}: {before['message']}", path=str(path))
    changes = tags.clean(changes)
    old = {name: before[name] for name in changes}
    after = tags.write(path, changes)
    opened = tags.open_audio(path)
    content_hash = identify(store, path, opened[1]) if opened[0] is not None else None
    store.insert("tag_edits", path=str(path), content_hash=content_hash, created_at=db.now(),
                 old_tags=json.dumps(old), new_tags=json.dumps(changes))
    song = get(store, content_hash) if content_hash else None
    if song is not None and song["path"] == str(path):
        _save(store, content_hash, path, opened[1], after, new=False)
    return after


def tag_edits(store, limit: int = 50) -> list[dict]:
    rows = store.query("SELECT * FROM tag_edits ORDER BY edit_id DESC LIMIT ?", (limit,))
    for row in rows:
        row["old_tags"], row["new_tags"] = json.loads(row["old_tags"]), \
            json.loads(row["new_tags"])
    return rows


def undo_tag_edit(store, edit_id: int) -> dict:
    """Write back the tags an edit replaced. Returns the file's tags afterwards."""
    edit = store.one("SELECT * FROM tag_edits WHERE edit_id = ?", (edit_id,))
    if edit is None:
        raise UserError("tags.no_edit", f"there is no tag edit {edit_id}", id=edit_id)
    if edit["undone_at"]:
        raise UserError("tags.undone", f"tag edit {edit_id} was undone already", id=edit_id)
    path = Path(edit["path"])
    if not path.is_file():
        raise UserError("tags.file_gone", f"{path} isn't there any more", path=str(path))
    old = json.loads(edit["old_tags"])
    restore = {name: value for name, value in old.items() if value is not None}
    removed = [name for name, value in old.items() if value is None]
    if any(name != "album" for name in removed):  # a tag the file didn't have: can't be empty
        raise UserError("tags.cant_undo", f"the file had no {', '.join(removed)} before; "
                        f"edit the tags instead", path=str(path))
    if "album" in removed:
        restore["album"] = ""
    after = write_tags(store, path, restore)
    store.run("UPDATE tag_edits SET undone_at = ? WHERE edit_id = ?", (db.now(), edit_id))
    return after


def gone(store) -> set[str]:
    """The songs on the cards of any version whose file is gone."""
    rows = store.query("SELECT DISTINCT s.content_hash, s.path FROM version_cards vc "
                       "JOIN cards c ON c.card_id = vc.card_id "
                       "JOIN songs s ON s.content_hash = c.content_hash")
    return {row["content_hash"] for row in rows if not Path(row["path"]).is_file()}


def relink(config, library, folders, wanted: set[str], progress=None, cancelled=None,
           lock=None) -> list:
    """Look in folders for the songs whose file is gone (wanted: their hashes), and point
    each one found at its new file. Returns (old path, new path) per song found. Each
    file is its own transaction, under lock when given."""
    found = []
    paths = [path for folder in folders for path in library.walk(folder, "music")]
    wanted = set(wanted)
    for index, path in enumerate(paths):
        if not wanted or (cancelled and cancelled()):
            break
        if progress:
            progress(index, len(paths))
        with lock or contextlib.nullcontext(), db.opened(config) as store:
            opened = tags.open_audio(path)
            if opened[0] is None:
                continue
            try:
                content_hash = identify(store, path, opened[1])
            except (OSError, audio.AudioError):
                continue
            if content_hash in wanted:
                old = get(store, content_hash)["path"]
                _save(store, content_hash, path, opened[1], tags.tags_of(opened[0]), new=False)
                found.append((old, str(path)))
                wanted.discard(content_hash)
    if progress:
        progress(len(paths), len(paths))
    return found


def file_info(path) -> dict | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return {"size": stat.st_size, "mtime": int(stat.st_mtime)}
