"""The library folders: the only folders the admin page shows, and what is in them.

Songs and photos are picked from these folders (config library_folders). Every path
from the admin page or the command line is checked to be inside one of them, also after
following links. Hidden files and folders (names starting with .) are left out, and so
are hitstar-extended's own folders, its cache and its prints, when a library folder holds
them: thumbnails and printed pages are no photos for cards.
"""

import os
import re
from pathlib import Path

from .errors import NotFound, UserError

AUDIO_EXTENSIONS = {".mp3", ".m4a", ".mp4", ".flac", ".ogg", ".oga", ".opus"}
# Audio that browsers can't play: listed so that nothing vanishes without a word.
AUDIO_LIKE = {".mp2", ".m4b", ".aac", ".alac", ".spx", ".wav", ".aif", ".aiff", ".aifc",
              ".caf", ".wma", ".asf", ".ape", ".mpc", ".wv", ".tta", ".ofr", ".mka", ".webm",
              ".dsf", ".dff", ".ac3", ".amr"} | AUDIO_EXTENSIONS
PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
KINDS = ("music", "photos")


def natural(name: str) -> list:
    """Sort key: 'Track 2' before 'Track 10', upper and lower case alike."""
    return [(1, int(part), "") if part.isdigit() else (0, 0, part.casefold())
            for part in re.split(r"(\d+)", name) if part]


def is_song_file(path) -> bool:
    return Path(path).suffix.lower() in AUDIO_EXTENSIONS


def is_photo_file(path) -> bool:
    return Path(path).suffix.lower() in PHOTO_EXTENSIONS


def _hidden(parts) -> bool:
    return any(part.startswith(".") for part in parts)


def library_of(config) -> "Library":
    """The library folders of a config, without the program's own folders."""
    return Library(config.library_folders, own=(config.cache_dir, config.output_dir))


class Library:
    def __init__(self, folders, own=()):
        self.folders = [Path(os.path.abspath(folder)) for folder in folders]
        self._real = [Path(os.path.realpath(folder)) for folder in self.folders]
        self._own = [Path(os.path.realpath(folder)) for folder in own]

    def roots(self) -> list[dict]:
        return [{"path": str(folder), "name": folder.name or str(folder),
                 "exists": folder.is_dir()} for folder in self.folders]

    def _inside(self, real: Path) -> bool:
        return any(real == root or real.is_relative_to(root) for root in self._real)

    def _is_own(self, path) -> bool:
        real = Path(os.path.realpath(path))
        return any(real == folder or real.is_relative_to(folder) for folder in self._own)

    def check(self, path, must_exist: bool = True) -> Path:
        """The path, cleaned, when it is inside a library folder (also after following
        links) and not hidden; raises UserError otherwise."""
        text = str(path)
        if not text or "\x00" in text or not os.path.isabs(text):
            raise UserError("path.invalid", f"{text!r} is not a full path", path=text)
        clean = Path(os.path.normpath(text))
        for folder in self.folders:
            if clean == folder or clean.is_relative_to(folder):
                if _hidden(clean.relative_to(folder).parts):
                    raise UserError("path.hidden", f"{clean} is hidden (its name or a "
                                    f"folder's starts with '.')", path=str(clean))
                if not self._inside(Path(os.path.realpath(clean))):
                    raise UserError("path.outside", f"{clean} leads out of the library "
                                    f"folders", path=str(clean))
                if self._is_own(clean):
                    raise UserError("path.own", f"{clean} holds hitstar-extended's own "
                                    f"files (cache_dir, output_dir)", path=str(clean))
                if must_exist and not clean.exists():
                    raise NotFound("path.missing", f"{clean} doesn't exist", path=str(clean))
                return clean
        raise UserError("path.outside", f"{clean} is not in a library folder (config: "
                        f"library_folders)", path=str(clean))

    def contains(self, path) -> bool:
        try:
            self.check(path, must_exist=False)
        except UserError:
            return False
        return True

    def listing(self, folder: Path, kind: str) -> dict:
        """The folders in a folder, and its files of a kind (music: audio files, photos:
        pictures), sorted by name; how many other files it holds."""
        folder = self.check(folder)
        if not folder.is_dir():
            raise UserError("path.not_folder", f"{folder} is not a folder", path=str(folder))
        folders, files, others = [], [], 0
        try:
            entries = list(os.scandir(folder))
        except OSError as exc:
            raise UserError("path.unreadable", f"can't read {folder}: {exc.strerror}",
                            path=str(folder)) from None
        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_symlink() and not self._inside(Path(os.path.realpath(entry.path))):
                    continue
                if entry.is_dir():
                    if not self._is_own(entry.path):
                        folders.append({"name": entry.name, "path": entry.path})
                    continue
                suffix = os.path.splitext(entry.name)[1].lower()
                if kind == "music" and suffix in AUDIO_LIKE:
                    usable = suffix in AUDIO_EXTENSIONS
                elif kind == "photos" and suffix in PHOTO_EXTENSIONS:
                    usable = True
                else:
                    others += 1
                    continue
                info = entry.stat()
            except OSError:
                continue
            files.append({"name": entry.name, "path": entry.path, "size": info.st_size,
                          "mtime": int(info.st_mtime), "usable": usable})
        folders.sort(key=lambda item: natural(item["name"]))
        files.sort(key=lambda item: natural(item["name"]))
        return {"path": str(folder), "parent": self._parent(folder), "folders": folders,
                "files": files, "others": others}

    def _parent(self, folder: Path) -> str | None:
        if folder in self.folders:
            return None
        return str(folder.parent)

    def walk(self, folder, kind: str):
        """Every usable file of a kind under folder (it may be a file itself), in name order;
        hidden ones and folders reached through links are left out."""
        folder = self.check(folder)
        wanted = is_song_file if kind == "music" else is_photo_file
        if not folder.is_dir():
            if wanted(folder):
                yield folder
            return
        for root, dirs, names in os.walk(folder):
            dirs[:] = sorted((d for d in dirs if not d.startswith(".")
                              and not os.path.islink(os.path.join(root, d))
                              and not self._is_own(os.path.join(root, d))), key=natural)
            for name in sorted(names, key=natural):
                path = Path(root) / name
                if not name.startswith(".") and wanted(path) and \
                        (not path.is_symlink() or self._inside(Path(os.path.realpath(path)))):
                    yield path
