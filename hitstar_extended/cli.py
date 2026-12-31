"""The command line: everything the admin page does, for scripts and terminals.

    hitstar-extended [--config FILE] COMMAND ...

A deck has committed versions (v1, v2 ...), whose cards play, and at most one draft:
the next version, saved as it changes. Songs and photos are added to the draft and taken
out of it; 'version commit' makes it playable. Commands that need a deck take -d DECK;
without it they use the config's deck, or the only deck there is.
"""

import argparse
import getpass
import sys
from pathlib import Path

from . import (
    admin,
    auth,
    db,
    decks,
    framing,
    matching,
    migrate,
    photos,
    prints,
    server,
    songs,
    tags,
)
from .config import ConfigError, load_config
from .errors import NotFound, UserError
from .files import library_of

STATUS = {"new": "new", "same": "", "changed": "changed", "back": "back"}


class Progress:
    """How far a long command is, on one line of the terminal (nothing when it isn't one)."""

    def __init__(self):
        self.tty = sys.stderr.isatty()
        self.shown = False

    def __call__(self, step: str, done: int, total: int) -> None:
        if not self.tty:
            return
        text = f"{step}: {done}/{total}" if total else f"{step}: {done}"
        sys.stderr.write(f"\r{text:<60}")
        sys.stderr.flush()
        self.shown = True

    def end(self) -> None:
        if self.shown:
            sys.stderr.write("\r" + " " * 60 + "\r")
            sys.stderr.flush()
            self.shown = False


# --- finding decks, versions, cards and photos -------------------------------------------

def _deck(store, config, name: str | None) -> dict:
    name = name or config.deck
    if name:
        return decks.deck_named(store, name)
    rows = store.query("SELECT * FROM decks ORDER BY name")
    if len(rows) == 1:
        return rows[0]
    if not rows:
        raise UserError("deck.none", "there is no deck yet: create one with "
                        "'hitstar-extended deck create NAME'")
    raise UserError("deck.which", "there are several decks: name one with -d DECK (or set "
                    "deck in the config): " + ", ".join(row["name"] for row in rows))


def _draft(store, deck: dict) -> dict:
    row = decks.draft(store, deck["deck_id"])
    if row is None:
        raise NotFound("version.no_draft", f"deck {deck['name']!r} has no draft: start one "
                       f"with 'hitstar-extended version new'", deck=deck["name"])
    return row


def _card(store, config, row: dict, ref: str) -> dict:
    """A card of the version by its number, or by the file of its song."""
    cards = decks.card_rows(store, row["version_id"])
    if ref.isdigit():
        found = [card for card in cards if card["card_number"] == int(ref)]
    else:
        path = library_of(config).check(Path(ref).absolute(), must_exist=False) \
            if config.library_folders else Path(ref).absolute()
        ids = set(decks.cards_at(store, row, [path]))
        found = [card for card in cards if card["card_id"] in ids]
    if len(found) != 1:
        raise NotFound("card.no_ref", f"{decks.label(row)} has no card {ref!r} (give its "
                       f"number, or the file of its song)" if not found else
                       f"{ref!r} names {len(found)} cards: give one number", ref=ref)
    return found[0]


def _paths(args_paths) -> list[Path]:
    return [Path(path).absolute() for path in args_paths]


def _describe(card: dict) -> str:
    number = card["card_number"] if card["card_number"] is not None else "new"
    return f"{number:>4}  {tags.describe(card)}"


def _say_report(report: dict, what: str) -> None:
    parts = [f"{report.get('added', 0)} {what} added"]
    if report.get("back"):
        parts.append(f"{report['back']} came back with their old card")
    if report.get("already"):
        parts.append(f"{report['already']} already in the draft")
    if report.get("changes"):
        parts.append(f"{report['changes']} card(s) got another photo")
    print(", ".join(parts))
    for problem in report.get("problems", []):
        print(f"  not added: {problem['message']}")
    hidden = report.get("problems_count", 0) - len(report.get("problems", []))
    if hidden > 0:
        print(f"  ... and {hidden} more not added")


