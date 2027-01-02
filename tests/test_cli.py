"""The command line: every step from a new deck to printed cards."""

import json
import subprocess
import sys

import pytest
import yaml

from hitstar_extended import cli, db, decks
from tests.conftest import PROJECT

SINGLE = "music/Singles/Unknown Garage Band - Demo Take 3.mp3"  # a song without a year


@pytest.fixture
def run(config, library, tmp_path, capsys, monkeypatch):
    """Run the command line with a config file made from the test config; returns what
    it printed. Paths count from the library folder."""
    settings = {
        "library_folders": [str(library)], "db_path": str(config.db_path),
        "output_dir": str(config.output_dir), "base_url": config.base_url,
        "db_backend": config.db_backend, "db_socket": config.db_socket,
        "db_user": config.db_user, "db_name": config.db_name, "output_format": "pdf",
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(settings))
    monkeypatch.chdir(library)

    def run(*args, ok=True):
        code = cli.main(["--config", str(path), *map(str, args)])
        out, err = capsys.readouterr()
        assert (code == 0) == ok, out + err
        return out + err

    run.config_path = path
    return run


def set_config(run, **settings):
    values = yaml.safe_load(run.config_path.read_text())
    values.update(settings)
    run.config_path.write_text(yaml.safe_dump(values, allow_unicode=True))


def manifest(folder) -> dict:
    return json.loads((folder / "manifest.json").read_text())


def test_from_a_new_deck_to_printed_cards(run, config, library):
    assert "No decks yet" in run("deck", "list")
    assert "Created deck 'Family' with an empty draft" in run("deck", "create", "Family")
    out = run("songs", "add", "music/Grauwerk", SINGLE)
    assert "4 song(s) added" in out
    out = run("photos", "add", "pictures")
    assert "10 photo(s) added" in out
    out = run("version", "show")
    assert "Family draft (draft)" in out and "cards: 4" in out
    assert "To fix before committing:" in out and "no year in the file's tags" in out
    assert "can't be committed yet: 1 thing(s) to fix first" in run("version", "commit",
                                                                     ok=False)
    assert "Demo Take 3 (1999)" in run("tags", "set", SINGLE, "--year", "1999")
    out = run("version", "commit", "--name", "Noël 2026")
    assert "Committed v1: 4 cards (4 new, 0 changed, 0 removed)" in out
    out = run("version", "list")
    assert "v1 'Noël 2026': 4 cards, 10 photos, committed" in out

    out = run("print")
    folder = config.output_dir / "Family" / "Noël 2026"
    assert f"Printed 4 card(s) of v1 into {folder}" in out
    assert sorted(path.name for path in folder.iterdir()) == \
        ["cards.pdf", "manifest.json", "rules-en.pdf", "rules-fr.pdf"]

    assert "Started a draft with 4 cards" in run("version", "new")
    assert "3 card(s) taken out of the draft" in run("songs", "remove", "music/Grauwerk")
    out = run("songs", "add", "music/Grauwerk/Betonblumen/01. Regen über Köln.flac",
              "music/Mira Solenne")
    assert "2 song(s) added, 1 came back with their old card" in out
    with db.opened(config) as store:
        draft = decks.draft(store, decks.deck_named(store, "Family")["deck_id"])
        back = next(c for c in decks.card_rows(store, draft["version_id"])
                    if c["title"] == "Regen über Köln")
    photo = library / "pictures/2012/beach.png"
    assert "shows" in run("match", "set", back["card_number"], photo)
    out = run("version", "show", "--cards")
    assert "photo: beach.png (by hand)" in out
    assert "chance chooses its photo again" in run("match", "auto", back["card_number"])
    assert "got another photo" in run("match", "shuffle")
    out = run("settings", "match=random", "rows=2")
    assert "draft: any photo;" in out and "rows = 2" in out
    assert "rows and cols must be between 1 and 20" in run("settings", "rows=0", ok=False)
    out = run("version", "commit")
    assert "Committed v2: 4 cards" in out

    run("print", "--changes")
    changes = config.output_dir / "Family" / "v2" / "changes"
    assert len(manifest(changes)["cards"]) >= 2  # at least the 2 new ones
    run("print", "v1", "--cards", "1,2")
    assert manifest(folder / "selection")["cards"] == [1, 2]
    run("print", "--test-sheet")
    assert (config.output_dir / "Family" / "v2" / "test-sheet" / "cards.pdf").is_file()
    log = run("deck", "log")
    for action in ("create", "commit", "print", "draft"):
        assert f" {action} " in log


def test_tags_show_history_and_undo(run, library):
    out = run("tags", "show", "music/Grauwerk/Betonblumen/02. Stille Straßen.flac", SINGLE)
    assert "artist: Grauwerk" in out and "year:   1994" in out and "year:   no year" in out
    run("tags", "set", SINGLE, "--year", "1999", "--title", "Demo")
    history = run("tags", "history")
    assert "year: None -> 1999" in history and "title: 'Demo Take 3' -> 'Demo'" in history
    edit = history.split()[0]
    assert "can't be empty" in run("tags", "set", SINGLE, "--artist", " ", ok=False)
    assert "the file had no year before" in run("tags", "undo", edit, ok=False)
    assert "give --artist, --title, --album or --year" in run("tags", "set", SINGLE, ok=False)
    assert "is not in a library folder" in run("tags", "show", "/etc/hostname", ok=False)


