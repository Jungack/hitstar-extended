import json
import shutil
import subprocess
import sys

import pypdfium2
import pytest
import yaml

from hitstar_extended import builder, db
from tests.conftest import PROJECT
from tests.helpers import MUSIC, MUSIC_LATER, copy_tree


@pytest.fixture
def run(config, tmp_path, capsys, monkeypatch):
    """Run the builder with a config file made from the test config; returns its output."""
    settings = {
        "music_folders": [str(MUSIC)], "pictures_folder": str(config.pictures_folder),
        "db_path": str(config.db_path), "base_url": config.base_url,
        "db_backend": config.db_backend, "db_socket": config.db_socket,
        "db_user": config.db_user, "db_name": config.db_name, "output_format": "pdf",
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(settings))
    monkeypatch.chdir(tmp_path)

    def run(*args, ok=True):
        code = builder.main(["--config", str(path), *map(str, args)])
        out, err = capsys.readouterr()
        assert (code == 0) == ok, out + err
        return out + err

    run.config_path = path
    return run


def cards_of(config, deck="default"):
    with db.opened(config) as store:
        return store.cards(store.deck(deck)["deck_id"])


def manifest(tmp_path, *parts, deck="default"):
    return json.loads((tmp_path / "output" / deck / "/".join(parts) /
                       "manifest.json").read_text())


def set_config(run, **settings):
    values = yaml.safe_load(run.config_path.read_text())
    values.update(settings)
    run.config_path.write_text(yaml.safe_dump(values, allow_unicode=True))


def pdf_text(path) -> str:
    """The text of a one-page A4 PDF, its white space made single spaces."""
    document = pypdfium2.PdfDocument(str(path))
    try:
        assert len(document) == 1
        page = document[0]
        assert [round(side) for side in page.get_size()] == [595, 842]
        return " ".join(page.get_textpage().get_text_range().split())
    finally:
        document.close()


def test_scan_reports_and_list_shows_the_deck(run):
    out = run("scan")
    assert "Deck 'default': 18 new card(s), 0 already had one, 1 file(s) skipped." in out
    assert "Demo Take 3.mp3: no year tag" in out
    assert "Same audio as another file" in out and "telephone summer (1).mp3" in out
    assert "Warnings" not in out  # Ogg files no longer need one: the player converts them
    out = run("list")
    assert "Deck 'default' (draft): 18 card(s), 0 deleted" in out
    assert "Millennium Bug Blues" in out and "Skipped by the last scan" in out
    assert "2000: 2000/DSC00042.jpg x2" in out


def test_list_shows_picture_use_over_all_years_when_years_are_off(run, monkeypatch):
    monkeypatch.setenv("HITSTAR_EXTENDED_PICTURES_BY_YEAR", "false")
    assert "(no picture)" not in run("scan")
    out = run("list")
    assert "Pictures (cards per picture):\n  any year: 1985/scan_1985_001.jpg x2," in out
    assert "Pictures per year" not in out


def test_batches_print_only_new_cards_and_reprints_are_identical(run, config, tmp_path):
    run("batch")
    assert len(manifest(tmp_path, "batch")["cards"]) == 18
    run("batch", "--folder", MUSIC_LATER)
    assert sorted(manifest(tmp_path, "batch")["cards"]) == [19, 20, 21]
    out = run("batch", "--folder", MUSIC, "--folder", MUSIC_LATER)
    assert "0 new card(s), 21 already had one" in out and "Nothing to print." in out

    run("batch", "--folder", MUSIC, "--folder", MUSIC_LATER, "--reprint-existing")
    run("print")
    batch = (tmp_path / "output/default/batch/cards.pdf").read_bytes()
    assert batch == (tmp_path / "output/default/draft/cards.pdf").read_bytes()
    run("batch", "--folder", MUSIC_LATER, "--reprint-existing")
    assert sorted(manifest(tmp_path, "batch")["cards"]) == [19, 20, 21]