# --- decks -------------------------------------------------------------------------------

def cmd_deck_list(config, args):
    with db.opened(config) as store:
        rows = decks.decks(store)
    if not rows:
        print("No decks yet: create one with 'hitstar-extended deck create NAME'.")
    for row in rows:
        latest = row["latest"]
        text = f"{latest['label']} ({latest['cards']} cards)" if latest else "nothing committed"
        draft = f", draft with {row['draft']['cards']} cards" if row["draft"] else ""
        print(f"{row['name']}: {row['versions']} version(s), latest {text}{draft}")


def cmd_deck_create(config, args):
    with db.opened(config) as store:
        row = decks.create_deck(store, config, args.name)
    print(f"Created deck {row['name']!r} with an empty draft. Add songs and photos to it, "
          f"then commit it.")


def cmd_deck_rename(config, args):
    with db.opened(config) as store:
        row = decks.rename_deck(store, config, _deck(store, config, args.deck), args.new_name)
    print(f"Renamed to {row['name']!r}: cards and QR codes are unchanged.")


def cmd_deck_delete(config, args):
    if not args.deck or not args.yes:
        raise UserError("deck.confirm", "deleting a deck stops all its cards from playing: "
                        "name it with -d DECK and add --yes")
    with db.opened(config) as store:
        row = _deck(store, config, args.deck)
        decks.delete_deck(store, row)
    print(f"Deleted deck {row['name']!r}; its prints are still in {config.output_dir}.")


def cmd_deck_log(config, args):
    with db.opened(config) as store:
        row = _deck(store, config, args.deck)
        entries = store.logs(row["deck_id"], args.limit)
    for entry in reversed(entries):
        print(f"{entry['created_at']}  {entry['action']:<8} {entry['summary']}")


# --- versions ----------------------------------------------------------------------------

def cmd_version_list(config, args):
    with db.opened(config) as store:
        row = _deck(store, config, args.deck)
        rows = decks.versions(store, row["deck_id"])
        labels = {v["version_id"]: v["label"] for v in rows}
    for version in rows:
        name = f" {version['name']!r}" if version["name"] else ""
        when = (version["committed_at"] or version["created_at"])[:10]
        base = f", from {labels.get(version['based_on'], '?')}" if version["based_on"] else ""
        print(f"{version['label']:>6}{name}: {version['cards']} cards, {version['photos']} "
              f"photos, {version['status']} {when}{base}")


def _settings_text(settings) -> str:
    match = "photos of the song's year" if settings.match == "year" else "any photo"
    if settings.match == "year":
        match += {"nearest": " (else the nearest year)", "any": " (else any photo)",
                  "none": " (else none)"}[settings.year_fallback]
    return (f"{match}; crop {settings.crop}; cards {settings.card_w_cm:g} x "
            f"{settings.card_h_cm:g} cm, {settings.rows} x {settings.cols} on {settings.page}; "
            f"output {settings.output_format}")


NEEDS = {
    "card.missing_tags": "{who}: no {tags} in the file's tags ({path})",
    "card.song_missing": "{who}: the song file is gone ({path}): 'songs relink' finds moved "
                         "files",
    "card.song_changed": "{who}: the file holds other audio now ({path})",
    "version.empty": "the version has no cards",
    "card.photo_missing": "{who}: its photo is gone ({path}): 'photos relink' finds moved "
                          "files",
    "card.twins": "{count} cards are {artist} - {title}",
    "card.no_photo": "{count} card(s) have no photo",
    "photo.unused": "{count} photo(s) are on no card",
    "photo.missing": "{count} photo file(s) are gone: 'photos relink' finds moved files",
}


def _problem(item: dict, cards: dict) -> str:
    card = cards.get(item.get("card_id"))
    who = f"card {card['card_number'] or '(new)'} {tags.describe(card)}" if card else ""
    values = {**item, "who": who, "tags": ", ".join(item.get("tags", []))}
    return NEEDS.get(item["code"], item["code"]).format(**values)


