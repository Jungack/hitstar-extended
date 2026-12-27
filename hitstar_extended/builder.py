"""The card builder: a command line for scanning, printing and managing decks.

Run it as `hitstar-extended ...` or `python -m hitstar_extended.builder ...`.
"""

import argparse
import sys
from datetime import date
from pathlib import Path

from . import db, framing, library, pictures, printing, rules
from .config import OUTPUT_FORMATS, ConfigError, load_config


class CommandError(Exception):
    """A problem to report to the user, without a traceback."""


# --- shared helpers --------------------------------------------------------------------

def _deck(store, name: str) -> dict:
    deck = store.deck(name)
    if deck is None:
        raise CommandError(f"no deck named {name!r} (see 'deck list'; the deck setting in "
                           f"the config names the deck used when a command names none)")
    return deck


def _version(store, deck: dict, ref: str) -> dict:
    version = store.version(deck["deck_id"], ref)
    if version is None:
        raise CommandError(f"deck {deck['name']!r} has no version {ref!r} "
                           f"(see 'version list {deck['name']}')")
    return version


def _version_folder(version: dict) -> str:
    return version["name"] or version["label"]


def _move_folder(old: Path, new: Path) -> bool:
    """Rename a folder of prints after a rename; False when there is none."""
    if not old.is_dir():
        return False
    if new.exists() and not new.samefile(old):  # the same folder: only upper/lower case
        raise CommandError(f"can't rename the folder {old} to {new}: that folder exists "
                           f"already. Move it away first.")
    try:
        old.rename(new)
    except OSError as exc:
        raise CommandError(f"can't rename the folder {old} to {new}: {exc}") from None
    return True


def _cards_by_number(store, deck: dict, numbers, deleted: bool = False) -> list[dict]:
    """The deck's cards with these numbers, which must all be active (or all deleted)."""
    cards = []
    for number in numbers:
        card = store.card(deck["deck_id"], number)
        if card is None:
            raise CommandError(f"deck {deck['name']!r} has no card {number}")
        if bool(card["deleted_at"]) != deleted:
            raise CommandError(f"card {number} is deleted: restore it first"
                               if card["deleted_at"] else f"card {number} is not deleted")
        cards.append(card)
    return cards


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a day like 2026-12-24") from None


def _parse_numbers(text: str) -> list[int]:
    try:
        return [int(part) for part in text.split(",") if part.strip()]
    except ValueError:
        raise CommandError(f"--cards wants card numbers like 3,7,12, got {text!r}") from None


def _print_cards(config, store, deck: dict, cards, args, folder_name: str, source: str) -> None:
    """Print cards into out_dir/<deck>/<folder_name>, or only their first sheet with --test-sheet."""
    if args.test_sheet:
        cards, folder_name, source = cards[:config.rows * config.cols], "test-sheet", "test sheet"
    if not cards:
        print("Nothing to print.")
        return
    unusable = config.base_url_unusable
    if unusable:
        raise CommandError(f"base_url is {config.base_url}: {unusable}, so the QR codes would "
                           f"never work. Set base_url in the config to the address of your "
                           f"server first (see README).")
    folder = (args.out_dir or config.output_dir) / deck["name"] / folder_name
    if config.picture_crop == "smart":
        missing = framing.missing_models(config.cache_dir)
        if missing:
            print(f"Downloading the people finders for smart cropping (about 36 MB, once) "
                  f"into {framing.model_folder(config.cache_dir)} ...", flush=True)
            for name in missing:
                framing.model_file(name, config.cache_dir)
        count = sum(1 for card in cards if card["picture"])
        print(f"Smart cropping: looking for people in {count} picture(s) "
              f"(about half a second each, the first time) ...", flush=True)
    result = printing.render(cards, config, pictures.deck_folder(deck, config), folder,
                             args.format or config.output_format,
                             {"deck": deck["name"], "source": source})
    for warning in result["warnings"]:
        print(f"warning: {warning}")
    made = []
    if "pdf" in result:
        made.append(f"{result['pages']}-page PDF")
    if result.get("jpgs"):
        made.append(f"{len(result['jpgs'])} JPG pages")
    print(f"Printed {len(cards)} card(s) ({source}): {' and '.join(made)} in {folder}")
    store.log(deck["deck_id"], "print", f"{len(cards)} card(s) ({source}) to {folder}")


