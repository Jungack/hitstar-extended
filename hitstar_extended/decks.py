"""Decks and their versions: what the admin page and the command line do with them.

A deck has committed versions (v1, v2 ...) and at most one draft: the next version,
saved as it is changed. A new draft starts as a copy of the latest committed version
(or of one you choose): its songs, its photos, which photo goes with which song, and its
settings. Committing freezes the draft: its new cards get their numbers and QR codes,
and they play from then on. Cards of every committed version keep playing.

A deck has one card per song, made the first time the song is in one of its versions.
A song taken out and put back later gets its old card back: same number, same QR code,
and its old photo if it can still have it.
"""

import contextlib
import random
import secrets
from collections import Counter
from pathlib import Path

from . import db, matching, photos, songs, tags
from . import settings as card_settings
from .errors import Conflict, NotFound, UserError
from .files import Library, library_of, natural

DRAFT, COMMITTED = "draft", "committed"


def new_token() -> str:
    """The secret part of a card's QR code URL."""
    return secrets.token_urlsafe(16)


# --- decks -----------------------------------------------------------------------------

def deck(store, deck_id: int) -> dict:
    row = store.one("SELECT * FROM decks WHERE deck_id = ?", (deck_id,))
    if row is None:
        raise NotFound("deck.not_found", f"there is no deck {deck_id}", id=deck_id)
    return row


def deck_named(store, name: str) -> dict:
    row = store.one("SELECT * FROM decks WHERE name = ?", (name,))
    if row is None:
        raise NotFound("deck.no_name", f"there is no deck named {name!r}", name=name)
    return row


def decks(store) -> list[dict]:
    """Every deck with its latest version and whether it has a draft."""
    result = []
    for row in store.query("SELECT * FROM decks ORDER BY name"):
        latest_version = latest(store, row["deck_id"])
        row["latest"] = summary_row(store, latest_version) if latest_version else None
        draft_version = draft(store, row["deck_id"])
        row["draft"] = summary_row(store, draft_version) if draft_version else None
        row["versions"] = store.value("SELECT COUNT(*) AS n FROM versions WHERE deck_id = ? "
                                      "AND status = ?", (row["deck_id"], COMMITTED))
        result.append(row)
    return result


def create_deck(store, config, name: str) -> dict:
    """A new deck with an empty draft that has the config's settings."""
    name = db.check_name(name, "deck")
    if store.one("SELECT 1 AS x FROM decks WHERE name = ?", (name,)):
        raise Conflict("deck.exists", f"deck {name!r} already exists", name=name)
    deck_id = store.insert("decks", name=name, created_at=db.now())
    _insert_draft(store, deck_id, None, config.new_deck_settings())
    store.log(deck_id, "create", "created")
    return deck(store, deck_id)


def rename_deck(store, config, row: dict, new_name: str) -> dict:
    """Only the name changes, and the name of its folder of prints: cards, QR codes and
    versions stay as they are."""
    new_name = db.check_name(new_name, "deck")
    if new_name == row["name"]:
        return row
    if store.one("SELECT 1 AS x FROM decks WHERE name = ? AND deck_id <> ?",
                 (new_name, row["deck_id"])):
        raise Conflict("deck.exists", f"deck {new_name!r} already exists", name=new_name)
    _move_folder(config.output_dir / row["name"], config.output_dir / new_name)
    store.update("decks", {"deck_id": row["deck_id"]}, name=new_name)
    store.log(row["deck_id"], "rename", f"renamed from {row['name']!r}")
    return deck(store, row["deck_id"])


def delete_deck(store, row: dict) -> None:
    """The deck, its versions and its cards, for good: its QR codes stop playing. Its
    prints stay in the output folder."""
    ids = [v["version_id"] for v in store.query("SELECT version_id FROM versions "
                                                "WHERE deck_id = ?", (row["deck_id"],))]
    for version_id in ids:
        store.run("DELETE FROM version_cards WHERE version_id = ?", (version_id,))
        store.run("DELETE FROM version_photos WHERE version_id = ?", (version_id,))
    for table in ("versions", "cards", "deck_logs", "decks"):
        store.run(f"DELETE FROM {table} WHERE deck_id = ?", (row["deck_id"],))


