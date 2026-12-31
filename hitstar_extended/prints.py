"""Print runs of committed versions, and card previews.

<output_dir>/<deck>/<version>/ holds the whole version: its cards (cards.pdf and/or
page-01-front.jpg ...), the rules in French and English, and manifest.json. Inside it:

    changes/     the cards that are new or changed since the version before
    selection/   cards picked on the admin page or with 'print --cards'
    test-sheet/  the first sheet, to check how the printer turns the paper over

A print run replaces what its folder held. Drafts aren't printed: their new cards have
no QR code until they are committed.
"""

import contextlib
import hashlib
import json
import os
import time
import zipfile
from datetime import date
from pathlib import Path

from . import db, decks, printing, rules
from .errors import UserError

WHATS = ("all", "changes", "selection", "test-sheet")
ZIP_KEEP = 3600  # seconds a zip stays in the cache after it was last asked for


def press(config, version: dict) -> printing.Press:
    return printing.Press(version["settings"], config.base_url, Path(config.cache_dir))


def folder_for(config, deck: dict, version: dict, what: str = "all") -> Path:
    folder = Path(config.output_dir) / deck["name"] / decks.folder_name(version)
    return folder if what == "all" else folder / what


def print_card(row: dict) -> dict:
    """What printing needs of a card row."""
    return {"card_number": row["card_number"], "token": row["token"], "year": row["year"],
            "artist": row["artist"] or "", "title": row["title"] or "",
            "photo": row["photo_path"]}


def choose(store, version: dict, what: str, card_ids=None) -> list[dict]:
    """The card rows a print run prints, by number."""
    if what not in WHATS:
        raise UserError("print.what", f"what to print must be one of {', '.join(WHATS)}",
                        allowed=list(WHATS))
    rows = decks.check(store, version, refresh=False)["cards"]
    if what == "changes":
        rows = [r for r in rows if r["status"] in ("new", "changed")]
        if not rows:
            raise UserError("print.no_changes", "no card is new or changed since the version "
                            "before: nothing to print")
    elif what == "selection":
        wanted = {int(card_id) for card_id in card_ids or ()}
        rows = [r for r in rows if r["card_id"] in wanted]
        if not rows:
            raise UserError("print.no_cards", "pick the cards to print")
    elif what == "test-sheet":
        rows = rows[:version["settings"].per_sheet]
    return rows


def run(config, version_id: int, what: str = "all", card_ids=None, progress=None) -> dict:
    """Print a committed version (or a part of it) into its folder; with what 'all', its
    rules too. Returns the folder, its files and the warnings."""
    unusable = config.base_url_unusable
    if unusable:
        raise UserError("print.base_url", f"base_url is {config.base_url}: {unusable}, so "
                        f"the QR codes would never work. Set base_url in the config to the "
                        f"address of your server first.", base_url=config.base_url)
    with db.opened(config) as store:
        version = decks.version(store, version_id)
        if version["status"] != decks.COMMITTED:
            raise UserError("print.draft", "commit the draft first: its new cards get their "
                            "QR codes then")
        deck = decks.deck(store, version["deck_id"])
        rows = choose(store, version, what, card_ids)
        years = [r["year"] for r in decks.card_rows(store, version_id)]
    folder = folder_for(config, deck, version, what)
    cards = [print_card(r) for r in rows]
    about = {"deck": deck["name"], "version": decks.folder_name(version), "what": what}
    result = printing.render(cards, press(config, version), folder, about, progress)
    if what == "all":
        about_version = {"label": version["label"], "name": version["name"],
                         "created_at": version["committed_at"] or version["created_at"]}
        for lang in rules.LANGUAGES:
            rules.write(folder / f"rules-{lang}.pdf", lang, deck["name"], years,
                        about_version, date.today())
    with db.opened(config) as store:
        store.log(deck["deck_id"], "print", f"{len(cards)} card(s) of "
                  f"{decks.folder_name(version)} ({what}) to {folder}")
    return {"folder": str(folder), "cards": len(cards), "warnings": result["warnings"],
            "files": [item["name"] for item in files_in(folder)]}


def files_in(folder: Path) -> list[dict]:
    """The files of a print run's folder (not those of the runs inside it)."""
    if not folder.is_dir():
        return []
    result = []
    for path in sorted(folder.iterdir()):
        if path.is_file() and not path.name.startswith("."):
            stat = path.stat()
            result.append({"name": path.name, "size": stat.st_size,
                           "mtime": int(stat.st_mtime)})
    return result


def runs(config, deck: dict, version: dict) -> list[dict]:
    """The version's print runs that exist, with their files."""
    found = []
    for what in WHATS:
        folder = folder_for(config, deck, version, what)
        files = files_in(folder)
        if files:
            found.append({"what": what, "folder": str(folder), "files": files})
    return found


def zip_of(config, deck: dict, version: dict, what: str) -> Path:
    """A zip of a print run, made again when its files changed."""
    folder = folder_for(config, deck, version, what)
    files = files_in(folder)
    if not files:
        raise UserError("print.none", "this print run has no files yet")
    stamp = hashlib.sha256(json.dumps([str(folder), files]).encode()).hexdigest()[:16]
    zips = Path(config.cache_dir) / "zips"
    out = zips / f"{stamp}.zip"
    if out.is_file():
        os.utime(out)  # asked for again: kept an hour longer
    else:
        zips.mkdir(parents=True, exist_ok=True)
        for old in zips.glob("*.zip"):  # zips nobody asked for in the last hour go
            with contextlib.suppress(FileNotFoundError):
                if time.time() - old.stat().st_mtime > ZIP_KEEP:
                    old.unlink()
        top = f"{deck['name']} - {decks.folder_name(version)}" + \
            ("" if what == "all" else f" - {what}")
        tmp = out.with_suffix(f".{os.getpid()}.tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as archive:
            for item in files:
                archive.write(folder / item["name"], f"{top}/{item['name']}")
        tmp.replace(out)
    return out


def preview(config, version: dict, row: dict, side: str) -> bytes:
    """A PNG of one side ('front' or 'back') of a version's card, cached."""
    card = print_card(row)
    photo = Path(card["photo"]) if card["photo"] else None
    stat = photo.stat() if photo and photo.is_file() else None
    key = hashlib.sha256(json.dumps([card, version["settings"].to_json(), config.base_url,
                                     stat and (stat.st_size, stat.st_mtime_ns)])
                         .encode()).hexdigest()
    folder = Path(config.cache_dir) / "previews" / key[:2]
    path = folder / f"{key}-{side}.png"
    if not path.is_file():
        front, back = printing.preview(card, press(config, version))
        folder.mkdir(parents=True, exist_ok=True)
        for name, data in (("front", front), ("back", back)):
            target = folder / f"{key}-{name}.png"
            tmp = target.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_bytes(data)
            tmp.replace(target)
    return path.read_bytes()