def _card_table(cards, deleted: bool = False) -> None:
    print(f"{'No.':>4}  {'Year':4}  {'Artist':24}  {'Title':40}  "
          f"{'Deleted' if deleted else 'Picture'}")
    for card in cards:
        last = card["deleted_at"] if deleted else card["picture"] or "(no picture)"
        print(f"{card['card_number']:>4}  {card['year']:<4}  {card['artist'][:24]:24}  "
              f"{card['title'][:40]:40}  {last}")


def _report_scan(report: library.ScanReport, deck: dict) -> None:
    def section(title, lines):
        if lines:
            print(f"{title}:")
            for line in lines:
                print(f"  {line}")

    section(f"New cards ({len(report.created)})",
            [f"No. {c['card_number']:>3}  {library.describe(c)}  "
             f"{c['picture'] or '(no picture)'}" for c in report.created])
    section("Skipped (no card)", [f"{path}: {reason}" for path, reason in report.skipped])
    section("Same audio as another file (no second card)",
            [f"{path}  = {other}" for path, other in report.copies])
    section("Moved files (their cards, in every deck, now play the new file)",
            [f"{old} -> {new}" for old, new in report.moved])
    section("Song file not found: these cards can't play until a scan finds the file",
            [f"No. {number:>3}  {song}: {path}" for number, song, path in report.unplayable])
    section("Deleted cards stay deleted (use 'restore' to bring one back)",
            [f"{path}: card {number}" for path, number in report.deleted])
    section("Tags changed since the card was made (the card keeps its text)",
            [f"card {number}: now {tags}" for number, tags in report.changed])
    section("Possible duplicates: same artist and title, different audio (both have cards)",
            [f"{path}: like {other}" for path, other in report.similar])
    section("Excluded by pattern", report.excluded)
    section("Music folders not found", report.missing_folders)
    section("Pictures", report.picture_notes)
    if report.unpicked:
        print(f"{report.unpicked} song(s) have no card in this deck. pick_songs is on, so pick "
              f"the ones you want: --only 'Artist/*', --since YYYY-MM-DD or --folder DIR.")
    print(f"Deck {deck['name']!r}: {len(report.created)} new card(s), "
          f"{len(report.existing)} already had one, {len(report.skipped)} file(s) skipped"
          + (f", {len(report.unplayable)} card(s) can't play." if report.unplayable else "."))


def _scan(config, store, args) -> tuple[dict, library.ScanReport]:
    deck = store.deck(args.deck)
    if deck is None:
        if store.decks():  # a typo or an old name must not start a second deck
            raise CommandError(f"no deck named {args.deck!r}: 'deck list' shows the decks, "
                               f"'deck create' makes a new one, and the deck setting in the "
                               f"config names the deck used when a command names none")
        deck = store.create_deck(args.deck)  # the first scan makes the first deck
    folders = args.folder or config.music_folders
    if not folders:
        raise CommandError("no music folders: set music_folders in the config or use --folder")
    picked = bool(args.folder or args.only or args.since)
    report = library.scan(store, deck, folders, config, rebalance=args.rebalance,
                          only=args.only, since=args.since,
                          new_cards=picked or not config.pick_songs,
                          replace_missing_pictures=args.replace_missing_pictures,
                          music_excludes=[*config.music_excludes, *args.exclude],
                          picture_excludes=[*config.picture_excludes, *args.exclude_picture])
    _report_scan(report, deck)
    return deck, report


# --- commands --------------------------------------------------------------------------

def cmd_scan(config, store, args):
    _scan(config, store, args)


def cmd_batch(config, store, args):
    deck, report = _scan(config, store, args)
    cards = report.created
    if args.reprint_existing:
        cards = sorted(cards + report.existing, key=lambda card: card["card_number"])
    _print_cards(config, store, deck, cards, args, "batch",
                 "new and found cards" if args.reprint_existing else "new cards")