def _move_folder(old: Path, new: Path) -> None:
    if not old.is_dir():
        return
    if new.exists() and not new.samefile(old):  # the same folder: only upper/lower case
        raise Conflict("folder.exists", f"can't rename the folder {old} to {new}: that "
                       f"folder exists already; move it away first", old=str(old),
                       new=str(new))
    try:
        old.rename(new)
    except OSError as exc:
        raise UserError("folder.rename", f"can't rename the folder {old} to {new}: {exc}",
                        old=str(old), new=str(new)) from None


# --- versions --------------------------------------------------------------------------

def label(version: dict) -> str:
    return f"v{version['number']}" if version["number"] is not None else "draft"


def folder_name(version: dict) -> str:
    """Its folder of prints: its name, or v1, v2 ..."""
    return version["name"] or label(version)


def _prepared(row: dict | None) -> dict | None:
    if row is not None:
        row["settings"] = card_settings.from_json(row["settings"])
        row["label"] = label(row)
    return row


def version(store, version_id: int) -> dict:
    row = _prepared(store.one("SELECT * FROM versions WHERE version_id = ?", (version_id,)))
    if row is None:
        raise NotFound("version.not_found", f"there is no version {version_id}", id=version_id)
    return row


def versions(store, deck_id: int) -> list[dict]:
    """The deck's versions, v1 first and the draft last, with their counts."""
    rows = store.query("SELECT * FROM versions WHERE deck_id = ? "
                       "ORDER BY number IS NULL, number", (deck_id,))
    return [summary_row(store, _prepared(row)) for row in rows]


def summary_row(store, row: dict) -> dict:
    row = dict(row)
    row["cards"] = store.value("SELECT COUNT(*) AS n FROM version_cards WHERE version_id = ?",
                               (row["version_id"],))
    row["photos"] = store.value("SELECT COUNT(*) AS n FROM version_photos "
                                "WHERE version_id = ?", (row["version_id"],))
    return row


def draft(store, deck_id: int) -> dict | None:
    return _prepared(store.one("SELECT * FROM versions WHERE deck_id = ? AND status = ?",
                               (deck_id, DRAFT)))


def latest(store, deck_id: int) -> dict | None:
    return _prepared(store.one("SELECT * FROM versions WHERE deck_id = ? AND status = ? "
                               "ORDER BY number DESC LIMIT 1", (deck_id, COMMITTED)))


def find_version(store, row: dict, ref: str | None) -> dict:
    """A version of the deck by 'draft', its label (v2), its number (2) or its name. Without
    ref: the draft if there is one, otherwise the latest committed version."""
    deck_id = row["deck_id"]
    if ref is None:
        found = draft(store, deck_id) or latest(store, deck_id)
        if found is None:
            raise NotFound("version.none", f"deck {row['name']!r} has no versions",
                           deck=row["name"])
        return found
    ref = str(ref).strip()
    if ref.casefold() == "draft":
        found = draft(store, deck_id)
        if found is None:
            raise NotFound("version.no_draft", f"deck {row['name']!r} has no draft: start "
                           f"one with 'version new'", deck=row["name"])
        return found
    number = ref[1:] if ref[:1] in "vV" and ref[1:].isdigit() else ref
    found = store.one("SELECT * FROM versions WHERE deck_id = ? AND (name = ? OR number = ?)",
                      (deck_id, ref, int(number) if number.isdigit() else -1))
    if found is None:
        raise NotFound("version.no_ref", f"deck {row['name']!r} has no version {ref!r}",
                       deck=row["name"], ref=ref)
    return _prepared(found)


def _insert_draft(store, deck_id: int, base: dict | None, settings) -> int:
    return store.insert("versions", deck_id=deck_id, number=None, name=None, status=DRAFT,
                        based_on=base["version_id"] if base else None,
                        settings=settings.to_json(), created_at=db.now(), committed_at=None)


