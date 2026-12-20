"""Pictures for card backs: which picture each card gets, and opening pictures upright.

With pictures_by_year (the default) the pictures folder has one subfolder per year
(1985, 2000 ...), which may hold more folders (2016/London/...), and a card shows a
picture of its song's year. Without it, any picture in the folder, also in folders
inside it, can go on any card. Either way the pictures are spread evenly.
"""

import io
import math
from collections import Counter
from collections.abc import Iterator
from fnmatch import fnmatch
from functools import cache, lru_cache
from pathlib import Path

from PIL import Image, ImageOps


def deck_folder(deck: dict, config) -> Path:
    """A deck's pictures folder: its own, or the configured one."""
    return Path(deck["picture_folder"] or config.pictures_folder)


def _is_picture(path: Path) -> bool:
    try:
        with Image.open(path):
            return True
    except Exception:  # noqa: BLE001 - Pillow raises many kinds for non-pictures
        return False


def _pictures_in(folder: Path, top: Path, excludes) -> Iterator[str]:
    """The pictures in top and the folders inside it, as paths relative to the pictures
    folder, sorted. Hidden files and folders don't count."""
    for path in sorted(top.rglob("*")):
        relative = path.relative_to(folder).as_posix()
        hidden = any(part.startswith(".") for part in path.relative_to(top).parts)
        if hidden or not path.is_file():
            continue
        if any(fnmatch(name, pattern)
               for name in (path.name, relative, str(path)) for pattern in excludes):
            continue
        if _is_picture(path):
            yield relative


def year_pictures(folder: Path, year, excludes=()) -> list[str]:
    """Pictures of a year, also in folders inside the year's folder, as paths relative
    to the pictures folder ("2000/a.jpg", "2000/London/b.jpg"), sorted."""
    year_folder = Path(folder) / str(year)
    return list(_pictures_in(Path(folder), year_folder, excludes)) if year_folder.is_dir() else []


def all_pictures(folder: Path, excludes=()) -> list[str]:
    """Every picture in the folder and the folders inside it ("a.jpg", "2016/London/b.jpg")."""
    return list(_pictures_in(Path(folder), Path(folder), excludes))


def _year_folders(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.is_dir() and p.name.isdigit())


def assign(store, deck: dict, folder: Path, *, by_year=True, rebalance=False,
           replace_missing=False, fallback=False, excludes=(), new_ids=frozenset(),
           notes: list[str]) -> None:
    """Give each active card without a picture the least-used picture it can have: one of
    its year, or with by_year off any picture in the folder.

    A card keeps its picture even when the file is missing (a drive that isn't
    mounted, a half-copied folder): that is reported, and only replace_missing
    gives such cards another picture. With rebalance every card is assigned
    again from scratch. With fallback, a year without pictures borrows from all years.
    """
    deck_id = deck["deck_id"]
    cards = store.cards(deck_id)
    if rebalance:
        for card in cards:
            store.set_picture(card["card_id"], None)
            card["picture"] = None
        notes.append("rebalance: every card got its picture again")
    use = Counter(store.picture_use(deck_id))

    @cache
    def borrowable() -> list[str]:
        return [picture for name in _year_folders(folder)
                for picture in year_pictures(folder, name, excludes)]

    @cache
    def pool(year) -> list[str]:
        """The pictures a card of this year can have; year None: any year."""
        if year is None:
            return all_pictures(folder, excludes)
        return year_pictures(folder, year, excludes) or (borrowable() if fallback else [])

    text_only: dict[int, list[int]] = {}
    for card in cards:
        old = card["picture"]
        if old and (folder / old).is_file():
            continue
        if old and not replace_missing:
            notes.append(f"card {card['card_number']}: picture {folder / old} is missing; put it "
                         f"back, or scan with --replace-missing-pictures to give the card another")
            continue
        year = card["year"]
        candidates = pool(year if by_year else None)
        choice = min(candidates, key=lambda picture: (use[picture], picture)) \
            if candidates else None
        store.set_picture(card["card_id"], choice)
        if choice:
            use[choice] += 1
        if old:
            notes.append(f"card {card['card_number']}: picture {old} is gone, "
                         f"now {choice or 'no picture'} - reprint the card")
        elif choice and card["card_id"] not in new_ids and not rebalance:
            notes.append(f"card {card['card_number']}: had no picture, now {choice} "
                         f"- reprint the card")
        if choice is None:
            text_only.setdefault(year, []).append(card["card_number"])
        elif by_year and not choice.startswith(f"{year}/"):
            notes.append(f"card {card['card_number']}: no pictures for {year}, "
                         f"borrowed {choice}")
    count = sum(len(numbers) for numbers in text_only.values())
    if count and not by_year:
        notes.append(f"no pictures in {folder}: {count} card(s) get a back without picture")
    elif count and not _year_folders(folder) and \
            next(_pictures_in(folder, folder, excludes), None) is not None:
        notes.append(f"{folder} has no year folders (1985, 2000 ...), so {count} card(s) get "
                     f"a back without picture. Put the pictures in year folders, or set "
                     f"pictures_by_year: false in the config to use them for songs of any year.")
    else:
        for year, numbers in sorted(text_only.items()):
            notes.append(f"no pictures in {folder / str(year)}: card(s) "
                         f"{', '.join(map(str, numbers))} get a back without picture")


def distribution(cards, by_year: bool = True) -> dict:
    """How often each picture is used, per year (or by_year off: over all cards)."""
    result: dict = {}
    for card in cards:
        key = card["year"] if by_year else "any year"
        result.setdefault(key, Counter())[card["picture"] or "(no picture)"] += 1
    return dict(sorted(result.items()))


# --- opening pictures ------------------------------------------------------------------

def open_upright(path: Path, max_size: int | None = None) -> Image.Image:
    """The picture turned as its EXIF orientation says, on white where it is transparent."""
    with Image.open(path) as img:
        if max_size:
            img.draft("RGB", (max_size, max_size))  # JPEG: decode at a smaller scale
        img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        img = img.convert("RGBA")
        img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img)
    return img.convert("RGB")


def upright_size(path: Path) -> tuple[int, int]:
    """Width and height as the picture shows after its EXIF rotation; reads only the header."""
    with Image.open(path) as img:
        width, height = img.size
        if img.getexif().get(0x0112) in (5, 6, 7, 8):  # turned by a quarter
            return height, width
    return width, height


def cropped(path: Path, box: tuple, size: tuple[int, int]) -> Image.Image:
    """The part box of the picture (left, top, right, bottom as fractions), scaled down
    to size; a picture with fewer pixels is left as it is (the PDF stretches it)."""
    left, top, right, bottom = box
    img = open_upright(path, math.ceil(max(size[0] / (right - left), size[1] / (bottom - top))))
    width, height = img.size
    img = img.crop((round(left * width), round(top * height),
                    round(right * width), round(bottom * height)))
    if img.width > size[0]:
        img = img.resize(size, Image.LANCZOS)
    return img


def display_jpeg(path: Path, max_size: int = 1200) -> bytes:
    """A JPEG for the player: upright, at most max_size pixels, without EXIF data."""
    stat = Path(path).stat()
    return _display_jpeg(str(path), stat.st_mtime_ns, stat.st_size, max_size)


@lru_cache(maxsize=32)
def _display_jpeg(path: str, mtime_ns: int, size: int, max_size: int) -> bytes:
    img = open_upright(Path(path), max_size)
    img.thumbnail((max_size, max_size), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return out.getvalue()