def cmd_print(config, store, args):
    deck = _deck(store, args.deck)
    if args.version:
        if args.cards:
            raise CommandError("--cards picks cards of the draft; use 'reprint --version' "
                               "for single cards of a version")
        version = _version(store, deck, args.version)
        cards = store.version_cards(version["version_id"])
        folder = _version_folder(version)
        source = f"version {folder}"
    elif args.cards:
        cards = _cards_by_number(store, deck, _parse_numbers(args.cards))
        folder, source = "reprint", "selected cards"
    else:
        cards, folder, source = store.cards(deck["deck_id"]), "draft", "draft"
    _print_cards(config, store, deck, cards, args, folder, source)


def cmd_reprint(config, store, args):
    deck = _deck(store, args.deck)
    if args.version:
        version = _version(store, deck, args.version)
        wanted = set(args.numbers)
        cards = [card for card in store.version_cards(version["version_id"])
                 if card["card_number"] in wanted]
        missing = wanted - {card["card_number"] for card in cards}
        if missing:
            raise CommandError(f"version {args.version} has no card(s) "
                               f"{', '.join(map(str, sorted(missing)))}")
    else:
        cards = _cards_by_number(store, deck, args.numbers)
    _print_cards(config, store, deck, cards, args, "reprint", "reprint, same QR codes")


def cmd_list(config, store, args):
    deck = _deck(store, args.deck)
    if args.version:
        version = _version(store, deck, args.version)
        cards = store.version_cards(version["version_id"])
        deleted = store.version_cards(version["version_id"], deleted=True)
        print(f"Deck {deck['name']!r}, version {_version_folder(version)} "
              f"({version['created_at']}): {len(cards)} card(s), {len(deleted)} deleted")
    else:
        cards = store.cards(deck["deck_id"])
        deleted = store.cards(deck["deck_id"], deleted=True)
        print(f"Deck {deck['name']!r} (draft): {len(cards)} card(s), {len(deleted)} deleted, "
              f"pictures from {pictures.deck_folder(deck, config)}")
    if cards:
        _card_table(cards)
    if deleted and args.show_deleted:
        print("\nDeleted:")
        _card_table(deleted, deleted=True)
    elif deleted:
        print(f"({len(deleted)} deleted card(s) not shown: add --show-deleted)")
    skipped = [] if args.version else store.skipped()
    if skipped:
        print("\nSkipped by the last scan:")
        for row in skipped:
            print(f"  {row['path']}: {row['reason']}")
    if cards:
        by_year = config.pictures_by_year
        print("\nPictures per year (cards per picture):" if by_year
              else "\nPictures (cards per picture):")
        for key, use in pictures.distribution(cards, by_year).items():
            print(f"  {key}: " + ", ".join(f"{name} x{count}" for name, count in use.items()))
    gone = library.unplayable(store, deck["deck_id"], config.music_folders)
    if gone:
        print("\nSong file not found in the music folders: these cards can't play")
        for number, song, path in gone:
            print(f"  No. {number:>3}  {song}: {path}")
    print(f"\n{len(gone)} card(s) can't play: their song file is missing." if gone
          else "\nEvery card's song file is there: all cards can play.")


def cmd_delete(config, store, args):
    deck = _deck(store, args.deck)
    for card in _cards_by_number(store, deck, args.numbers):
        store.set_deleted(card["card_id"], True)
    numbers = ", ".join(map(str, args.numbers))
    store.log(deck["deck_id"], "delete", f"deleted card(s) {numbers}")
    print(f"Deleted card(s) {numbers} from the draft of deck {deck['name']!r}. Their QR codes "
          f"stop working unless a committed version has them; 'restore' brings them back.")


def cmd_restore(config, store, args):
    deck = _deck(store, args.deck)
    for card in _cards_by_number(store, deck, args.numbers, deleted=True):
        store.set_deleted(card["card_id"], False)
    numbers = ", ".join(map(str, args.numbers))
    store.log(deck["deck_id"], "restore", f"restored card(s) {numbers}")
    print(f"Restored card(s) {numbers}, with the same QR codes.")


