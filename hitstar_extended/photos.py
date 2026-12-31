"""Photos for the cards' answer sides: their years, thumbnails, and opening them upright.

A photo is a file in a library folder, remembered by its path and by what the file holds
(its SHA-256). So a photo whose file is moved or renamed (in Nextcloud, for example) is
found again: adding the moved file, or 'relink', points the photo at its new file, and the
cards that show it, in every version, follow.

Its year, for matching photos with songs of the same year, comes from (first that has one):

1. the year set by hand on the admin page or with 'photos year';
2. the nearest folder whose name starts with a year: 1985/..., 1985 Holidays/...,
   1985-07/... (so photos sorted into year folders keep working);
3. a date in the file name: IMG_20120714_..., 2012-07-14 ...;
4. the day the photo was taken, as the camera saved it in the photo (EXIF). Scans
   rarely have it; for them, a year folder or the year set by hand is the way.
"""

import contextlib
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
    """The photo of a file, saved with its year the first time. A file that holds what the
    file of a photo held, when that file is gone, is that photo moved: the photo follows
    it, with its year and its cards."""
    photo = at_path(store, path)
    if photo is not None:
        remember(store, photo["photo_id"], path)
        return photo
    if not files.is_photo_file(path):
        raise UserError("photo.not_photo", f"{path} is not a photo (JPG, PNG, WebP, GIF, BMP "
                        f"or TIFF)", path=str(path))
    try:
        with Image.open(path) as img:  # reads only the start of the file
            img.size  # noqa: B018 - a file that only has a photo's name fails here
        content_hash, size = identify(store, path)
    except Exception as exc:  # noqa: BLE001 - Pillow raises many kinds for damaged files
        raise UserError("photo.unreadable", f"can't open {path}: {exc}",
                        path=str(path)) from None
    moved = _gone_with(store, content_hash)
    if moved:  # of copies, the one from the most alike place, else the oldest
        photo = max(moved, key=lambda row: _alike(row["path"], path))
        _move(store, photo, path)
        return get(store, photo["photo_id"])
    year, source = detect_year(path, library)
    photo_id = store.insert("photos", path=str(path), path_key=db.path_key(path), year=year,
                            year_source=source)
    store.insert("photo_hashes", photo_id=photo_id, content_hash=content_hash, file_size=size)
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


# --- moved photos ----------------------------------------------------------------------

def file_hash(path: Path) -> str:
    """The SHA-256 of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def identify(store, path: Path) -> tuple[str, int]:
    """What a photo file holds (SHA-256) and its size, remembered by path, size and
    modification time, so that a file is read only once."""
    stat = Path(path).stat()
    cached = store.one("SELECT kind, content_hash FROM hash_cache "
                       "WHERE path_key = ? AND size = ? AND mtime_ns = ?",
                       (db.path_key(path), stat.st_size, stat.st_mtime_ns))
    if cached and cached["kind"] == "photo":
        return cached["content_hash"], stat.st_size
    content_hash = file_hash(path)
    store.run("REPLACE INTO hash_cache (path_key, size, mtime_ns, kind, content_hash) "
              "VALUES (?, ?, ?, 'photo', ?)",
              (db.path_key(path), stat.st_size, stat.st_mtime_ns, content_hash))
    return content_hash, stat.st_size


def remember(store, photo_id: int, path: Path) -> None:
    """Note what a photo's file holds now; a file that can't be read is left as noted."""
    try:
        content_hash, size = identify(store, path)
    except OSError:
        return
    store.run("REPLACE INTO photo_hashes (photo_id, content_hash, file_size) VALUES (?, ?, ?)",
              (photo_id, content_hash, size))


def gone(store, photo_ids=None) -> list[dict]:
    """The photos whose file is gone, of photo_ids or of every version, with what their
    file held (content_hash and file_size; None when it was never read)."""
    rows = store.query("SELECT p.photo_id, p.path, h.content_hash, h.file_size FROM photos p "
                       "LEFT JOIN photo_hashes h ON h.photo_id = p.photo_id")
    if photo_ids is None:
        photo_ids = {row["photo_id"] for row in store.query(
            "SELECT photo_id FROM version_photos UNION "
            "SELECT photo_id FROM version_cards WHERE photo_id IS NOT NULL")}
    photo_ids = set(photo_ids)
    return [row for row in rows
            if row["photo_id"] in photo_ids and not Path(row["path"]).is_file()]


def _gone_with(store, content_hash: str) -> list[dict]:
    """The photos whose file held this and is gone, oldest first."""
    rows = store.query("SELECT p.* FROM photo_hashes h JOIN photos p ON p.photo_id = h.photo_id "
                       "WHERE h.content_hash = ? ORDER BY p.photo_id", (content_hash,))
    return [row for row in rows if not Path(row["path"]).is_file()]


def _move(store, photo: dict, path: Path) -> None:
    """Point a photo whose file is gone at the file it moved to. If that file is known as
    another photo already (added after the move), the two become one: this one."""
    other = at_path(store, path)
    if other is not None and other["photo_id"] != photo["photo_id"]:
        _merge(store, photo, other)
    store.update("photos", {"photo_id": photo["photo_id"]}, path=str(path),
                 path_key=db.path_key(path))
    remember(store, photo["photo_id"], path)


def _merge(store, keep: dict, drop: dict) -> None:
    """The versions and cards of drop show keep instead, and drop is forgotten. A year set
    by hand on drop stays."""
    keep_id, drop_id = keep["photo_id"], drop["photo_id"]
    has_keep = {row["version_id"] for row in store.query(
        "SELECT version_id FROM version_photos WHERE photo_id = ?", (keep_id,))}
    for row in store.query("SELECT version_id FROM version_photos WHERE photo_id = ?",
                           (drop_id,)):
        if row["version_id"] in has_keep:
            store.run("DELETE FROM version_photos WHERE version_id = ? AND photo_id = ?",
                      (row["version_id"], drop_id))
        else:
            store.run("UPDATE version_photos SET photo_id = ? WHERE version_id = ? AND "
                      "photo_id = ?", (keep_id, row["version_id"], drop_id))
    store.run("UPDATE version_cards SET photo_id = ? WHERE photo_id = ?", (keep_id, drop_id))
    if drop["year_source"] == "manual" and keep["year_source"] != "manual":
        store.update("photos", {"photo_id": keep_id}, year=drop["year"], year_source="manual")
    store.run("DELETE FROM photo_hashes WHERE photo_id = ?", (drop_id,))
    store.run("DELETE FROM photos WHERE photo_id = ?", (drop_id,))


def _alike(old, new) -> int:
    """How many names at the end of two paths are the same: the file's, then its
    folders'."""
    same = 0
    for old_name, new_name in zip(reversed(Path(old).parts), reversed(Path(new).parts)):
        if old_name != new_name:
            break
        same += 1
    return same