def test_smart_cropping_looks_at_each_picture_once(run, config, tmp_path, people_cache):
    settings = yaml.safe_load(run.config_path.read_text())
    settings.update(picture_crop="smart", cache_dir=str(people_cache))
    run.config_path.write_text(yaml.safe_dump(settings))
    out = run("batch")
    used = {card["picture"] for card in cards_of(config) if card["picture"]}
    count = sum(1 for card in cards_of(config) if card["picture"])
    assert f"Smart cropping: looking for people in {count} picture(s)" in out
    assert len(list((people_cache / "people").glob("*.json"))) == len(used)
    assert manifest(tmp_path, "batch")["picture_crop"] == "smart"
    run("print")  # the same pictures again: found in the cache, cropped the same
    assert (tmp_path / "output/default/batch/cards.pdf").read_bytes() == \
        (tmp_path / "output/default/draft/cards.pdf").read_bytes()


def test_prints_go_to_output_dir_unless_out_dir_says_otherwise(run, config, tmp_path):
    settings = yaml.safe_load(run.config_path.read_text())
    settings["output_dir"] = "prints"  # counts from the config file's folder
    run.config_path.write_text(yaml.safe_dump(settings))
    out = run("batch")
    assert f"in {tmp_path / 'prints' / 'default' / 'batch'}" in out
    assert (tmp_path / "prints/default/batch/cards.pdf").is_file()
    run("print", "--out-dir", tmp_path / "elsewhere")
    assert (tmp_path / "elsewhere/default/draft/cards.pdf").is_file()
    assert not (tmp_path / "output").exists()


def test_reprints_and_versions_print_to_their_own_folders(run, config, tmp_path):
    run("scan")
    run("version", "commit", "default", "--name", "summer")
    run("print", "--version", "summer")
    run("print", "--cards", "3,5")
    run("reprint", "7", "--version", "v1")
    run("print", "--test-sheet")
    assert len(manifest(tmp_path, "summer")["cards"]) == 18
    assert manifest(tmp_path, "reprint")["cards"] == [7]
    assert manifest(tmp_path, "test-sheet")["cards"] == [1, 2, 3, 4, 5, 6]
    assert not (tmp_path / "output/default/draft").exists()
    run("reprint", "9", "8", "--test-sheet")  # Qwen's CLI took --test-sheet here too
    assert manifest(tmp_path, "test-sheet")["cards"] == [9, 8]


@pytest.mark.parametrize("url, reason", [
    ("http://localhost:8000", "phones can't open that address"),
    ("https://cards.example.com", "that is an example address"),  # config.example.yaml's
])
def test_printing_refuses_qr_codes_that_phones_cannot_open(run, url, reason):
    run("scan")
    settings = yaml.safe_load(run.config_path.read_text())
    settings["base_url"] = url
    run.config_path.write_text(yaml.safe_dump(settings))
    assert reason in run("print", ok=False)


def test_scan_lists_cards_whose_song_file_is_gone(run, tmp_path):
    folder = copy_tree(MUSIC / "Hollow Pines", tmp_path / "music")
    run("scan", "--folder", folder)
    next(folder.rglob("02 Nachtzug.mp3")).unlink()
    out = run("scan", "--folder", folder)
    assert "these cards can't play" in out and "Hollow Pines - Nachtzug (2012)" in out
    assert "1 already had one, 0 file(s) skipped, 1 card(s) can't play." in out


def test_list_checks_the_songs_after_the_music_moved(run, config, tmp_path, monkeypatch):
    """On a server: the same folders inside another music folder, next to other music."""
    home = copy_tree(MUSIC, tmp_path / "home")
    monkeypatch.setenv("HITSTAR_EXTENDED_MUSIC_FOLDERS", str(home))
    run("scan")
    shared = copy_tree(home, tmp_path / "server")
    copy_tree(MUSIC_LATER, shared)
    shutil.rmtree(home)
    monkeypatch.setenv("HITSTAR_EXTENDED_MUSIC_FOLDERS", str(shared))
    assert run("list").endswith("\nEvery card's song file is there: all cards can play.\n")
    next(shared.rglob("02 Nachtzug.mp3")).unlink()
    out = run("list")
    assert "Hollow Pines - Nachtzug (2012): Hollow Pines/" in out
    assert out.endswith("\n1 card(s) can't play: their song file is missing.\n")
    assert len(cards_of(config)) == 18