def cmd_version_show(config, args):
    with db.opened(config) as store:
        deck = _deck(store, config, args.deck)
        row = decks.find_version(store, deck, args.version)
        report = decks.check(store, row)
    counts = report["counts"]
    name = f" {row['name']!r}" if row["name"] else ""
    print(f"{deck['name']} {row['label']}{name} ({row['status']})")
    print(f"  settings: {_settings_text(row['settings'])}")
    print(f"  cards: {counts['cards']}, compared with {report['base'] or 'nothing'}: "
          f"{counts['new']} new, {counts['changed']} changed, {counts['back']} back, "
          f"{counts['removed']} removed")
    print(f"  photos: {counts['photos']} ({counts['photos_used']} on cards); "
          f"{counts['pinned']} chosen by hand, {counts['borrowed']} of another year")
    by_id = {card["card_id"]: card for card in report["cards"]}
    if report["needs"]:
        print("To fix before committing:")
        for item in report["needs"]:
            print(f"  - {_problem(item, by_id)}")
    for item in report["warnings"]:
        print(f"  note: {_problem(item, by_id)}")
    if args.cards:
        for card in report["cards"]:
            photo = Path(card["photo_path"]).name if card["photo_path"] else "-"
            pin = " (by hand)" if card["pinned"] else ""
            print(f"{_describe(card)}  [{STATUS[card['status']]}] photo: {photo}{pin}")
        for card in report["removed"]:
            print(f"{_describe(card)}  [removed]")
    if args.photos:
        for photo in report["photos"]:
            print(f"  {photo['year'] or '----'}  used {photo['used']}x  {photo['path']}")


def cmd_version_new(config, args):
    with db.opened(config) as store:
        deck = _deck(store, config, args.deck)
        base = decks.find_version(store, deck, args.base) if args.base else None
        row = decks.new_draft(store, config, deck, base)
        cards = decks.summary_row(store, row)["cards"]
    print(f"Started a draft with {cards} cards. Change it, then 'version commit'.")


def cmd_version_commit(config, args):
    with db.opened(config) as store:
        deck = _deck(store, config, args.deck)
        result = decks.commit(store, config, _draft(store, deck), args.name)
    counts = result["counts"]
    print(f"Committed {result['version']['label']}: {counts['cards']} cards ({counts['new']} "
          f"new, {counts['changed']} changed, {counts['removed']} removed). They play now; "
          f"print with 'hitstar-extended print'.")


def cmd_version_discard(config, args):
    if not args.yes:
        raise UserError("version.confirm", "discarding the draft loses its changes: add --yes")
    with db.opened(config) as store:
        deck = _deck(store, config, args.deck)
        decks.discard_draft(store, _draft(store, deck))
    print("Draft discarded.")


def cmd_version_rename(config, args):
    with db.opened(config) as store:
        deck = _deck(store, config, args.deck)
        row = decks.rename_version(store, config, decks.find_version(store, deck, args.version),
                                   args.name)
    print(f"{row['label']} is now called {decks.folder_name(row)!r}.")


# --- songs and photos of the draft ----------------------------------------------------------

def _add(config, args, kind: str) -> dict:
    with db.opened(config) as store:
        draft = _draft(store, _deck(store, config, args.deck))
    progress = Progress()
    try:
        return decks.add_files(config, draft["version_id"], kind, _paths(args.paths), progress)
    finally:
        progress.end()


def cmd_songs_add(config, args):
    _say_report(_add(config, args, "music"), "song(s)")


def cmd_songs_remove(config, args):
    with db.opened(config) as store:
        draft = _draft(store, _deck(store, config, args.deck))
        ids = set(decks.cards_at(store, draft, _paths(args.paths)))
        for number in args.card or ():
            ids.add(_card(store, config, draft, str(number))["card_id"])
        count = decks.remove_cards(store, draft, sorted(ids))
    print(f"{count} card(s) taken out of the draft. Their QR codes keep playing for the "
          f"versions that have them; a song put back gets its card back.")