def cmd_deck_create(config, store, args):
    args.name = db.check_name(args.name, "deck")
    if store.deck(args.name) is not None:
        raise CommandError(f"deck {args.name!r} already exists")
    if args.version and not args.frm:
        raise CommandError("--version only works together with --from")
    folder = Path(args.picture_folder).resolve() if args.picture_folder else None
    if folder and not folder.is_dir():
        raise CommandError(f"picture folder {folder} not found")
    source = _deck(store, args.frm) if args.frm else None
    deck = store.create_deck(args.name, folder)
    if source is None:
        store.log(deck["deck_id"], "create", "created")
        print(f"Created deck {args.name!r} (pictures from {pictures.deck_folder(deck, config)}).")
        return
    if args.version:
        version = _version(store, source, args.version)
        cards = store.version_cards(version["version_id"])
        origin = f"{source['name']} version {_version_folder(version)}"
    else:
        cards, origin = store.cards(source["deck_id"]), f"{source['name']} draft"
    same_pictures = pictures.deck_folder(source, config) == pictures.deck_folder(deck, config)
    for card in cards:
        store.add_card(deck["deck_id"], card["card_number"], library.new_token(),
                       card["content_hash"], card["year"], card["artist"], card["title"],
                       card["album"], card["picture"] if same_pictures else None)
    store.log(deck["deck_id"], "create", f"copied {len(cards)} card(s) from {origin}")
    print(f"Created deck {args.name!r} with {len(cards)} card(s) from {origin}: same numbers, "
          f"new QR codes, " + ("same pictures." if same_pictures else
                              "no pictures yet (scan gives them pictures)."))


def cmd_deck_list(config, store, args):
    decks = store.decks()
    if not decks:
        print("No decks yet: run scan, or deck create NAME.")
    width = max([20, *(len(deck["name"]) for deck in decks)])
    for deck in decks:
        mark = "*" if deck["name"] == config.deck else " "
        print(f"{mark} {deck['name']:{width}} {deck['active']:>4} card(s), "
              f"{deck['deleted']:>3} deleted, {deck['with_picture']:>4} with picture, "
              f"{deck['versions']:>2} version(s), pictures from "
              f"{pictures.deck_folder(deck, config)}")
    if decks:
        print(f"(* the deck commands use when they name none: deck {config.deck!r} in the "
              f"config)" if any(d["name"] == config.deck for d in decks) else
              f"(the config's deck {config.deck!r} doesn't exist: commands need --deck)")


def cmd_deck_log(config, store, args):
    deck = _deck(store, args.name)
    entries = store.logs(deck["deck_id"], args.limit)
    if not entries:
        print(f"No history for deck {args.name!r} yet.")
    for row in entries:
        print(f"  {row['created_at']}  {row['action']:8}  {row['summary']}")


def cmd_deck_rename(config, store, args):
    """A new name for the deck and its folder of prints. The cards, their numbers and QR
    codes, and the versions don't change: printed cards keep working."""
    deck = _deck(store, args.old_name)
    new_name = db.check_name(args.new_name, "deck")
    if new_name == deck["name"]:
        raise CommandError(f"deck {new_name!r} has that name already")
    if store.deck(new_name) is not None:
        raise CommandError(f"deck {new_name!r} already exists")
    store.rename_deck(deck["deck_id"], new_name)
    store.log(deck["deck_id"], "rename", f"renamed from {deck['name']!r}")
    folder = config.output_dir / new_name
    if _move_folder(config.output_dir / deck["name"], folder):
        for run in sorted(folder.iterdir()):
            if run.is_dir():
                printing.update_manifest(run, deck=new_name)
        moved = f" Its prints are in {folder} now."
    else:
        moved = ""
    print(f"Renamed deck {deck['name']!r} to {new_name!r}.{moved} Printed cards keep working: "
          f"their QR codes don't change.")
    if config.deck == deck["name"]:
        print(f"Set 'deck: {new_name}' in the config, so that commands without --deck use "
              f"this deck.")


