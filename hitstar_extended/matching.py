"""Which photo goes on which card of a version.

Each card gets one of the version's photos (its pool):

- match "year": a photo of the song's year when the pool has one; otherwise, by
  year_fallback, a photo of the nearest year that has photos ("nearest", or any photo
  when no photo has a year), any photo ("any") or none ("none");
- match "random": any photo.

Among the photos a card can have, the least used one wins, and among those chance
decides, so the photos are spread evenly and in no particular order. A card that was
printed (committed) keeps its photo as long as the photo is still allowed, so adding
songs or photos doesn't make you print it again. Cards that were never committed are
evened out when photos join: some move from photos used more often to the new ones.
A photo chosen by hand (pinned) stays whatever the settings, until it leaves the pool.
A reshuffle draws all cards that aren't pinned again.
"""

import random
from collections import Counter

from .settings import Settings


def pool(store, version_id: int) -> dict[int, int | None]:
    """The version's photos: photo id -> year (or None)."""
    rows = store.query("SELECT p.photo_id, p.year FROM version_photos vp "
                       "JOIN photos p ON p.photo_id = vp.photo_id WHERE vp.version_id = ?",
                       (version_id,))
    return {row["photo_id"]: row["year"] for row in rows}


class Chooser:
    """The photos a card of some year can have, for one pool and settings."""

    def __init__(self, photos: dict[int, int | None], settings: Settings):
        self.settings = settings
        self.all = sorted(photos)
        self.by_year: dict[int, list[int]] = {}
        for photo_id, year in sorted(photos.items()):
            if year is not None:
                self.by_year.setdefault(year, []).append(photo_id)

    def candidates(self, year: int | None) -> list[int]:
        if self.settings.match == "random":
            return self.all
        if year in self.by_year:
            return self.by_year[year]
        fallback = self.settings.year_fallback
        if fallback == "any" or (fallback == "nearest" and (year is None or not self.by_year)):
            return self.all
        if fallback == "nearest":
            gap = min(abs(other - year) for other in self.by_year)
            return [photo for other, photos in sorted(self.by_year.items())
                    if abs(other - year) == gap for photo in photos]
        return []

    def exact(self, year: int | None, photo_year: int | None) -> bool:
        """Is this a photo of the song's own year (or doesn't the year matter)?"""
        return self.settings.match == "random" or (year is not None and photo_year == year)


def update(store, version_id: int, settings: Settings, rng: random.Random | None = None,
           reshuffle: bool = False, cards=None) -> list[dict]:
    """Give the version's cards photos: a card whose photo isn't allowed any more loses
    it, and each card without a photo gets the least used one it can have. With
    reshuffle, every card that isn't pinned draws again (only those in cards, when
    given). Returns the changes: card id, old photo, new photo."""
    rng = rng or random.Random()
    photos = pool(store, version_id)
    chooser = Chooser(photos, settings)
    rows = store.query("SELECT vc.card_id, vc.photo_id, vc.pinned, vc.year, c.token "
                       "FROM version_cards vc JOIN cards c ON c.card_id = vc.card_id "
                       "WHERE vc.version_id = ? ORDER BY vc.card_id", (version_id,))
    use: Counter = Counter()
    todo = []
    for row in rows:
        photo = row["photo_id"]
        again = reshuffle and not row["pinned"] and (cards is None or row["card_id"] in cards)
        if photo is not None and photo in photos and not again and \
                (row["pinned"] or photo in chooser.candidates(row["year"])):
            use[photo] += 1
        else:
            todo.append(row)
    rng.shuffle(todo)
    chosen = {row["card_id"]: row["photo_id"] for row in rows}
    for row in todo:
        candidates = chooser.candidates(row["year"])
        choice = None
        if candidates:
            least = min(use[photo] for photo in candidates)
            choice = rng.choice([photo for photo in candidates if use[photo] == least])
            use[choice] += 1
        chosen[row["card_id"]] = choice
    _even_out([row for row in rows if row["token"] is None and not row["pinned"]],
              chosen, use, chooser, rng)
    changes = []
    for row in rows:
        choice = chosen[row["card_id"]]
        pinned = bool(row["pinned"]) and choice == row["photo_id"]
        if choice != row["photo_id"] or pinned != bool(row["pinned"]):
            store.run("UPDATE version_cards SET photo_id = ?, pinned = ? "
                      "WHERE version_id = ? AND card_id = ?",
                      (choice, int(pinned), version_id, row["card_id"]))
            changes.append({"card_id": row["card_id"], "old": row["photo_id"], "new": choice})
    return changes


def _even_out(rows, chosen: dict, use: Counter, chooser: Chooser, rng) -> None:
    """Move new cards from photos used at least twice more often than the least used
    photo they can have, a few rounds, until the photos are spread evenly."""
    for _round in range(4):
        moved = False
        rows = list(rows)
        rng.shuffle(rows)
        for row in rows:
            photo = chosen[row["card_id"]]
            candidates = chooser.candidates(row["year"])
            if photo is None or photo not in candidates:
                continue
            least = min(use[other] for other in candidates)
            if use[photo] > least + 1:
                choice = rng.choice([other for other in candidates if use[other] == least])
                use[photo] -= 1
                use[choice] += 1
                chosen[row["card_id"]] = choice
                moved = True
        if not moved:
            return


def pin(store, version_id: int, card_id: int, photo_id: int) -> None:
    """A photo chosen by hand for a card; it joins the version's photos if it isn't one."""
    if store.one("SELECT 1 AS x FROM version_photos WHERE version_id = ? AND photo_id = ?",
                 (version_id, photo_id)) is None:
        store.insert("version_photos", version_id=version_id, photo_id=photo_id)
    store.run("UPDATE version_cards SET photo_id = ?, pinned = 1 "
              "WHERE version_id = ? AND card_id = ?", (photo_id, version_id, card_id))


def unpin(store, version_id: int, card_id: int, settings: Settings,
          rng: random.Random | None = None) -> None:
    """Let chance choose the card's photo again."""
    store.run("UPDATE version_cards SET pinned = 0, photo_id = NULL "
              "WHERE version_id = ? AND card_id = ?", (version_id, card_id))
    update(store, version_id, settings, rng)
