"""Which photo goes on which card."""

import random
from collections import Counter

import pytest

from hitstar_extended import db, decks, matching, photos
from hitstar_extended.files import Library
from hitstar_extended.settings import Settings
from tests.conftest import make_config
from tests.helpers import cards_of, new_deck

PHOTOS = {1: 1985, 2: 1985, 3: 2000, 4: 2012, 5: None}


@pytest.mark.parametrize("settings, year, expected", [
    (Settings(match="random"), 1985, [1, 2, 3, 4, 5]),
    (Settings(match="year"), 1985, [1, 2]),
    (Settings(match="year", year_fallback="nearest"), 1994, [3]),     # 2000 is nearest
    (Settings(match="year", year_fallback="nearest"), 1992, [1, 2]),  # 7 years to 1985
    (Settings(match="year", year_fallback="nearest"), 2010, [4]),
    (Settings(match="year", year_fallback="nearest"), None, [1, 2, 3, 4, 5]),
    (Settings(match="year", year_fallback="any"), 1994, [1, 2, 3, 4, 5]),
    (Settings(match="year", year_fallback="none"), 1994, []),
])
def test_the_photos_a_card_can_have(settings, year, expected):
    assert matching.Chooser(PHOTOS, settings).candidates(year) == expected


def test_without_dated_photos_nearest_means_any():
    chooser = matching.Chooser({1: None, 2: None}, Settings(year_fallback="nearest"))
    assert chooser.candidates(1994) == [1, 2]
    assert chooser.exact(1994, None) is False
    assert matching.Chooser({1: None}, Settings(match="random")).exact(1994, None) is True


def test_photos_are_spread_evenly_and_by_chance(tmp_path):
    config = make_config(tmp_path)
    made = new_deck(config, photos=("pictures/2000",), seed=3)
    with db.opened(config) as store:
        decks.set_settings(store, made["version"], {"match": "random"})
    use = Counter(c["photo_id"] for c in cards_of(config, made["version"]["version_id"]))
    assert len(use) == 5 and max(use.values()) - min(use.values()) <= 1
    draws = set()
    for seed in range(4):
        with db.opened(config) as store:
            decks.shuffle(store, decks.version(store, made["version"]["version_id"]),
                          random.Random(seed))
        draws.add(tuple(c["photo_id"] for c in cards_of(config, made["version"]["version_id"])))
    assert len(draws) > 1


def test_photos_chosen_by_hand_stay(tmp_path):
    config = make_config(tmp_path)
    made = new_deck(config)
    version = made["version"]
    cards = cards_of(config, version["version_id"])
    card = next(c for c in cards if c["year"] == 1985)
    with db.opened(config) as store:
        beach = store.one("SELECT photo_id FROM photos WHERE path LIKE ?", ("%beach.png",))
        decks.set_photo(store, version, card["card_id"], beach["photo_id"])
        decks.shuffle(store, version, random.Random(1))
        decks.set_settings(store, version, {"match": "year", "year_fallback": "none"})
    pinned = next(c for c in cards_of(config, version["version_id"]) if c["card_id"] == card["card_id"])
    assert (pinned["photo_id"], pinned["pinned"]) == (beach["photo_id"], 1)
    with db.opened(config) as store:
        decks.set_photo(store, decks.version(store, version["version_id"]), card["card_id"], None)
    again = next(c for c in cards_of(config, version["version_id"]) if c["card_id"] == card["card_id"])
    assert (again["photo_year"], again["pinned"]) == (1985, 0)


def test_a_photo_from_outside_the_pool_joins_it_when_chosen(tmp_path):
    config = make_config(tmp_path)
    made = new_deck(config, photos=("pictures/2000",))
    card = cards_of(config, made["version"]["version_id"])[0]
    with db.opened(config) as store:
        root = config.library_folders[0]
        photo = photos.of_file(store, Library(config.library_folders),
                               root / "pictures/1985/scan_1985_001.jpg")
        decks.set_photo(store, made["version"], card["card_id"], photo["photo_id"])
        assert photo["photo_id"] in matching.pool(store, made["version"]["version_id"])


def test_no_photo_when_the_settings_say_so(tmp_path):
    config = make_config(tmp_path)
    made = new_deck(config, photos=("pictures/2012",))
    with db.opened(config) as store:
        decks.set_settings(store, made["version"], {"year_fallback": "none"})
        report = decks.check(store, decks.version(store, made["version"]["version_id"]))
    with_photo = [c for c in report["cards"] if c["photo_id"]]
    assert {c["year"] for c in with_photo} == {2012}
    assert any(w["code"] == "card.no_photo" for w in report["warnings"])