def cmd_deck_pictures(config, store, args):
    deck = _deck(store, args.name)
    folder = Path(args.folder).expanduser().resolve() if args.folder else None
    if folder and not folder.is_dir():
        raise CommandError(f"picture folder {folder} not found")
    store.set_picture_folder(deck["deck_id"], folder)
    where = pictures.deck_folder(store.deck(args.name), config)
    store.log(deck["deck_id"], "pictures", f"pictures from {where}")
    print(f"Deck {args.name!r} takes its pictures from {where} now.")
    missing = [card["card_number"] for card in store.cards(deck["deck_id"])
               if card["picture"] and not (where / card["picture"]).is_file()]
    if missing:
        print(f"{len(missing)} card(s) don't find their picture there: "
              f"{', '.join(map(str, missing))}. 'scan' lists them; 'scan "
              f"--replace-missing-pictures' gives them other pictures.")


def cmd_deck_delete(config, store, args):
    deck = _deck(store, args.name)
    if not args.yes:
        raise CommandError(f"deleting deck {args.name!r} removes its cards, versions and history "
                           f"for good, and its QR codes stop working: add --yes to confirm")
    store.delete_deck(deck["deck_id"])
    print(f"Deleted deck {args.name!r}.")


def cmd_version_list(config, store, args):
    deck = _deck(store, args.name)
    print(f"Deck {deck['name']!r}:")
    versions = store.versions(deck["deck_id"])
    if not versions:
        print("  no versions yet: 'version commit' freezes the draft as v1")
    for version in versions:
        name = f" ({version['name']})" if version["name"] else ""
        print(f"  {version['label'] + name:24} {version['created_at']}  "
              f"{version['active']:>4} card(s), {version['deleted']:>3} deleted, "
              f"{version['with_picture']:>4} with picture")
    draft = next(d for d in store.decks() if d["deck_id"] == deck["deck_id"])
    print(f"  {'draft':24} {'(not committed)':25}  {draft['active']:>4} card(s), "
          f"{draft['deleted']:>3} deleted")


def cmd_version_commit(config, store, args):
    deck = _deck(store, args.name)
    version = store.commit_version(deck["deck_id"], args.version_name)
    count = len(store.version_cards(version["version_id"]))
    store.log(deck["deck_id"], "commit", f"committed {_version_folder(version)} ({count} cards)")
    print(f"Committed the draft of {deck['name']!r} as {version['label']}"
          + (f" named {version['name']!r}" if version["name"] else "")
          + f": {count} card(s). Their QR codes keep working whatever happens to the draft.")


def cmd_version_rewind(config, store, args):
    deck = _deck(store, args.name)
    version = _version(store, deck, args.version)
    if not args.yes:
        raise CommandError(f"rewinding replaces the draft of {args.name!r} with "
                           f"{args.version} and loses the changes made since: add --yes")
    store.rewind(deck["deck_id"], version["version_id"])
    store.log(deck["deck_id"], "rewind", f"draft rewound to {_version_folder(version)}")
    print(f"The draft of {args.name!r} is {_version_folder(version)} again "
          f"({len(store.cards(deck['deck_id']))} card(s)).")


def cmd_version_rename(config, store, args):
    """Another name for a version, and for its folder of prints. Its label (v1, v2 ...),
    cards and QR codes stay the same; the label itself as new name removes the name."""
    deck = _deck(store, args.name)
    version = _version(store, deck, args.version)
    name = None if args.new_name == version["label"] else args.new_name
    old = _version_folder(version)
    name = store.rename_version(deck["deck_id"], version["version_id"], name)
    new = name or version["label"]
    if new == old:
        raise CommandError(f"version {version['label']} is called {old!r} already")
    store.log(deck["deck_id"], "rename", f"version {version['label']}: {old!r} -> {new!r}")
    folder = config.output_dir / deck["name"] / new
    moved = ""
    if _move_folder(config.output_dir / deck["name"] / old, folder):
        printing.update_manifest(folder, source=f"version {new}")
        moved = f" Its prints are in {folder} now."
        if any(folder.glob("rules-*.pdf")):
            moved += f" Make its rules again for the new name: rules --version {version['label']}"
    print(f"Version {version['label']} of {deck['name']!r} is called {new!r} now.{moved}")