def cmd_songs_replace(config, args):
    with db.opened(config) as store:
        draft = _draft(store, _deck(store, config, args.deck))
        card = _card(store, config, draft, args.card)
        decks.replace_song_file(store, config, draft, card["card_id"], Path(args.file).absolute())
        matching.update(store, draft["version_id"], draft["settings"])
    print(f"Card {card['card_number'] or '(new)'} plays {args.file} now, in every version.")


def _relink_folders(library, args_folders) -> list[Path]:
    return [library.check(path) for path in _paths(args_folders)] or \
        [folder for folder in library.folders if folder.is_dir()]


def cmd_songs_relink(config, args):
    library = library_of(config)
    folders = _relink_folders(library, args.folders)
    with db.opened(config) as store:
        wanted = songs.gone(store)
    if not wanted:
        print("Every song file is where it was.")
        return
    progress = Progress()
    try:
        found = songs.relink(config, library, folders, wanted,
                             lambda done, total: progress("looking", done, total))
    finally:
        progress.end()
    for old, new in found:
        print(f"  {old}\n    -> {new}")
    print(f"Found {len(found)} of {len(wanted)} moved song(s).")


def cmd_photos_relink(config, args):
    library = library_of(config)
    folders = _relink_folders(library, args.folders)
    with db.opened(config) as store:
        gone = photos.gone(store)
    if not gone:
        print("Every photo file is where it was.")
        return
    progress = Progress()
    try:
        found = photos.relink(config, library, folders, gone,
                              lambda done, total: progress("looking", done, total))
    finally:
        progress.end()
    for old, new in found:
        print(f"  {old}\n    -> {new}")
    print(f"Found {len(found)} of {len(gone)} moved photo(s).")
    unknown = sum(1 for row in gone if not row["content_hash"])
    if unknown:
        print(f"{unknown} of them can't be looked for: hitstar-extended never read their file.")


def cmd_photos_add(config, args):
    _say_report(_add(config, args, "photos"), "photo(s)")


def cmd_photos_remove(config, args):
    with db.opened(config) as store:
        draft = _draft(store, _deck(store, config, args.deck))
        result = decks.remove_photos(store, draft, decks.photos_at(store, draft,
                                                                   _paths(args.paths)))
    print(f"{result['removed']} photo(s) taken out; {result['changes']} card(s) got another "
          f"photo.")


def cmd_photos_year(config, args):
    library = library_of(config)
    year = None if args.year == "auto" else args.year
    with db.opened(config) as store:
        ids = []
        for path in _paths(args.paths):
            for found in library.walk(path, "photos"):
                ids.append(photos.of_file(store, library, found)["photo_id"])
        changed = [photos.set_year(store, library, photo_id, year) for photo_id in ids]
        decks.match_again(store, photo_ids=ids)
    for photo in changed:
        print(f"  {photo['year'] or '----'} ({photo['year_source'] or 'no year'})  "
              f"{photo['path']}")


# --- matching ----------------------------------------------------------------------------

def cmd_match_shuffle(config, args):
    with db.opened(config) as store:
        count = decks.shuffle(store, _draft(store, _deck(store, config, args.deck)))
    print(f"{count} card(s) got another photo; photos chosen by hand stay.")


def cmd_match_set(config, args):
    library = library_of(config)
    with db.opened(config) as store:
        draft = _draft(store, _deck(store, config, args.deck))
        card = _card(store, config, draft, args.card)
        photo = photos.of_file(store, library, library.check(Path(args.photo).absolute()))
        decks.set_photo(store, draft, card["card_id"], photo["photo_id"])
    print(f"Card {tags.describe(card)} shows {photo['path']} now.")


def cmd_match_auto(config, args):
    with db.opened(config) as store:
        draft = _draft(store, _deck(store, config, args.deck))
        card = _card(store, config, draft, args.card)
        decks.set_photo(store, draft, card["card_id"], None)
    print(f"Card {tags.describe(card)}: chance chooses its photo again.")


# --- settings ----------------------------------------------------------------------------

