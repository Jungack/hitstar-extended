"""Bringing a database of hitstar-extended 1 (schema 2) up to date (schema 3).

Every printed card keeps working: decks keep their names, versions their labels (v1,
v2 ...), names and dates, and cards their numbers, QR codes, text and photos.

- Songs were remembered by their path inside music_folders, photos by their path inside
  the deck's pictures folder: both become full paths, with the config's music_folders
  and pictures_folder (or the deck's own pictures folder).
- A version's photos are the photos in its deck's pictures folder, as in version 1, and
  every photo its cards show. What each photo file holds is noted (its SHA-256), so the
  photos may move afterwards: 'photos relink' finds them again.
- Version 1's draft (the cards as they were last changed): when it has the same cards as
  the latest version, it is left out. When it has cards that no version has (made by
  'scan' or 'batch', maybe printed: they play), it is committed as the next version, so
  they keep playing. Otherwise it becomes the deck's draft.
- Song tags are read from the song files that are there; for the others the latest card
  text stands in.

For SQLite a copy of the database is made first (cards.db.before-2.0); everything happens
in one transaction. For MariaDB, back the database up yourself first (mariadb-dump).
"""

import os
import re
import sqlite3
from fnmatch import fnmatchcase
from pathlib import Path

from . import db, files, photos, tags
from .decks import COMMITTED, DRAFT
from .files import Library

OLD_TABLES = ("songs", "decks", "cards", "versions", "version_cards", "skipped")
_PARKED = "_v2old"  # old tables are renamed with this suffix while the new ones fill


class MigrationError(RuntimeError):
    pass


def backup_path(config) -> Path:
    path = Path(f"{config.db_path}.before-2.0")
    count = 1
    while path.exists():
        count += 1
        path = Path(f"{config.db_path}.before-2.0-{count}")
    return path


def _excluded(path: Path, folder: Path, patterns) -> bool:
    """Version 1's picture_excludes: a pattern matches the name, the path inside the
    folder, or the full path when it starts with /; case doesn't matter."""
    inside = path.relative_to(folder).as_posix()
    for pattern in patterns:
        names = [path.name, inside, f"/{inside}"] + ([path.as_posix()]
                                                    if pattern.startswith("/") else [])
        if any(fnmatchcase(name.casefold(), pattern.casefold()) for name in names):
            return True
    return False


def _folder_photos(folder: Path, excludes) -> list[Path]:
    if not folder.is_dir():
        return []
    found = []
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            path = Path(root) / name
            if not name.startswith(".") and files.is_photo_file(path) and \
                    not _excluded(path, folder, excludes):
                found.append(path)
    return found


def _old_settings(config):
    """The settings of every migrated version: the config's, as version 1 printed with."""
    return config.new_deck_settings().validate()