def test_pick_songs_makes_cards_only_for_picked_songs(run, config, tmp_path):
    """music_folders is a whole library, and only some of its songs belong in the game."""
    set_config(run, pick_songs=True)
    out = run("batch")
    assert "19 song(s) have no card in this deck. pick_songs is on" in out and "Nothing to print." in out
    assert "0 new card(s), 0 already had one, 0 file(s) skipped." in out
    out = run("batch", "--only", "hollow pines/*", "--only", "*KÖLN*")
    assert "song(s) have no card" not in out
    picked = [card["card_number"] for card in cards_of(config)]
    assert manifest(tmp_path, "batch")["cards"] == picked and len(picked) == 3
    assert "3 new card(s)" in run("batch", "--folder", MUSIC_LATER)  # a named folder is a pick
    assert "0 new card(s), 3 already had one" in run("scan")
    assert "0 new card(s)" in run("batch", "--since", "2999-01-01")
    assert "15 new card(s), 3 already had one" in run("batch", "--since", "2000-01-01")


def test_since_wants_a_day(run, capsys):
    with pytest.raises(SystemExit):
        run("scan", "--since", "24.12.2026")
    assert "'24.12.2026' is not a day like 2026-12-24" in capsys.readouterr().err


def test_delete_and_restore(run, config):
    run("scan", "--folder", MUSIC_LATER)
    out = run("delete", "2")
    assert "Deleted card(s) 2" in out
    assert [c["card_number"] for c in cards_of(config)] == [1, 3]
    assert "card 2 is deleted: restore it first" in run("reprint", "2", ok=False)
    assert "card 1 is not deleted" in run("restore", "1", ok=False)
    run("restore", "2")
    assert len(cards_of(config)) == 3
    assert "has no card 9" in run("delete", "9", ok=False)
    assert "Deleted:" not in run("list", "--show-deleted")


def test_a_command_that_fails_changes_nothing(run, config):
    # Qwen's CLI deleted cards 1 and 2 here, reported only the error and logged nothing.
    run("scan", "--folder", MUSIC_LATER)
    assert "has no card 9" in run("delete", "1", "2", "9", ok=False)
    assert [c["card_number"] for c in cards_of(config)] == [1, 2, 3]
    assert "deleted card(s)" not in run("deck", "log", "default")


def test_decks(run, config):
    run("scan", "--folder", MUSIC_LATER)
    out = run("deck", "create", "party", "--from", "default")
    assert "with 3 card(s) from default draft" in out and "same pictures" in out
    original, copy = cards_of(config), cards_of(config, "party")
    assert [c["card_number"] for c in copy] == [c["card_number"] for c in original]
    assert {c["token"] for c in copy}.isdisjoint(c["token"] for c in original)
    assert "party" in run("deck", "list")
    run("deck", "rename", "party", "party-2026")
    assert "renamed from 'party'" in run("deck", "log", "party-2026")
    assert "add --yes" in run("deck", "delete", "party-2026", ok=False)
    run("deck", "delete", "party-2026", "--yes")
    assert "party" not in run("deck", "list")
    assert "already exists" in run("deck", "create", "default", ok=False)


