"""Glob patterns that name files: --only, --exclude, --exclude-picture and their settings."""

from fnmatch import fnmatchcase
from pathlib import Path


def matches(path: Path, folder: Path, patterns) -> bool:
    """Does a pattern match the file's name or its path inside the folder?

    Upper and lower case don't matter. Only a pattern that starts with / is compared with
    the full path too: otherwise '*music*' would match everything in a folder called Music.
    """
    inside = path.relative_to(folder).as_posix()
    for pattern in patterns:
        names = [path.name, inside, f"/{inside}"]
        if pattern.startswith("/"):
            names.append(path.as_posix())
        if any(fnmatchcase(name.casefold(), pattern.casefold()) for name in names):
            return True
    return False