def cmd_rules(config, store, args):
    """The rules of the game as one A4 page per language, next to the version's prints."""
    deck = _deck(store, args.deck)
    if args.version:
        version = _version(store, deck, args.version)
        cards = store.version_cards(version["version_id"])
        folder_name = _version_folder(version)
    else:
        version, cards, folder_name = None, store.cards(deck["deck_id"]), "draft"
    if not cards:
        raise CommandError(f"deck {deck['name']!r} has no cards: the rules describe them")
    folder = (args.out_dir or config.output_dir) / deck["name"] / folder_name
    folder.mkdir(parents=True, exist_ok=True)
    languages = list(dict.fromkeys(args.lang or rules.LANGUAGES))
    years = [card["year"] for card in cards]
    for lang in languages:
        rules.write(folder / f"rules-{lang}.pdf", lang, deck["name"], years, version,
                    date.today())
    what = f"{len(cards)} card(s) of {'the draft' if version is None else folder_name}"
    print(f"Rules for {what} in {folder}: "
          + ", ".join(f"rules-{lang}.pdf" for lang in languages))
    store.log(deck["deck_id"], "rules", f"rules ({', '.join(languages)}) for {what}")


def cmd_version_show(config, store, args):
    args.deck = args.name
    cmd_list(config, store, args)