def new_draft(store, config, row: dict, base: dict | None = None) -> dict:
    """Start the deck's next version as a copy of base (default: the latest committed
    version), with the songs' tags as they are now."""
    if draft(store, row["deck_id"]) is not None:
        raise Conflict("version.draft_exists", f"deck {row['name']!r} has a draft already: "
                       f"change it, commit it or discard it", deck=row["name"])
    base = base or latest(store, row["deck_id"])
    if base is not None and base["status"] != COMMITTED:
        raise UserError("version.base_draft", "a draft starts from a committed version")
    settings = base["settings"] if base else config.new_deck_settings()
    version_id = _insert_draft(store, row["deck_id"], base, settings)
    if base is not None:
        store.run("INSERT INTO version_cards (version_id, card_id, photo_id, pinned, year, "
                  "artist, title, album) SELECT ?, card_id, photo_id, pinned, year, artist, "
                  "title, album FROM version_cards WHERE version_id = ?",
                  (version_id, base["version_id"]))
        store.run("INSERT INTO version_photos (version_id, photo_id) SELECT ?, photo_id "
                  "FROM version_photos WHERE version_id = ?", (version_id, base["version_id"]))
        for song in store.query("SELECT s.* FROM version_cards vc JOIN cards c ON "
                                "c.card_id = vc.card_id JOIN songs s ON s.content_hash = "
                                "c.content_hash WHERE vc.version_id = ?", (version_id,)):
            songs.update_drafts(store, song["content_hash"], song)
        matching.update(store, version_id, settings)  # a year fixed since: another photo
    store.log(row["deck_id"], "draft", f"new draft from {label(base)}" if base
              else "new empty draft")
    return version(store, version_id)


def editable(row: dict) -> dict:
    if row["status"] != DRAFT:
        raise UserError("version.committed", f"version {label(row)} is committed and can't "
                        f"change: start a new draft from it", label=label(row))
    return row


def discard_draft(store, row: dict) -> None:
    """Delete the draft. Cards it made that no committed version has go with it."""
    editable(row)
    store.run("DELETE FROM version_cards WHERE version_id = ?", (row["version_id"],))
    store.run("DELETE FROM version_photos WHERE version_id = ?", (row["version_id"],))
    store.run("DELETE FROM versions WHERE version_id = ?", (row["version_id"],))
    _forget_unused_cards(store, row["deck_id"])
    store.log(row["deck_id"], "discard", "draft discarded")


def _forget_unused_cards(store, deck_id: int) -> None:
    """Cards that were never committed and no version has any more."""
    store.run("DELETE FROM cards WHERE deck_id = ? AND token IS NULL AND card_id NOT IN "
              "(SELECT card_id FROM version_cards)", (deck_id,))


def set_settings(store, row: dict, changes: dict) -> card_settings.Settings:
    """Change some settings of a draft; photos are matched again where they must."""
    editable(row)
    new = card_settings.changed(row["settings"], changes)
    store.update("versions", {"version_id": row["version_id"]}, settings=new.to_json())
    matching.update(store, row["version_id"], new)
    return new


def _check_version_name(store, row: dict, name: str) -> str:
    name = db.check_name(name, "version")
    folded = name.casefold()  # Windows and macOS see Draft and draft as one folder
    if folded in db.RESERVED_VERSION_NAMES or db.AUTO_LABEL_RE.fullmatch(folded):
        raise UserError("version.reserved_name", f"version name {name!r} is reserved: v1, "
                        f"v2 ... are the names versions get, and "
                        f"{', '.join(db.RESERVED_VERSION_NAMES)} are folders of prints",
                        name=name)
    other = store.one("SELECT version_id FROM versions WHERE deck_id = ? AND name = ?",
                      (row["deck_id"], name))
    if other is not None and other["version_id"] != row["version_id"]:
        raise Conflict("version.name_taken", f"the deck has a version named {name!r} already",
                       name=name)
    return name


def rename_version(store, config, row: dict, name: str | None) -> dict:
    """Another name for a committed version and its folder of prints; None or its label
    (v2) keeps only the label. Its cards and QR codes don't change."""
    if row["status"] != COMMITTED:
        raise UserError("version.rename_draft", "a draft gets its name when it is committed")
    name = None if name in (None, "", label(row)) else _check_version_name(store, row, name)
    old_folder = folder_name(row)
    deck_row = deck(store, row["deck_id"])
    _move_folder(config.output_dir / deck_row["name"] / old_folder,
                 config.output_dir / deck_row["name"] / (name or label(row)))
    store.update("versions", {"version_id": row["version_id"]}, name=name)
    store.log(row["deck_id"], "rename", f"version {label(row)}: {old_folder!r} -> "
                                        f"{name or label(row)!r}")
    return version(store, row["version_id"])


