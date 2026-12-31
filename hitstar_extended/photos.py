"""Photos for the cards' answer sides: their years, thumbnails, and opening them upright.

A photo is a file in a library folder, remembered by its path. Its year, for matching
photos with songs of the same year, comes from (first that has one):

1. the year set by hand on the admin page or with 'photos year';
2. the nearest folder whose name starts with a year: 1985/..., 1985 Holidays/...,
   1985-07/... (so photos sorted into year folders keep working);
3. a date in the file name: IMG_20120714_..., 2012-07-14 ...;
4. the day the photo was taken, as the camera saved it in the photo (EXIF). Scans
   rarely have it; for them, a year folder or the year set by hand is the way.
"""

import functools
import hashlib
import io
import math
import re
from pathlib import Path

from PIL import Image, ImageOps

from . import db, files, tags
from .errors import NotFound, UserError

THUMB_SIZES = (160, 320, 640)
_FOLDER_YEAR = re.compile(r"(\d{4})(?!\d)")
_NAME_DATE = re.compile(r"(?<!\d)(\d{4})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)")
_EXIF_IFD, _DATE_TAKEN = 0x8769, 0x9003


def _year(text) -> int | None:
    year = int(text)
    return year if tags.FIRST_YEAR <= year <= tags.last_year() else None


def year_from_path(path: Path, library) -> tuple[int | None, str | None]:
    """(year, 'folder' or 'name') from where the photo is and what it is called."""
    root = next((folder for folder in library.folders if path.is_relative_to(folder)), None)
    parts = path.relative_to(root).parts if root else path.parts[1:]
    for folder in reversed(parts[:-1]):
        match = _FOLDER_YEAR.match(folder)
        if match and _year(match.group(1)):
            return _year(match.group(1)), "folder"
    match = _NAME_DATE.search(path.stem)
    if match and _year(match.group(1)):
        return _year(match.group(1)), "name"
    return None, None


def year_from_exif(path: Path) -> int | None:
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            text = exif.get_ifd(_EXIF_IFD).get(_DATE_TAKEN)
    except Exception:  # noqa: BLE001 - Pillow raises many kinds for damaged files
        return None
    match = re.match(r"\s*(\d{4})", str(text or ""))
    return _year(match.group(1)) if match else None


def detect_year(path: Path, library) -> tuple[int | None, str | None]:
    year, source = year_from_path(path, library)
    if year is None and (year := year_from_exif(path)):
        source = "exif"
    return year, source


def get(store, photo_id: int) -> dict:
    photo = store.one("SELECT * FROM photos WHERE photo_id = ?", (photo_id,))
    if photo is None:
        raise NotFound("photo.not_found", f"there is no photo {photo_id}", id=photo_id)
    return photo


def at_path(store, path) -> dict | None:
    return store.one("SELECT * FROM photos WHERE path_key = ?", (db.path_key(path),))


def of_file(store, library, path: Path) -> dict:
    """The photo of a file, saved with its year the first time."""
    photo = at_path(store, path)
    if photo is not None:
        return photo
    if not files.is_photo_file(path):
        raise UserError("photo.not_photo", f"{path} is not a photo (JPG, PNG, WebP, GIF, BMP "
                        f"or TIFF)", path=str(path))
    try:
        with Image.open(path) as img:  # reads only the start of the file
            img.size  # noqa: B018 - a file that only has a photo's name fails here
    except Exception as exc:  # noqa: BLE001 - Pillow raises many kinds for damaged files
        raise UserError("photo.unreadable", f"can't open {path}: {exc}",
                        path=str(path)) from None
    year, source = detect_year(path, library)
    photo_id = store.insert("photos", path=str(path), path_key=db.path_key(path), year=year,
                            year_source=source)
    return get(store, photo_id)


def set_year(store, library, photo_id: int, year) -> dict:
    """Set a photo's year by hand; None or '' finds it again from the photo."""
    photo = get(store, photo_id)
    if year in (None, ""):
        found, source = detect_year(Path(photo["path"]), library)
    else:
        try:
            found = _year(str(year).strip())
        except ValueError:
            found = None
        if found is None:
            raise UserError("photo.year", f"the year must be a year from {tags.FIRST_YEAR} "
                            f"to {tags.last_year()}, got {year!r}", first=tags.FIRST_YEAR,
                            last=tags.last_year(), value=str(year))
        source = "manual"
    store.update("photos", {"photo_id": photo_id}, year=found, year_source=source)
    return get(store, photo_id)


# --- opening photos --------------------------------------------------------------------

def open_upright(path: Path, max_size: int | None = None) -> Image.Image:
    """The photo turned as its EXIF orientation says, on white where it is transparent."""
    with Image.open(path) as img:
        if max_size:
            img.draft("RGB", (max_size, max_size))  # JPEG: decode at a smaller scale
        img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        img = img.convert("RGBA")
        img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img)
    return img.convert("RGB")


def upright_size(path: Path) -> tuple[int, int]:
    """Width and height as the photo shows after its EXIF rotation; reads only the header."""
    with Image.open(path) as img:
        width, height = img.size
        if img.getexif().get(0x0112) in (5, 6, 7, 8):  # turned by a quarter
            return height, width
    return width, height


def cropped(path: Path, box: tuple, size: tuple[int, int]) -> Image.Image:
    """The part box of the photo (left, top, right, bottom as fractions), scaled down
    to size; a photo with fewer pixels is left as it is (the PDF stretches it)."""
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


@functools.lru_cache(maxsize=32)
def _display_jpeg(path: str, mtime_ns: int, size: int, max_size: int) -> bytes:
    img = open_upright(Path(path), max_size)
    img.thumbnail((max_size, max_size), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return out.getvalue()


def thumbnail(path: Path, size: int, cache_dir: Path) -> Path:
    """A small JPEG of the photo for the admin page, made once per change of the photo."""
    size = min(THUMB_SIZES, key=lambda known: abs(known - size))
    stat = Path(path).stat()
    key = hashlib.sha256(f"{path}\0{stat.st_size}\0{stat.st_mtime_ns}\0{size}"
                         .encode("utf-8", "surrogateescape")).hexdigest()
    out = Path(cache_dir) / "thumbs" / key[:2] / f"{key}.jpg"
    if out.is_file():
        return out
    try:
        img = open_upright(Path(path), size * 2)
    except Exception as exc:  # noqa: BLE001 - Pillow raises many kinds for damaged files
        raise UserError("photo.unreadable", f"can't open {path}: {exc}",
                        path=str(path)) from None
    img.thumbnail((size, size), Image.BICUBIC)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(f".{id(img)}.tmp")
    img.save(tmp, "JPEG", quality=80)
    tmp.replace(out)
    return out