# --- the command line ------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hitstar-extended", description="hitstar-extended: make and print the cards")
    parser.add_argument("--config", default="config.yaml", help="config file (config.yaml)")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(parent, name, func, text, deck=True):
        sub = parent.add_parser(name, help=text, description=text)
        sub.set_defaults(func=func)
        if deck:
            sub.add_argument("--deck", help="deck name (default: deck in the config)")
        return sub

    def deck_name(sub):  # the deck as first word, which can be left out
        sub.add_argument("name", nargs="?", metavar="DECK",
                         help="deck name (default: deck in the config)")

    def scan_options(sub):
        sub.add_argument("--folder", action="append", type=Path,
                         help="scan this music folder instead of music_folders (repeatable)")
        sub.add_argument("--only", action="append", default=[], metavar="GLOB",
                         help="only music files matching this pattern, e.g. 'Artist/*' or "
                              "'*Title*' (repeatable)")
        sub.add_argument("--since", type=_day, metavar="YYYY-MM-DD",
                         help="only music files from this day on")
        sub.add_argument("--rebalance", action="store_true",
                         help="give every card its picture again, spread evenly")
        sub.add_argument("--replace-missing-pictures", action="store_true",
                         help="give cards whose picture file is gone another picture")
        sub.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                         help="skip music files matching this pattern (repeatable)")
        sub.add_argument("--exclude-picture", action="append", default=[], metavar="GLOB",
                         help="skip pictures matching this pattern (repeatable)")

    def print_options(sub):
        sub.add_argument("--out-dir", type=Path,
                         help="output folder, instead of output_dir in the config")
        sub.add_argument("--format", choices=OUTPUT_FORMATS, help="instead of output_format")
        sub.add_argument("--test-sheet", action="store_true",
                         help="print only the first sheet into test-sheet/, to check the duplex "
                              "alignment")

    scan_options(command(commands, "scan", cmd_scan, "find new songs and make cards for them"))
    sub = command(commands, "batch", cmd_batch, "scan, then print the new cards")
    scan_options(sub)
    print_options(sub)
    sub.add_argument("--reprint-existing", action="store_true",
                     help="also print the cards the scanned songs already had (same QR codes)")
    sub = command(commands, "print", cmd_print, "print the draft, some cards, or a version")
    print_options(sub)
    sub.add_argument("--version", metavar="V", help="print a committed version (v1 or its name)")
    sub.add_argument("--cards", metavar="LIST", help="only these card numbers, e.g. 3,7,12")
    sub = command(commands, "reprint", cmd_reprint, "print lost cards again, same QR codes")
    sub.add_argument("numbers", nargs="+", type=int, help="card numbers")
    sub.add_argument("--version", metavar="V", help="exactly as printed in this version")
    print_options(sub)
    sub = command(commands, "list", cmd_list, "show cards, skipped files and picture use")
    sub.add_argument("--version", metavar="V", help="a committed version instead of the draft")
    sub.add_argument("--show-deleted", action="store_true", help="also list deleted cards")
    sub = command(commands, "rules", cmd_rules, "the rules of the game for a version, as "
                  "A4 PDFs in French and English")
    sub.add_argument("--version", metavar="V", help="for a committed version (default: draft)")
    sub.add_argument("--lang", action="append", choices=rules.LANGUAGES,
                     help="only this language (repeatable; default: all)")
    sub.add_argument("--out-dir", type=Path,
                     help="output folder, instead of output_dir in the config")
    sub = command(commands, "delete", cmd_delete, "take cards out of the draft (restorable)")
    sub.add_argument("numbers", nargs="+", type=int, help="card numbers")
    sub = command(commands, "restore", cmd_restore, "bring deleted cards back, same QR codes")
    sub.add_argument("numbers", nargs="+", type=int, help="card numbers")

    decks = commands.add_parser("deck", help="create, copy, rename and delete decks")
    decks = decks.add_subparsers(dest="deck_command", required=True)
    sub = command(decks, "create", cmd_deck_create, "create a deck, or copy one", deck=False)
    sub.add_argument("name")
    sub.add_argument("--picture-folder", help="its own pictures folder (default: pictures_folder)")
    sub.add_argument("--from", dest="frm", metavar="DECK",
                     help="copy the active cards of DECK (new QR codes, same numbers)")
    sub.add_argument("--version", metavar="V", help="with --from: copy this version")
    command(decks, "list", cmd_deck_list, "list decks", deck=False)
    sub = command(decks, "log", cmd_deck_log, "show a deck's history", deck=False)
    deck_name(sub)
    sub.add_argument("--limit", type=int, default=20, help="number of entries (20)")
    sub = command(decks, "rename", cmd_deck_rename,
                  "rename a deck and its folder of prints (QR codes stay)", deck=False)
    sub.add_argument("old_name")
    sub.add_argument("new_name")
    sub = command(decks, "pictures", cmd_deck_pictures,
                  "change where a deck takes its pictures from", deck=False)
    sub.add_argument("name")
    sub.add_argument("folder", nargs="?",
                     help="the deck's own pictures folder; leave it out to use pictures_folder")
    sub = command(decks, "delete", cmd_deck_delete, "delete a deck for good", deck=False)
    sub.add_argument("name")
    sub.add_argument("--yes", action="store_true", help="confirm")

    versions = commands.add_parser("version",
                                   help="commit, list, show, rename and rewind versions")
    versions = versions.add_subparsers(dest="version_command", required=True)
    sub = command(versions, "list", cmd_version_list, "list a deck's versions", deck=False)
    deck_name(sub)
    sub = command(versions, "commit", cmd_version_commit, "freeze the draft as v1, v2 ...",
                  deck=False)
    deck_name(sub)
    sub.add_argument("--name", dest="version_name", metavar="NAME",
                     help="also call the version NAME")
    sub = command(versions, "rename", cmd_version_rename,
                  "call a version another name, and its folder of prints (QR codes stay)",
                  deck=False)
    deck_name(sub)
    sub.add_argument("version", metavar="V", help="v1, v2 ... or its name")
    sub.add_argument("new_name", metavar="NEW_NAME", help="its new name; its label (v2) "
                     "removes the name")
    sub = command(versions, "rewind", cmd_version_rewind, "make a version the draft again",
                  deck=False)
    deck_name(sub)
    sub.add_argument("version", metavar="V")
    sub.add_argument("--yes", action="store_true", help="confirm losing draft changes")
    sub = command(versions, "show", cmd_version_show, "list a version's cards", deck=False)
    deck_name(sub)
    sub.add_argument("version", metavar="V")
    sub.add_argument("--show-deleted", action="store_true", help="also list deleted cards")
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
        for name in ("deck", "name"):  # a deck the command line leaves out: the config's
            if getattr(args, name, "") is None:
                setattr(args, name, config.deck)
        with db.opened(config) as store:
            args.func(config, store, args)
    except (CommandError, ConfigError, db.DatabaseError, db.InvalidName,
            framing.FramingError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