def cmd_settings(config, args):
    changes = {}
    for item in args.changes:
        name, sep, value = item.partition("=")
        if not sep:
            raise UserError("settings.syntax", f"write settings as NAME=VALUE, got {item!r}")
        changes[name.strip()] = value
    with db.opened(config) as store:
        deck = _deck(store, config, args.deck)
        row = _draft(store, deck) if changes else decks.find_version(store, deck, args.version)
        settings = decks.set_settings(store, row, changes) if changes else row["settings"]
    print(f"{row['label']}: {_settings_text(settings)}")
    for name, value in vars(settings).items():
        print(f"  {name} = {value}")


# --- tags --------------------------------------------------------------------------------

def _song_file(config, path) -> Path:
    path = Path(path).absolute()
    return library_of(config).check(path) if config.library_folders else path


def cmd_tags_show(config, args):
    for path in args.paths:
        found = tags.read(_song_file(config, path))
        if found["problem"]:
            print(f"{path}: {found['message']}")
            continue
        year = found["year"] or (f"no year ({found['year_text']!r} is not one)"
                                 if found["year_text"] else "no year")
        print(f"{path}\n  artist: {found['artist'] or '-'}\n  title:  {found['title'] or '-'}"
              f"\n  album:  {found['album'] or '-'}\n  year:   {year}")


def cmd_tags_set(config, args):
    changes = {name: getattr(args, name) for name in tags.FIELDS
               if getattr(args, name) is not None}
    if not changes:
        raise UserError("tags.nothing", "give --artist, --title, --album or --year")
    path = _song_file(config, args.file)
    with db.opened(config) as store:
        after = songs.write_tags(store, path, changes)
        for song in songs.at_path(store, path):
            decks.match_again(store, song["content_hash"])
    print(f"{path}: {tags.describe(after)} (undo with 'tags history' and 'tags undo')")


def cmd_tags_history(config, args):
    with db.opened(config) as store:
        edits = songs.tag_edits(store, args.limit)
    for edit in reversed(edits):
        undone = " (undone)" if edit["undone_at"] else ""
        change = ", ".join(f"{name}: {edit['old_tags'].get(name)!r} -> {value!r}"
                           for name, value in edit["new_tags"].items())
        print(f"{edit['edit_id']:>5}  {edit['created_at'][:16]}  {edit['path']}\n"
              f"       {change}{undone}")


def cmd_tags_undo(config, args):
    with db.opened(config) as store:
        edit = store.one("SELECT path FROM tag_edits WHERE edit_id = ?", (args.edit,))
        after = songs.undo_tag_edit(store, args.edit)
        for song in songs.at_path(store, edit["path"]) if edit else ():
            decks.match_again(store, song["content_hash"])
    print(f"Undone: {tags.describe(after)}")


# --- printing ----------------------------------------------------------------------------

def cmd_print(config, args):
    what = "changes" if args.changes else "test-sheet" if args.test_sheet else \
        "selection" if args.cards else "all"
    with db.opened(config) as store:
        deck = _deck(store, config, args.deck)
        row = decks.find_version(store, deck, args.version) if args.version else \
            decks.latest(store, deck["deck_id"])
        if row is None:
            raise UserError("print.draft", "nothing is committed yet: commit the draft first")
        card_ids = [_card(store, config, row, number)["card_id"]
                    for number in (args.cards or "").replace(",", " ").split()]
    progress = Progress()
    try:
        result = prints.run(config, row["version_id"], what, card_ids, progress)
    finally:
        progress.end()
    for warning in result["warnings"]:
        print(f"  warning: {warning}")
    print(f"Printed {result['cards']} card(s) of {row['label']} into {result['folder']}: "
          f"{', '.join(result['files'])}")


# --- programs ----------------------------------------------------------------------------

def cmd_serve(config, args):
    server.serve(config, args.host, args.port)


def cmd_admin(config, args):
    admin.serve(config, args.host, args.port)


def cmd_password(config, args):
    first = getpass.getpass("New password for the admin page: ")
    auth.check_new_password(first)
    if getpass.getpass("The same again: ") != first:
        raise UserError("auth.mismatch", "the two passwords differ: nothing changed")
    auth.write_password(config.admin_password_file, first)
    with db.opened(config) as store:
        ended = auth.end_all_sessions(store)
    print(f"Password saved in {config.admin_password_file}; {ended} login(s) ended.")