def _pairs(rows: list[dict], files: list[tuple[Path, bool]], with_known: bool) -> list:
    """Which photo (rows) goes to which file (path, another photo's?) of the same content:
    files that are no other photo's first, then, with_known, the others. Each time the
    most alike paths first, then the oldest photos and the files found first."""
    pairs = []
    for known in (False, True) if with_known else (False,):
        free = [path for path, is_known in files if is_known == known]
        taken_rows, taken_files = set(), set()
        for _alikeness, r, f in sorted((-_alike(row["path"], path), r, f)
                                       for r, row in enumerate(rows)
                                       for f, path in enumerate(free)):
            if r not in taken_rows and f not in taken_files:
                taken_rows.add(r)
                taken_files.add(f)
                pairs.append((rows[r], free[f]))
        rows = [row for r, row in enumerate(rows) if r not in taken_rows]
    return pairs


def relink(config, library, folders, wanted, progress=None, cancelled=None,
           lock=None) -> list:
    """Look in folders for photos whose file is gone (wanted: rows of gone()), and point
    each one found at its new file: a file that holds what its file held. Only files of a
    wanted size are read. When there are copies, a file that is no other photo's comes
    first, and of those the one whose path ends most like the old one (file name, then
    folders). A file that is another photo's counts only once every folder was looked
    through: the two photos then become one. Returns (old path, new path) per photo
    found. Each file read and each photo moved is its own transaction, under lock when
    given."""
    waiting = {}
    for row in sorted(wanted, key=lambda r: r["photo_id"]):
        if row["content_hash"]:
            waiting.setdefault((row["file_size"], row["content_hash"]), []).append(row)
    sizes = {size for size, _hash in waiting}
    files = {key: [] for key in waiting}  # per content: (path, another photo's?), as found
    short = {key: len(rows) for key, rows in waiting.items()}  # free files still wanted
    stopped = False
    paths = [path for folder in folders for path in library.walk(folder, "photos")]
    for index, path in enumerate(paths):
        if not short:
            break
        if cancelled and cancelled():
            stopped = True
            break
        if progress:
            progress(index, len(paths))
        try:
            if path.stat().st_size not in sizes:
                continue
        except OSError:
            continue
        with lock or contextlib.nullcontext(), db.opened(config) as store:
            try:
                content_hash, size = identify(store, path)
            except OSError:
                continue
            known = at_path(store, path) is not None
        key = (size, content_hash)
        if key not in files:
            continue
        files[key].append((path, known))
        if not known and key in short:
            short[key] -= 1
            if not short[key]:
                del short[key]
    if progress:
        progress(len(paths), len(paths))
    found = []
    for key, rows in waiting.items():
        for row, path in _pairs(rows, files[key], with_known=not stopped):
            with lock or contextlib.nullcontext(), db.opened(config) as store:
                photo = store.one("SELECT * FROM photos WHERE photo_id = ?",
                                  (row["photo_id"],))
                if photo is None or Path(photo["path"]).is_file() or not path.is_file():
                    continue  # found by another task meanwhile, or gone again
                _move(store, photo, path)
                found.append((photo["path"], str(path)))
    return found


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