# --- the cards of a version ------------------------------------------------------------

_ROWS = ("SELECT vc.card_id, vc.photo_id, vc.pinned, vc.year, vc.artist, vc.title, vc.album, "
         "c.card_number, c.token, c.content_hash, s.path AS song_path, s.kind, "
         "p.path AS photo_path, p.year AS photo_year, p.year_source AS photo_year_source "
         "FROM version_cards vc JOIN cards c ON c.card_id = vc.card_id "
         "LEFT JOIN songs s ON s.content_hash = c.content_hash "
         "LEFT JOIN photos p ON p.photo_id = vc.photo_id WHERE vc.version_id = ?")


def card_row(store, version_id: int, card_id: int) -> dict:
    row = store.one(_ROWS + " AND vc.card_id = ?", (version_id, card_id))
    if row is None:
        raise NotFound("card.not_in_version", f"card {card_id} is not in this version",
                       id=card_id)
    return row


def card_rows(store, version_id: int) -> list[dict]:
    """The version's cards with their song and photo: by number, new cards last."""
    rows = store.query(_ROWS, (version_id,))
    return sorted(rows, key=lambda r: (r["card_number"] is None, r["card_number"] or 0,
                                       (r["artist"] or "").casefold(),
                                       (r["title"] or "").casefold(), r["card_id"]))


def photo_rows(store, version_id: int) -> list[dict]:
    """The version's photos, with how many of its cards show each one."""
    rows = store.query("SELECT p.*, (SELECT COUNT(*) FROM version_cards vc WHERE "
                       "vc.version_id = vp.version_id AND vc.photo_id = p.photo_id) AS used "
                       "FROM version_photos vp JOIN photos p ON p.photo_id = vp.photo_id "
                       "WHERE vp.version_id = ?", (version_id,))
    return sorted(rows, key=lambda r: natural(r["path"]))


def previous(store, row: dict) -> dict | None:
    """The committed version to compare with: for a draft the latest one, for vN the one
    before it."""
    if row["status"] == DRAFT:
        return latest(store, row["deck_id"])
    return _prepared(store.one("SELECT * FROM versions WHERE deck_id = ? AND status = ? AND "
                               "number < ? ORDER BY number DESC LIMIT 1",
                               (row["deck_id"], COMMITTED, row["number"])))


def _look(card: dict, looks: tuple) -> tuple:
    return (card["photo_id"], card["year"], card["artist"], card["title"], looks)


def compare(store, row: dict, rows: list[dict] | None = None) -> dict:
    """How each card compares with the committed versions before this one:

    - new: no earlier version has the card;
    - same: the previous version has it, and it looks the same;
    - changed: it looks different from its last print (another photo, year, artist or
      title, or settings that change every card): print it again;
    - back: the previous version doesn't have it, but an older one has it looking exactly
      the same (as_in names that version): its old printed card can come back.

    Also the previous version's cards that this one doesn't have (removed).
    """
    rows = card_rows(store, row["version_id"]) if rows is None else rows
    query = "SELECT * FROM versions WHERE deck_id = ? AND status = ?"
    params = [row["deck_id"], COMMITTED]
    if row["status"] == COMMITTED:
        query += " AND number < ?"
        params.append(row["number"])
    older = [_prepared(v) for v in store.query(query + " ORDER BY number", params)]
    last, base_rows = {}, []
    for other in older:
        base_rows = card_rows(store, other["version_id"])
        looks = other["settings"].looks()
        for card in base_rows:
            last[card["card_id"]] = (other["label"], _look(card, looks))
    base_ids = {card["card_id"] for card in base_rows}
    looks = row["settings"].looks()
    status, as_in = {}, {}
    for card in rows:
        if card["card_id"] not in last:
            status[card["card_id"]] = "new"
            continue
        seen, look = last[card["card_id"]]
        same = look == _look(card, looks)
        if card["card_id"] in base_ids:
            status[card["card_id"]] = "same" if same else "changed"
        else:
            status[card["card_id"]] = "back" if same else "changed"
            as_in[card["card_id"]] = seen
    ids = {card["card_id"] for card in rows}
    return {"base": older[-1]["label"] if older else None, "status": status, "as_in": as_in,
            "removed": [card for card in base_rows if card["card_id"] not in ids]}