def plan(store, config) -> dict:
    """Everything the migration will write, worked out from the old tables."""
    old = {name: store.query(f"SELECT * FROM {name}") for name in OLD_TABLES
           if name in store.tables()}
    settings = _old_settings(config)

    # Songs: full paths, and tags from the files where they are.
    text_of = {}  # song -> the latest card text (version rows first, then the draft)
    for row in sorted(old["version_cards"], key=lambda r: r["version_id"]):
        text_of[row["content_hash"]] = row
    for row in old["cards"]:
        text_of[row["content_hash"]] = row
    song_rows, missing_songs = [], []
    played = {row["content_hash"] for row in old["cards"] + old["version_cards"]}
    relative = [row["path"] for row in old["songs"] if not os.path.isabs(row["path"])]
    if relative and not config.music_folders:
        raise MigrationError(
            f"{len(relative)} song(s) are known by their path inside the music folder (for "
            f"example {relative[0]}), but the config has no music_folders. Put back the "
            f"music_folders setting of version 1, then run migrate again.")
    for row in old["songs"]:
        path = _song_file(row["path"], config.music_folders)
        found = tags.read(path) if path.is_file() else None
        if found is None or found["problem"]:
            if not path.is_file() and row["content_hash"] in played:
                missing_songs.append(str(path))  # songs no card has don't matter
            card = text_of.get(row["content_hash"], {})
            found = {name: card.get(name) for name in ("artist", "title", "album", "year")}
            stat = None
        else:
            stat = path.stat()
        song_rows.append({"content_hash": row["content_hash"], "path": str(path),
                          "path_key": db.path_key(path), "kind": row["kind"],
                          "artist": found["artist"], "title": found["title"],
                          "album": found["album"], "year": found["year"],
                          "file_size": stat.st_size if stat else None,
                          "file_mtime_ns": stat.st_mtime_ns if stat else None})

    photo_rows: dict[str, dict] = {}  # full path -> row

    def photo(path: Path, folder: Path) -> str:
        key = str(path)
        if key not in photo_rows:
            year, source = photos.detect_year(path, Library([folder])) if path.is_file() \
                else photos.year_from_path(path, Library([folder]))
            photo_rows[key] = {"path": key, "path_key": db.path_key(path), "year": year,
                               "year_source": source}
        return key

    decks_plan = []
    for deck in sorted(old["decks"], key=lambda r: r["deck_id"]):
        folder = Path(deck["picture_folder"] or config.pictures_folder)
        pool = [photo(path, folder) for path in _folder_photos(folder,
                                                                config.picture_excludes)]

        def picture(name, folder=folder):
            return photo(folder / name, folder) if name else None

        cards = {}  # token -> card
        versions = sorted((v for v in old["versions"] if v["deck_id"] == deck["deck_id"]),
                          key=lambda v: v["version_id"])
        rows_of = {v["version_id"]: [r for r in old["version_cards"]
                                     if r["version_id"] == v["version_id"]] for v in versions}
        draft_rows = [r for r in old["cards"] if r["deck_id"] == deck["deck_id"]]
        for row in [r for v in versions for r in rows_of[v["version_id"]]] + draft_rows:
            cards[row["token"]] = {"token": row["token"], "card_number": row["card_number"],
                                   "content_hash": row["content_hash"],
                                   "created_at": row.get("created_at") or deck["created_at"]}
        planned, numbers = [], set()
        for v in versions:
            match = re.fullmatch(r"v(\d+)", v["label"])
            number = int(match.group(1)) if match else None
            if number is None or number in numbers:
                number = max(numbers, default=0) + 1
            numbers.add(number)
            active = [r for r in rows_of[v["version_id"]] if not r["deleted_at"]]
            planned.append({"number": number, "name": v["name"], "status": COMMITTED,
                            "created_at": v["created_at"], "committed_at": v["created_at"],
                            "rows": [_row(r, picture(r["picture"])) for r in active],
                            "why": None})
        active = [r for r in draft_rows if not r["deleted_at"]]
        draft = [_row(r, picture(r["picture"])) for r in active]
        latest = planned[-1]["rows"] if planned else []
        committed_tokens = {r["token"] for v in planned for r in v["rows"]}
        if _same(draft, latest) and (planned or not draft):
            if not planned:  # a deck without any cards: an empty draft to start from
                planned.append({"number": None, "name": None, "status": DRAFT,
                                "created_at": db.now(), "committed_at": None, "rows": [],
                                "why": "empty"})
        elif any(r["token"] not in committed_tokens for r in draft):
            planned.append({"number": max(numbers, default=0) + 1, "name": None,
                            "status": COMMITTED, "created_at": db.now(),
                            "committed_at": db.now(), "rows": draft, "why": "playing"})
        else:
            planned.append({"number": None, "name": None, "status": DRAFT,
                            "created_at": db.now(), "committed_at": None, "rows": draft,
                            "why": "changed"})
        for v in planned:
            used = [r["photo"] for r in v["rows"] if r["photo"]]
            v["pool"] = list(dict.fromkeys(pool + used))
        decks_plan.append({"deck": deck, "folder": str(folder), "cards": cards,
                           "versions": planned})
    missing_photos = sorted(path for path in photo_rows if not Path(path).is_file())
    return {"songs": song_rows, "photos": list(photo_rows.values()), "decks": decks_plan,
            "settings": settings, "missing_songs": sorted(missing_songs),
            "missing_photos": missing_photos}


def _song_file(path: str, music_folders) -> Path:
    if os.path.isabs(path):
        return Path(path)
    candidates = [Path(folder) / path for folder in music_folders]
    return next((c for c in candidates if c.is_file()),
                candidates[0] if candidates else Path(path))


def _row(row: dict, photo: str | None) -> dict:
    return {"token": row["token"], "photo": photo, "year": row["year"],
            "artist": row["artist"], "title": row["title"], "album": row["album"]}


def _same(a: list[dict], b: list[dict]) -> bool:
    def key(rows):
        return sorted((r["token"], r["photo"] or "", r["year"], r["artist"], r["title"],
                       r["album"] or "") for r in rows)
    return key(a) == key(b)


def describe(result: dict) -> list[str]:
    """What the migration does, in a few lines."""
    lines = [f"{len(result['songs'])} song(s), {len(result['photos'])} photo(s)."]
    for item in result["decks"]:
        deck = item["deck"]
        lines.append(f"Deck {deck['name']!r} (photos from {item['folder']}): "
                     f"{len(item['cards'])} card(s) with a QR code")
        for v in item["versions"]:
            label = f"v{v['number']}" if v["number"] else "draft"
            name = f" ({v['name']})" if v["name"] else ""
            why = {"playing": " - version 1's draft had cards no version has, so it is "
                              "committed: they keep playing",
                   "changed": " - version 1's draft, with changes to look at and commit",
                   "empty": " - empty draft"}.get(v["why"], "")
            lines.append(f"  {label}{name}: {len(v['rows'])} card(s), "
                         f"{len(v['pool'])} photo(s){why}")
    songs_gone = ("Song files not found (their cards can't play until the files are back "
                  "or found with 'songs relink')")
    photos_gone = "Photo files not found (printed without photo, Reveal shows no photo)"
    for title, paths in ((songs_gone, result["missing_songs"]),
                         (photos_gone, result["missing_photos"])):
        if paths:
            lines.append(f"{title}: {len(paths)}")
            lines += [f"  {path}" for path in paths[:20]]
            if len(paths) > 20:
                lines.append(f"  ... and {len(paths) - 20} more")
    return lines