def test_a_deck_can_take_its_pictures_from_another_folder(run, config, tmp_path):
    """After a move to another computer, a deck's own picture folder can follow."""
    run("scan", "--folder", MUSIC_LATER)
    assert "not found" in run("deck", "pictures", "default", tmp_path / "nowhere", ok=False)
    empty = tmp_path / "empty"
    empty.mkdir()
    out = run("deck", "pictures", "default", empty)
    assert "3 card(s) don't find their picture there" in out
    assert f"pictures from {empty}" in run("deck", "list")
    assert [c["picture"] for c in cards_of(config)] != [None] * 3  # the cards keep them
    out = run("deck", "pictures", "default")
    assert f"from {config.pictures_folder} now" in out and "don't find" not in out


@pytest.mark.parametrize("name", ["..", "../escape", "a/b", ".hidden", "a\\b", "end."])
def test_deck_names_can_not_leave_the_output_folder(run, tmp_path, name):
    """Lead 7."""
    assert "error:" in run("deck", "create", name, ok=False)
    assert "error:" in run("scan", "--deck", name, ok=False)
    assert not (tmp_path / "escape").exists()


FAMILY = "Les tubes de la famille Dupont"


def test_renaming_the_deck_keeps_its_cards_and_moves_its_prints(run, config, tmp_path):
    run("scan")
    run("version", "commit")  # the config's deck: default
    run("print", "--version", "v1")
    before = [(c["card_number"], c["token"], c["picture"]) for c in cards_of(config)]
    printed = tmp_path / "output/default/v1"
    pages = {path.name: path.read_bytes() for path in printed.iterdir()}

    out = run("deck", "rename", "default", FAMILY)
    assert f"Its prints are in {tmp_path / 'output' / FAMILY} now." in out
    assert f"Set 'deck: {FAMILY}' in the config" in out
    assert not (tmp_path / "output/default").exists()
    moved = tmp_path / "output" / FAMILY / "v1"
    assert manifest(tmp_path, "v1", deck=FAMILY)["deck"] == FAMILY
    assert {path.name: path.read_bytes() for path in moved.iterdir()
            if path.name != "manifest.json"} == \
        {name: data for name, data in pages.items() if name != "manifest.json"}
    assert [(c["card_number"], c["token"], c["picture"])
            for c in cards_of(config, FAMILY)] == before

    renamed = (moved / "manifest.json").read_bytes()
    run("print", "--version", "v1", "--deck", FAMILY)  # as if printed under the new name
    assert (moved / "manifest.json").read_bytes() == renamed


def test_after_a_rename_scan_does_not_start_a_second_deck(run, config, tmp_path):
    run("scan")
    run("deck", "rename", "default", FAMILY)
    assert "no deck named 'default'" in run("scan", ok=False)
    assert "no deck named 'default'" in run("batch", ok=False)
    assert "doesn't exist: commands need --deck" in run("deck", "list")
    set_config(run, deck=FAMILY)
    out = run("batch", "--folder", MUSIC, "--folder", MUSIC_LATER)
    assert f"Deck {FAMILY!r}: 3 new card(s), 18 already had one" in out
    assert manifest(tmp_path, "batch", deck=FAMILY)["cards"] == [19, 20, 21]
    out = run("deck", "list")
    assert f"* {FAMILY}" in out and "default " not in out
    assert "as v1" in run("version", "commit")
    assert "21 card(s), 0 deleted" in run("version", "show", "v1")
    assert "renamed from 'default'" in run("deck", "log")


def test_renames_refuse_a_folder_in_the_way(run, config, tmp_path):
    run("scan", "--folder", MUSIC_LATER)
    run("print", "--test-sheet")
    (tmp_path / "output" / FAMILY).mkdir(parents=True)
    assert "that folder exists already" in run("deck", "rename", "default", FAMILY, ok=False)
    assert "deck rename" not in run("deck", "log")  # nothing changed
    assert (tmp_path / "output/default/test-sheet").is_dir()
    assert "has that name already" in run("deck", "rename", "default", "default", ok=False)
    run("deck", "create", "other")
    assert "already exists" in run("deck", "rename", "default", "other", ok=False)