def check(store, row: dict, refresh: bool = True) -> dict:
    """The version's cards, compared with the previous version, and what is wrong with it:
    'needs' must be fixed before committing, 'warnings' may stay."""
    rows = card_rows(store, row["version_id"])
    if refresh and row["status"] == DRAFT:
        gone = songs.refresh(store, {r["content_hash"] for r in rows})
        rows = card_rows(store, row["version_id"])
    else:
        gone = {r["content_hash"]: "missing" for r in rows
                if not r["song_path"] or not Path(r["song_path"]).is_file()}
    diff = compare(store, row, rows)
    pool = photo_rows(store, row["version_id"])
    chooser = matching.Chooser({p["photo_id"]: p["year"] for p in pool}, row["settings"])
    needs, warnings = [], []
    for r in rows:
        r["status"] = diff["status"][r["card_id"]]
        r["as_in"] = diff["as_in"].get(r["card_id"])
        r["missing_tags"] = tags.missing(r)
        r["song_problem"] = gone.get(r["content_hash"])
        r["photo_problem"] = "missing" if r["photo_path"] and \
            not Path(r["photo_path"]).is_file() else None
        r["borrowed"] = bool(r["photo_id"]) and not r["pinned"] and \
            not chooser.exact(r["year"], r["photo_year"])
        if r["missing_tags"]:
            needs.append({"code": "card.missing_tags", "card_id": r["card_id"],
                          "tags": r["missing_tags"], "path": r["song_path"]})
        if r["song_problem"]:
            needs.append({"code": f"card.song_{r['song_problem']}", "card_id": r["card_id"],
                          "path": r["song_path"]})
        if r["photo_problem"]:
            warnings.append({"code": "card.photo_missing", "card_id": r["card_id"],
                             "path": r["photo_path"]})
    if not rows:
        needs.append({"code": "version.empty"})
    twins = Counter(((r["artist"] or "").casefold(), (r["title"] or "").casefold())
                    for r in rows if r["artist"] and r["title"])
    for (artist, title), count in sorted(twins.items()):
        if count > 1:
            first = next(r for r in rows if (r["artist"] or "").casefold() == artist
                         and (r["title"] or "").casefold() == title)
            warnings.append({"code": "card.twins", "count": count, "artist": first["artist"],
                             "title": first["title"]})
    without = sum(1 for r in rows if not r["photo_id"])
    if without:
        warnings.append({"code": "card.no_photo", "count": without})
    unused = sum(1 for p in pool if not p["used"])
    if unused and rows:
        warnings.append({"code": "photo.unused", "count": unused})
    gone_photos = {p["photo_id"] for p in pool if not Path(p["path"]).is_file()}
    gone_unused = sum(1 for p in pool if p["photo_id"] in gone_photos and not p["used"])
    if gone_unused:  # the cards' own photos have a warning each
        warnings.append({"code": "photo.missing", "count": gone_unused})
    gone_photos |= {r["photo_id"] for r in rows if r["photo_problem"]}
    counts = Counter(r["status"] for r in rows)
    return {"cards": rows, "photos": pool, "needs": needs, "warnings": warnings,
            "base": diff["base"], "removed": diff["removed"],
            "counts": {"cards": len(rows), "photos": len(pool),
                       "photos_used": sum(1 for p in pool if p["used"]),
                       "new": counts["new"], "changed": counts["changed"],
                       "same": counts["same"], "back": counts["back"],
                       "removed": len(diff["removed"]),
                       "photos_missing": len(gone_photos),
                       "without_photo": without,
                       "pinned": sum(1 for r in rows if r["pinned"]),
                       "borrowed": sum(1 for r in rows if r["borrowed"])}}