def test_photo_years(run, library):
    out = run("photos", "year", "pictures/2000/PARTY.JPG", "--year", "1996")
    assert "1996 (manual)" in out
    assert "2000 (folder)" in run("photos", "year", "pictures/2000/PARTY.JPG", "--year",
                                  "auto")
    assert "must be a year" in run("photos", "year", "pictures/2000", "--year", "96",
                                   ok=False)


def test_moved_songs_are_found_again(run, library):
    run("deck", "create", "Family")
    run("songs", "add", "music/Hollow Pines")
    song = library / "music/Hollow Pines/Static Season/02 Nachtzug.mp3"
    moved = library / "music/Moved/02 Nachtzug.mp3"
    moved.parent.mkdir()
    song.rename(moved)
    assert "the song file is gone" in run("version", "show")
    run("deck", "create", "Friends")  # relink looks at every deck
    out = run("songs", "relink")
    assert f"{song}\n    -> {moved}" in out and "Found 1 of 1 moved song(s)." in out
    assert "Every song file is where it was." in run("songs", "relink")


def test_moved_photos_are_found_again(run, library):
    run("deck", "create", "Family")
    run("photos", "add", "pictures/2012")
    photo = library / "pictures/2012/beach.png"
    moved = library / "Shared/Anna/beach 2012.png"
    moved.parent.mkdir(parents=True)
    photo.rename(moved)
    assert "1 photo file(s) are gone: 'photos relink' finds moved files" in \
        run("version", "show")
    out = run("photos", "relink")
    assert f"{photo}\n    -> {moved}" in out and "Found 1 of 1 moved photo(s)." in out
    assert "Every photo file is where it was." in run("photos", "relink")


def test_names_and_renames(run, config):
    for name in ("..", "a/b", ".hidden", "a\\b", "end."):
        assert "is not allowed" in run("deck", "create", name, ok=False)
    run("deck", "create", "Family")
    run("songs", "add", "music/Neon Avenue")
    run("version", "commit")
    run("print", "--test-sheet")
    out = run("deck", "rename", "Les tubes de la famille Dupont")
    assert "Renamed to 'Les tubes de la famille Dupont'" in out
    assert (config.output_dir / "Les tubes de la famille Dupont" / "v1").is_dir()
    assert "there is no deck named 'Family'" in run("version", "list", "-d", "Family",
                                                    ok=False)
    run("deck", "create", "Party")
    assert "there are several decks: name one with -d DECK" in run("version", "list",
                                                                  ok=False)
    set_config(run, deck="Les tubes de la famille Dupont")
    assert "v1 is now called 'Été'" in run("version", "rename", "v1", "Été")
    assert (config.output_dir / "Les tubes de la famille Dupont" / "Été").is_dir()
    for bad in ("v2", "draft", "changes", "a/b"):
        assert "error:" in run("version", "rename", "v1", bad, ok=False)
    assert "v1 is now called 'v1'" in run("version", "rename", "v1")
    assert "deleting a deck stops all its cards" in run("deck", "delete", ok=False)
    assert "Deleted deck 'Party'" in run("deck", "delete", "-d", "Party", "--yes")


def test_drafts(run):
    run("deck", "create", "Family")
    assert "has a draft already" in run("version", "new", ok=False)
    assert "discarding the draft loses its changes: add --yes" in run("version", "discard",
                                                                      ok=False)
    assert "Draft discarded." in run("version", "discard", "--yes")
    assert "nothing is committed yet" in run("print", ok=False)
    assert "Started a draft with 0 cards" in run("version", "new")
    assert "the version has no cards" in run("version", "show")


@pytest.mark.parametrize("url, reason", [
    ("http://localhost:8000", "phones can't open that address"),
    ("https://cards.example.com", "that is an example address"),  # config.example.yaml's
])
def test_printing_refuses_qr_codes_that_phones_cannot_open(run, url, reason):
    run("deck", "create", "Family")
    run("songs", "add", "music/Neon Avenue")
    run("version", "commit")
    set_config(run, base_url=url)
    assert reason in run("print", ok=False)


def test_the_password_command(run, config, monkeypatch):
    answers = iter(["short", "a long password", "another one",
                    "a long password", "a long password"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    assert "at least 10 characters" in run("password", ok=False)
    assert "the two passwords differ" in run("password", ok=False)
    assert "Password saved in" in run("password")
    assert config.admin_password_file.read_text().startswith("scrypt$")
    assert oct(config.admin_password_file.stat().st_mode)[-3:] == "600"


def test_errors_are_short_messages(run, tmp_path):
    assert "there is no deck yet" in run("version", "list", ok=False)
    run("deck", "create", "Family")
    assert "has no version 'v9'" in run("print", "v9", ok=False)
    assert "up to date already" in run("migrate", "--check")
    bad = tmp_path / "bad.yaml"
    bad.write_text("card_width_cm: 9\n")
    assert cli.main(["--config", str(bad), "deck", "list"]) == 1


def test_command_line_entry_points():
    for command in ([sys.executable, "-m", "hitstar_extended.cli", "songs", "add", "--help"],
                    [str(PROJECT / ".venv/bin/hitstar-extended"), "songs", "add", "--help"]):
        out = subprocess.run(command, capture_output=True, text=True, check=True).stdout
        assert "add song files, or every song in folders" in out
    for command in ([str(PROJECT / ".venv/bin/hitstar-extended-server"), "--help"],
                    [str(PROJECT / ".venv/bin/hitstar-extended"), "serve", "--help"]):
        out = subprocess.run(command, capture_output=True, text=True, check=True).stdout
        assert "the player website" in out and "--no-admin" in out