def _recover(store) -> None:
    """A migration that stopped half way on MariaDB (where every change of tables counts
    at once): before the new schema version was saved, put the old tables back; after
    it, only the old tables are left to drop."""
    tables = store.tables()
    parked = [name for name in OLD_TABLES if f"{name}{_PARKED}" in tables]
    if not parked:
        return
    if store.schema == db.SCHEMA_VERSION:
        for name in parked:
            store.run(f"DROP TABLE {name}{_PARKED}")
        return
    for name in sorted(db.TABLE_NAMES - {"hash_cache", "deck_logs", "meta"}):
        if name in tables:
            store.run(f"DROP TABLE {name}")
    for name in parked:
        store.run(f"ALTER TABLE {name}{_PARKED} RENAME TO {name}")
    store.commit()


def migrate(config, check_only: bool = False, say=print) -> dict:
    """Convert the database; with check_only, only say what would happen."""
    store = db.open_store(config, allow_old=True)
    try:
        if store.backend == "mariadb":
            _recover(store)
        if store.schema == db.SCHEMA_VERSION:
            say("The database is up to date already: nothing to do.")
            return {"done": False}
        result = plan(store, config)
        for line in describe(result):
            say(line)
        if check_only:
            say("Nothing changed (--check).")
            return {"done": False, **result}
        backup = None
        if store.backend == "sqlite":
            backup = backup_path(config)
            target = sqlite3.connect(backup)
            try:
                store._conn.backup(target)
            finally:
                target.close()
            say(f"Copy of the old database: {backup}")
            store._conn.isolation_level = None  # one transaction, DDL included
            store.run("BEGIN IMMEDIATE")
        say("Writing the new database; every photo file is read once, which can take a "
            "minute ...")
        try:
            _write(store, result)
            if store.backend == "sqlite":
                store.run("COMMIT")
            else:
                store.commit()
        except BaseException:
            if store.backend == "sqlite":
                store.run("ROLLBACK")
            raise
        say("Done: the database is up to date. Every printed card keeps its QR code.")
        return {"done": True, "backup": backup, **result}
    finally:
        store.close()


def _write(store, result: dict) -> None:
    tables = store.tables()
    if store.backend == "mariadb":
        renames = ", ".join(f"{name} TO {name}{_PARKED}" for name in OLD_TABLES
                            if name in tables)
        store.run(f"RENAME TABLE {renames}")
    else:
        for name in OLD_TABLES:
            if name in tables:
                store.run(f"ALTER TABLE {name} RENAME TO {name}{_PARKED}")
    store.create_tables()
    for song in result["songs"]:
        store.insert("songs", **song)
    photo_ids = {row["path"]: store.insert("photos", **row) for row in result["photos"]}
    for path, photo_id in photo_ids.items():
        if Path(path).is_file():
            photos.remember(store, photo_id, Path(path))
    settings = result["settings"].to_json()
    for item in result["decks"]:
        deck = item["deck"]
        store.insert("decks", deck_id=deck["deck_id"], name=deck["name"],
                     created_at=deck["created_at"])
        card_ids = {}
        for token, card in item["cards"].items():
            card_ids[token] = store.insert("cards", deck_id=deck["deck_id"],
                                           content_hash=card["content_hash"],
                                           card_number=card["card_number"], token=token,
                                           created_at=card["created_at"])
        based_on = None
        for v in item["versions"]:
            version_id = store.insert("versions", deck_id=deck["deck_id"], number=v["number"],
                                      name=v["name"], status=v["status"], based_on=based_on,
                                      settings=settings, created_at=v["created_at"],
                                      committed_at=v["committed_at"])
            if v["status"] == COMMITTED:
                based_on = version_id
            for row in v["rows"]:
                store.insert("version_cards", version_id=version_id,
                             card_id=card_ids[row["token"]],
                             photo_id=photo_ids[row["photo"]] if row["photo"] else None,
                             pinned=0, year=row["year"], artist=row["artist"],
                             title=row["title"], album=row["album"])
            for path in v["pool"]:
                store.insert("version_photos", version_id=version_id,
                             photo_id=photo_ids[path])
        store.log(deck["deck_id"], "migrate", "brought up to date for hitstar-extended 2")
    store.run("UPDATE meta SET value = ? WHERE name = 'schema_version'", (db.SCHEMA_VERSION,))
    # On MariaDB the first DROP saves everything above at once (a change of tables
    # commits), so the new tables count together with the new schema version.
    for name in OLD_TABLES:
        if f"{name}{_PARKED}" in store.tables():
            store.run(f"DROP TABLE {name}{_PARKED}")