def commit(store, config, row: dict, name: str | None = None,
           rng: random.Random | None = None) -> dict:
    """Freeze the draft as the deck's next version: its new cards get numbers, in random
    order so that numbers say nothing about the songs, and QR codes, and play from now on."""
    editable(row)
    report = check(store, row)
    if report["needs"]:
        raise UserError("version.not_ready", f"the draft can't be committed yet: "
                        f"{len(report['needs'])} thing(s) to fix first (see 'version show')",
                        count=len(report["needs"]))
    name = _check_version_name(store, row, name) if name else None
    rng = rng or random.Random()
    new = [r["card_id"] for r in report["cards"] if r["token"] is None]
    rng.shuffle(new)
    number = (store.value("SELECT MAX(card_number) AS n FROM cards WHERE deck_id = ?",
                          (row["deck_id"],)) or 0) + 1
    for card_id in new:
        store.update("cards", {"card_id": card_id}, card_number=number, token=new_token())
        number += 1
    version_number = (store.value("SELECT MAX(number) AS n FROM versions WHERE deck_id = ?",
                                  (row["deck_id"],)) or 0) + 1
    store.update("versions", {"version_id": row["version_id"]}, status=COMMITTED,
                 number=version_number, name=name, committed_at=db.now())
    counts = report["counts"]
    store.log(row["deck_id"], "commit",
              f"committed v{version_number}: {counts['cards']} card(s), {counts['new']} new, "
              f"{counts['changed']} changed, {counts['removed']} removed")
    return {"version": version(store, row["version_id"]), "counts": counts}


# --- changing a draft ------------------------------------------------------------------

def expand(library: Library, paths, kind: str) -> list[Path]:
    """The files of a kind ('music' or 'photos') that paths name, folders opened."""
    result, seen = [], set()
    for path in paths:
        for found in library.walk(path, kind):
            if found not in seen:
                seen.add(found)
                result.append(found)
    return result


def _card_for_song(store, deck_id: int, content_hash: str) -> dict | None:
    """The deck's card for a song: the committed one if there is one."""
    return store.one("SELECT * FROM cards WHERE deck_id = ? AND content_hash = ? "
                     "ORDER BY token IS NULL, card_id DESC LIMIT 1", (deck_id, content_hash))


def _last_photo(store, card_id: int, version_id: int) -> dict | None:
    """The photo the card had in the newest committed version that has it."""
    return store.one("SELECT vc.photo_id, vc.pinned FROM version_cards vc JOIN versions v ON "
                     "v.version_id = vc.version_id WHERE vc.card_id = ? AND v.status = ? AND "
                     "vc.photo_id IS NOT NULL AND vc.photo_id IN (SELECT photo_id FROM "
                     "version_photos WHERE version_id = ?) ORDER BY v.number DESC LIMIT 1",
                     (card_id, COMMITTED, version_id))


def add_song(store, row: dict, path: Path) -> tuple[str, dict]:
    """Put the song in a file into the draft. Returns ('added', card), ('back', card) for a
    song that had a card before, or ('already', card)."""
    editable(row)
    song = songs.of_file(store, path)
    card = _card_for_song(store, row["deck_id"], song["content_hash"])
    if card is None:
        card_id = store.insert("cards", deck_id=row["deck_id"],
                               content_hash=song["content_hash"], card_number=None,
                               token=None, created_at=db.now())
        card = store.one("SELECT * FROM cards WHERE card_id = ?", (card_id,))
    elif store.one("SELECT 1 AS x FROM version_cards WHERE version_id = ? AND card_id = ?",
                   (row["version_id"], card["card_id"])):
        return "already", card
    old = _last_photo(store, card["card_id"], row["version_id"])
    store.insert("version_cards", version_id=row["version_id"], card_id=card["card_id"],
                 photo_id=old["photo_id"] if old else None,
                 pinned=old["pinned"] if old else 0, year=song["year"],
                 artist=song["artist"], title=song["title"], album=song["album"])
    return ("back" if card["token"] else "added"), card


def add_songs(store, config, row: dict, paths, rng: random.Random | None = None,
              match: bool = True) -> dict:
    """Put the songs of files (not folders: see expand) into the draft, then (with match)
    give the new cards photos. Returns what happened to each file."""
    editable(row)
    library = library_of(config)
    report = {"added": 0, "back": 0, "already": 0, "problems": []}
    for path in paths:
        try:
            outcome, _card = add_song(store, row, library.check(path))
        except UserError as exc:
            report["problems"].append({"path": str(path), "code": exc.code,
                                       "message": exc.message})
            continue
        report[outcome] += 1
    if match:
        matching.update(store, row["version_id"], row["settings"], rng)
    return report


PROBLEMS = 200  # problems a report lists (it counts them all)