def test_version_rename_moves_its_prints(run, config, tmp_path):
    run("scan", "--folder", MUSIC_LATER)
    run("version", "commit", "default")
    run("print", "--version", "v1")
    run("rules", "--version", "v1", "--lang", "en")
    out = run("version", "rename", "v1", "Noël 2026")  # the deck left out: the config's
    assert "Version v1 of 'default' is called 'Noël 2026' now." in out
    assert "Make its rules again for the new name: rules --version v1" in out
    folder = tmp_path / "output/default/Noël 2026"
    assert manifest(tmp_path, "Noël 2026")["source"] == "version Noël 2026"
    assert (folder / "rules-en.pdf").is_file() and not (tmp_path / "output/default/v1").exists()
    for bad in ("v2", "draft", "batch", "a/b"):
        assert "error:" in run("version", "rename", "default", "v1", bad, ok=False)
    assert "is called 'Noël 2026' already" in run("version", "rename", "v1", "Noël 2026",
                                                    ok=False)
    run("version", "rename", "default", "Noël 2026", "v1")  # its label: no name any more
    assert manifest(tmp_path, "v1")["source"] == "version v1"
    assert "v1 " in run("version", "list") and "Noël" not in run("version", "list")


def test_rules_describe_the_draft_or_a_version(run, config, tmp_path):
    run("deck", "create", "default")
    assert "has no cards" in run("rules", ok=False)
    run("scan")
    set_config(run, output_format="jpg")
    out = run("rules")
    assert "Rules for 18 card(s) of the draft in" in out
    french = pdf_text(tmp_path / "output/default/draft/rules-fr.pdf")
    assert "default" in french and "18 cartes" in french and "Brouillon" in french
    assert "Les chansons de ce jeu, par décennie" in french

    run("deck", "rename", "default", FAMILY)
    set_config(run, deck=FAMILY)
    run("version", "commit", "--name", "Noël 2026")
    run("print", "--version", "Noël 2026")
    run("rules", "--version", "v1", "--lang", "en")
    folder = tmp_path / "output" / FAMILY / "Noël 2026"
    assert sorted(path.name for path in folder.glob("rules-*")) == ["rules-en.pdf"]
    english = pdf_text(folder / "rules-en.pdf")
    assert FAMILY in english and "18 cards" in english and "Noël 2026 (v1)" in english
    assert "1980s" in english and "2010s" in english
    run("print", "--version", "v1")  # printing again keeps the rules
    assert (folder / "rules-en.pdf").is_file()
    assert "rules (en)" in run("deck", "log")


def test_versions(run, config):
    run("scan", "--folder", MUSIC_LATER)
    assert "as v1" in run("version", "commit", "default")
    for bad in ("v2", "draft", "v1", "../x"):
        assert "error:" in run("version", "commit", "default", "--name", bad, ok=False)
    run("version", "commit", "default", "--name", "party")
    run("delete", "1")
    out = run("version", "list", "default")
    assert "v1" in out and "v2 (party)" in out and "draft" in out
    assert "3 card(s), 0 deleted" in run("version", "show", "default", "party")
    assert "add --yes" in run("version", "rewind", "default", "v1", ok=False)
    run("version", "rewind", "default", "v1", "--yes")
    assert len(cards_of(config)) == 3


def test_errors_are_short_messages(run, tmp_path):
    assert "no deck named 'nope'" in run("list", "--deck", "nope", ok=False)
    run("deck", "create", "default")
    assert "no version 'v9'" in run("print", "--version", "v9", ok=False)
    bad = tmp_path / "bad.yaml"
    bad.write_text("card_width_cm: 9\n")
    assert builder.main(["--config", str(bad), "list"]) == 1


def test_command_line_entry_points():
    for command in ([sys.executable, "-m", "hitstar_extended.builder", "scan", "--help"],
                    [str(PROJECT / ".venv/bin/hitstar-extended"), "batch", "--help"]):
        out = subprocess.run(command, capture_output=True, text=True, check=True).stdout
        assert "instead of music_folders" in out