def cmd_migrate(config, args):
    migrate.migrate(config, check_only=args.check)


# --- the parser --------------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hitstar-extended",
        description="Music cards from your own songs and photos: decks and their versions, "
                    "printing, the player and the admin page.",
        epilog="See README.md for a walk-through. Run a command with -h for its options.")
    parser.add_argument("--config", default="config.yaml", help="config file (config.yaml)")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    deck_option = argparse.ArgumentParser(add_help=False)
    deck_option.add_argument("-d", "--deck", help="the deck (default: deck in the config, or "
                                                  "the only one)")

    def command(group, name, func, text, deck=True):
        sub = group.add_parser(name, help=text, description=text,
                               parents=[deck_option] if deck else [])
        sub.set_defaults(func=func)
        return sub

    group = commands.add_parser("deck", help="list, create, rename and delete decks")
    group = group.add_subparsers(dest="action", required=True, metavar="ACTION")
    command(group, "list", cmd_deck_list, "the decks and their versions", deck=False)
    command(group, "create", cmd_deck_create, "a new deck, with an empty draft",
            deck=False).add_argument("name")
    command(group, "rename", cmd_deck_rename, "rename a deck (and its folder of prints)"
            ).add_argument("new_name", metavar="NEW_NAME")
    command(group, "delete", cmd_deck_delete, "delete a deck: its cards stop playing"
            ).add_argument("--yes", action="store_true", help="confirm")
    command(group, "log", cmd_deck_log, "what happened to a deck").add_argument(
        "-n", "--limit", type=int, default=30, help="entries (30)")

    group = commands.add_parser("version", help="list, show, start, commit and discard "
                                                "versions")
    group = group.add_subparsers(dest="action", required=True, metavar="ACTION")
    command(group, "list", cmd_version_list, "the deck's versions")
    sub = command(group, "show", cmd_version_show, "a version's cards, and what to fix "
                                                   "before committing")
    sub.add_argument("version", nargs="?", metavar="V",
                     help="draft, v1, 1 or its name (default: the draft, else the latest)")
    sub.add_argument("--cards", action="store_true", help="list the cards")
    sub.add_argument("--photos", action="store_true", help="list the photos")
    command(group, "new", cmd_version_new, "start a draft: a copy of the latest version"
            ).add_argument("--from", dest="base", metavar="V",
                           help="copy this committed version instead")
    command(group, "commit", cmd_version_commit, "make the draft the next version: its "
                                                 "cards play from then on"
            ).add_argument("--name", help="a name for it (its folder of prints)")
    command(group, "discard", cmd_version_discard, "delete the draft"
            ).add_argument("--yes", action="store_true", help="confirm")
    sub = command(group, "rename", cmd_version_rename, "name a committed version")
    sub.add_argument("version", metavar="V")
    sub.add_argument("name", nargs="?", help="its new name (none: back to v1, v2 ...)")

    group = commands.add_parser("songs", help="the draft's songs")
    group = group.add_subparsers(dest="action", required=True, metavar="ACTION")
    command(group, "add", cmd_songs_add, "add song files, or every song in folders"
            ).add_argument("paths", nargs="+", metavar="PATH")
    sub = command(group, "remove", cmd_songs_remove, "take songs out of the draft")
    sub.add_argument("paths", nargs="*", metavar="PATH", help="song files or folders")
    sub.add_argument("--card", action="append", type=int, metavar="N", help="card number")
    sub = command(group, "replace", cmd_songs_replace,
                  "play another file for a card (a better copy of its song); it keeps its "
                  "number and QR code")
    sub.add_argument("card", metavar="CARD", help="its number, or the file of its song")
    sub.add_argument("file", metavar="FILE")
    command(group, "relink", cmd_songs_relink, "find the song files of every deck that "
            "moved, in folders (default: the library folders)", deck=False
            ).add_argument("folders", nargs="*", metavar="FOLDER")

    group = commands.add_parser("photos", help="the draft's photos")
    group = group.add_subparsers(dest="action", required=True, metavar="ACTION")
    command(group, "add", cmd_photos_add, "add photo files, or every photo in folders"
            ).add_argument("paths", nargs="+", metavar="PATH")
    command(group, "remove", cmd_photos_remove, "take photos out of the draft"
            ).add_argument("paths", nargs="+", metavar="PATH")
    command(group, "relink", cmd_photos_relink, "find the photo files of every deck that "
            "moved or were renamed, in folders (default: the library folders)", deck=False
            ).add_argument("folders", nargs="*", metavar="FOLDER")
    sub = command(group, "year", cmd_photos_year, "set the year of photos", deck=False)
    sub.add_argument("paths", nargs="+", metavar="PATH")
    sub.add_argument("--year", required=True,
                     help="a year, or 'auto' to find it from the folder, name or camera")

    group = commands.add_parser("match", help="which photo goes on which card")
    group = group.add_subparsers(dest="action", required=True, metavar="ACTION")
    command(group, "shuffle", cmd_match_shuffle, "draw the photos again (those chosen by "
                                                 "hand stay)")
    sub = command(group, "set", cmd_match_set, "choose a card's photo")
    sub.add_argument("card", metavar="CARD", help="its number, or the file of its song")
    sub.add_argument("photo", metavar="PHOTO", help="a photo file")
    command(group, "auto", cmd_match_auto, "let chance choose a card's photo again"
            ).add_argument("card", metavar="CARD", help="its number, or the file of its song")

    sub = command(commands, "settings", cmd_settings,
                  "show a version's settings, or change the draft's: NAME=VALUE")
    sub.add_argument("changes", nargs="*", metavar="NAME=VALUE")
    sub.add_argument("--version", metavar="V", help="show this version's")

    group = commands.add_parser("tags", help="read and fix the tags of song files")
    group = group.add_subparsers(dest="action", required=True, metavar="ACTION")
    command(group, "show", cmd_tags_show, "the tags of song files", deck=False
            ).add_argument("paths", nargs="+", metavar="FILE")
    sub = command(group, "set", cmd_tags_set, "write tags into a song file", deck=False)
    sub.add_argument("file", metavar="FILE")
    for name in tags.FIELDS:
        sub.add_argument(f"--{name}")
    command(group, "history", cmd_tags_history, "the tag changes made", deck=False
            ).add_argument("-n", "--limit", type=int, default=30, help="entries (30)")
    command(group, "undo", cmd_tags_undo, "write back the tags a change replaced", deck=False
            ).add_argument("edit", type=int, metavar="EDIT", help="its number in 'history'")

    sub = command(commands, "print", cmd_print, "print a committed version into the output "
                                                "folder")
    sub.add_argument("version", nargs="?", metavar="V", help="default: the latest")
    what = sub.add_mutually_exclusive_group()
    what.add_argument("--changes", action="store_true",
                      help="only the cards that are new or changed since the version before")
    what.add_argument("--cards", metavar="N,N", help="only these cards (numbers)")
    what.add_argument("--test-sheet", action="store_true", help="only the first sheet")

    sub = command(commands, "serve", cmd_serve, "run the player website", deck=False)
    sub.add_argument("--host", default="0.0.0.0", help="address to listen on (0.0.0.0)")
    sub.add_argument("--port", type=int, default=8000, help="port (8000)")
    sub = command(commands, "admin", cmd_admin, "run the admin page", deck=False)
    sub.add_argument("--host", default="127.0.0.1", help="address to listen on (127.0.0.1)")
    sub.add_argument("--port", type=int, default=8001, help="port (8001)")
    command(commands, "password", cmd_password, "set the admin page's password (logs "
                                                "everyone out)", deck=False)
    command(commands, "migrate", cmd_migrate, "bring a database of hitstar-extended 1 up "
                                              "to date", deck=False
            ).add_argument("--check", action="store_true", help="only say what would happen")
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
        args.func(config, args)
    except (ConfigError, UserError, db.DatabaseError, migrate.MigrationError,
            framing.FramingError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