def _merge(report: dict, part: dict) -> None:
    for key, value in part.items():
        if key == "problems":
            report["problems_count"] += len(value)
            report["problems"] = (report["problems"] + value)[:PROBLEMS]
        elif isinstance(value, int):
            report[key] = report.get(key, 0) + value


def add_files(config, version_id: int, kind: str, paths, progress=None, lock=None) -> dict:
    """Add the songs ('music') or photos ('photos') of files and folders to a draft, each
    file in a transaction of its own, so that stopping a long run keeps what is done;
    then match photos. progress(step, done, total) hears how far it is (and may raise to
    stop); lock, when given, is held for each file."""
    library = library_of(config)
    guard = lock or contextlib.nullcontext()
    found, seen = [], set()
    for path in paths:
        for item in library.walk(path, kind):
            if item not in seen:
                seen.add(item)
                found.append(item)
                if progress and len(found) % 200 == 0:
                    progress("listing", len(found), 0)
    add = add_songs if kind == "music" else add_photos
    report = {"files": len(found), "added": 0, "already": 0, "problems": [],
              "problems_count": 0, **({"back": 0} if kind == "music" else {})}
    try:
        for index, path in enumerate(found):
            if progress:
                progress("adding", index, len(found))
            with guard, db.opened(config) as store:
                row = editable(version(store, version_id))
                _merge(report, add(store, config, row, [path], match=False))
    finally:
        with guard, db.opened(config) as store:
            row = version(store, version_id)
            if row["status"] == DRAFT:
                report["changes"] = len(matching.update(store, version_id, row["settings"]))
    return report


def match_again(store, content_hash: str | None = None, photo_ids=None, skip=None) -> None:
    """Match photos again in the drafts that have this song or these photos, after their
    year changed. skip(version_id) can leave drafts out (a task matches when it ends)."""
    if content_hash:
        rows = store.query("SELECT DISTINCT vc.version_id FROM version_cards vc JOIN cards c "
                           "ON c.card_id = vc.card_id JOIN versions v ON v.version_id = "
                           "vc.version_id WHERE c.content_hash = ? AND v.status = ?",
                           (content_hash, DRAFT))
    else:
        ids = list(photo_ids or ()) or [0]
        marks = ", ".join("?" for _ in ids)
        rows = store.query(f"SELECT DISTINCT vp.version_id FROM version_photos vp JOIN "
                           f"versions v ON v.version_id = vp.version_id WHERE v.status = ? "
                           f"AND vp.photo_id IN ({marks})", (DRAFT, *ids))
    for row in rows:
        if skip is None or not skip(row["version_id"]):
            draft_row = version(store, row["version_id"])
            matching.update(store, draft_row["version_id"], draft_row["settings"])


def cards_at(store, row: dict, paths) -> list[int]:
    """The cards of the version whose song is in these files or folders."""
    wanted = [Path(p) for p in paths]
    found = set()
    by_hash = {}
    for r in card_rows(store, row["version_id"]):
        by_hash[r["content_hash"]] = r["card_id"]
        song_path = Path(r["song_path"]) if r["song_path"] else None
        if song_path and any(song_path == p or song_path.is_relative_to(p) for p in wanted):
            found.add(r["card_id"])
    for path in wanted:  # copies of a song: the file has the song's audio
        if path.is_file():
            stat = path.stat()
            cached = store.one("SELECT content_hash FROM hash_cache WHERE path_key = ? AND "
                               "size = ? AND mtime_ns = ?",
                               (db.path_key(path), stat.st_size, stat.st_mtime_ns))
            if cached and cached["content_hash"] in by_hash:
                found.add(by_hash[cached["content_hash"]])
    return sorted(found)


def remove_cards(store, row: dict, card_ids) -> int:
    """Take cards out of the draft. Their QR codes keep playing for the committed
    versions that have them, and a song put back later gets its card back."""
    editable(row)
    count = 0
    for card_id in card_ids:
        count += 1 if store.one("SELECT 1 AS x FROM version_cards WHERE version_id = ? AND "
                                "card_id = ?", (row["version_id"], card_id)) else 0
        store.run("DELETE FROM version_cards WHERE version_id = ? AND card_id = ?",
                  (row["version_id"], card_id))
    _forget_unused_cards(store, row["deck_id"])
    return count


def add_photos(store, config, row: dict, paths, rng: random.Random | None = None,
               match: bool = True) -> dict:
    """Put photo files (not folders: see expand) into the draft's photos, then (with
    match) give the cards photos again where needed (see matching.update)."""
    editable(row)
    library = library_of(config)
    report = {"added": 0, "already": 0, "problems": []}
    for path in paths:
        try:
            photo = photos.of_file(store, library, library.check(path))
        except UserError as exc:
            report["problems"].append({"path": str(path), "code": exc.code,
                                       "message": exc.message})
            continue
        if store.one("SELECT 1 AS x FROM version_photos WHERE version_id = ? AND photo_id = ?",
                     (row["version_id"], photo["photo_id"])):
            report["already"] += 1
            continue
        store.insert("version_photos", version_id=row["version_id"],
                     photo_id=photo["photo_id"])
        report["added"] += 1
    if match:
        report["changes"] = len(matching.update(store, row["version_id"], row["settings"],
                                                rng))
    return report


def photos_at(store, row: dict, paths) -> list[int]:
    wanted = [Path(p) for p in paths]
    return [p["photo_id"] for p in photo_rows(store, row["version_id"])
            if any(Path(p["path"]) == w or Path(p["path"]).is_relative_to(w) for w in wanted)]


def remove_photos(store, row: dict, photo_ids, rng: random.Random | None = None) -> dict:
    """Take photos out of the draft; the cards that showed them get other photos."""
    editable(row)
    count = 0
    for photo_id in photo_ids:
        count += 1 if store.one("SELECT 1 AS x FROM version_photos WHERE version_id = ? AND "
                                "photo_id = ?", (row["version_id"], photo_id)) else 0
        store.run("DELETE FROM version_photos WHERE version_id = ? AND photo_id = ?",
                  (row["version_id"], photo_id))
    changes = matching.update(store, row["version_id"], row["settings"], rng)
    return {"removed": count, "changes": len(changes)}


def set_photo(store, row: dict, card_id: int, photo_id: int | None,
              rng: random.Random | None = None) -> None:
    """Choose a card's photo by hand, or with None let chance choose it again."""
    editable(row)
    if store.one("SELECT 1 AS x FROM version_cards WHERE version_id = ? AND card_id = ?",
                 (row["version_id"], card_id)) is None:
        raise NotFound("card.not_in_version", f"card {card_id} is not in this version",
                       id=card_id)
    if photo_id is None:
        matching.unpin(store, row["version_id"], card_id, row["settings"], rng)
    else:
        photos.get(store, photo_id)
        matching.pin(store, row["version_id"], card_id, photo_id)


def shuffle(store, row: dict, rng: random.Random | None = None) -> int:
    """Draw the photos of every card that isn't pinned again."""
    editable(row)
    return len(matching.update(store, row["version_id"], row["settings"], rng,
                               reshuffle=True))


def replace_song_file(store, config, row: dict, card_id: int, path: Path) -> dict:
    """Give a card another file of the same song (a better copy, for example): the card
    keeps its number and QR code, and every version's printed card plays the new file.
    For another song, take the card out and add the song instead."""
    editable(row)
    library = library_of(config)
    path = library.check(path)
    card = store.one("SELECT * FROM cards WHERE card_id = ? AND deck_id = ?",
                     (card_id, row["deck_id"]))
    if card is None:
        raise NotFound("card.not_found", f"there is no card {card_id}", id=card_id)
    song = songs.of_file(store, path)
    if song["content_hash"] == card["content_hash"]:
        store.update("songs", {"content_hash": song["content_hash"]}, path=str(path),
                     path_key=db.path_key(path))
        return card
    other = _card_for_song(store, row["deck_id"], song["content_hash"])
    if other is not None:
        raise Conflict("card.song_has_card", "this song has a card of its own in this deck "
                       "already", path=str(path))
    store.update("cards", {"card_id": card_id}, content_hash=song["content_hash"])
    songs.update_drafts(store, song["content_hash"], song)
    store.log(row["deck_id"], "replace", f"card {card['card_number'] or '(new)'} plays "
                                         f"{path} now")
    return store.one("SELECT * FROM cards WHERE card_id = ?", (card_id,))
