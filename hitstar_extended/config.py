"""Settings from config.yaml, each overridable by an environment variable HITSTAR_EXTENDED_<KEY>.

Relative paths count from the folder of the config file.
"""

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from . import settings as card_settings
from .errors import UserError

ENV_PREFIX = "HITSTAR_EXTENDED_"
DB_BACKENDS = ("sqlite", "mariadb")
EXAMPLE_DOMAINS = ("example.com", "example.net", "example.org")  # reserved for examples

# Settings of hitstar-extended 1, still accepted: these three under their new name, the
# others only for 'migrate' (music_folders, pictures_folder) or not used any more.
_RENAMED = {"pictures_by_year": "photo_match", "picture_any_year_fallback": "photo_year_fallback",
            "picture_crop": "photo_crop"}
_UNUSED = ("pick_songs", "music_excludes")


class ConfigError(ValueError):
    pass


@dataclass
class Config:
    # The folders the admin page shows: songs and photos are picked from them.
    library_folders: list[Path] = field(default_factory=list)
    db_path: Path = Path("cards.db")
    cache_dir: Path | None = None  # default: "cache" next to db_path
    output_dir: Path = Path("output")  # prints go to <output_dir>/<deck>/<version>
    db_backend: str = "sqlite"
    db_host: str = "localhost"
    db_port: int = 3306
    db_socket: str = ""
    db_user: str = ""
    db_password: str = ""
    db_name: str = ""
    base_url: str = "http://localhost:8000"
    deck: str = ""  # the deck commands use when they name none (default: the only one)
    admin_login: bool = True  # False: the admin page asks for no password
    admin_password_file: Path | None = None  # default: "admin-password" next to db_path
    # New decks start with these settings; each version can change them.
    photo_match: str = "year"
    photo_year_fallback: str = "nearest"
    photo_crop: str = "center"
    card_w_cm: float = 8.5
    card_h_cm: float = 5.5
    page: str = "A4"
    rows: int = 3
    cols: int = 2
    margin_mm: float = 10.0
    spacing_mm: float = 5.0
    corner_radius_mm: float = 3.0
    duplex: str = "long-edge"
    qr_error_correction: str = "M"
    output_format: str = "both"
    jpg_dpi: int = 300
    # Only 'migrate' reads these: where the decks of hitstar-extended 1 found songs and photos.
    music_folders: list[Path] = field(default_factory=list)
    pictures_folder: Path = Path("pictures")
    picture_excludes: list[str] = field(default_factory=list)

    def __post_init__(self):
        if self.cache_dir is None:
            self.cache_dir = Path(self.db_path).parent / "cache"
        if self.admin_password_file is None:
            self.admin_password_file = Path(self.db_path).parent / "admin-password"

    def new_deck_settings(self) -> card_settings.Settings:
        return card_settings.Settings(
            match=self.photo_match, year_fallback=self.photo_year_fallback,
            crop=self.photo_crop, card_w_cm=self.card_w_cm, card_h_cm=self.card_h_cm,
            page=self.page, rows=self.rows, cols=self.cols, margin_mm=self.margin_mm,
            spacing_mm=self.spacing_mm, corner_radius_mm=self.corner_radius_mm,
            duplex=self.duplex, qr_error_correction=self.qr_error_correction,
            output_format=self.output_format, jpg_dpi=self.jpg_dpi)

    def validate(self) -> None:
        if self.db_backend not in DB_BACKENDS:
            raise ConfigError(f"db_backend must be one of {', '.join(DB_BACKENDS)}, "
                              f"got {self.db_backend!r}")
        try:
            self.new_deck_settings().validate()
        except UserError as exc:
            raise ConfigError(f"{exc} (in the settings for new decks)") from None
        url = urlsplit(self.base_url)
        if url.scheme not in ("http", "https") or not url.hostname or url.query or url.fragment:
            raise ConfigError(f"base_url must look like https://cards.example.com "
                              f"(optionally with a path), got {self.base_url!r}")
        if self.db_backend == "mariadb":
            for name in ("db_user", "db_name"):
                if not getattr(self, name):
                    raise ConfigError(f"{name} is required when db_backend is mariadb")
        for folder in self.library_folders:
            if not Path(folder).is_absolute():
                raise ConfigError(f"library folder {folder} must be a full path")
            for name in ("cache_dir", "output_dir"):  # their files never show: see files.py
                own = Path(getattr(self, name))
                if Path(folder) == own or Path(folder).is_relative_to(own):
                    raise ConfigError(f"library folder {folder} is in {name} ({own}), "
                                      f"which holds hitstar-extended's own files")

    @property
    def base_url_unusable(self) -> str | None:
        """Why phones could never open base_url, or None."""
        host = urlsplit(self.base_url).hostname or ""
        if host in ("localhost", "::1") or host.startswith("127.") or \
                host.endswith((".local", ".localhost")):
            return "phones can't open that address"
        if host.rpartition(".")[2] in ("example", "invalid", "test") or \
                any(host == name or host.endswith("." + name) for name in EXAMPLE_DOMAINS):
            return "that is an example address, not your server's"
        return None


_PATHS = {"db_path", "cache_dir", "output_dir", "admin_password_file", "pictures_folder"}
_FOLDER_LISTS = {"library_folders", "music_folders"}


def _convert(name: str, value, kind, base: Path):
    def path(value) -> Path:
        p = Path(os.path.expandvars(os.path.expanduser(str(value))))
        return p if p.is_absolute() else base / p

    if name in _FOLDER_LISTS:
        if isinstance(value, str):  # from the environment: folders separated by ':'
            value = [part.strip() for part in value.split(os.pathsep) if part.strip()]
        if not isinstance(value, list):
            raise ConfigError(f"{name} must be a list of folders")
        return [path(v) for v in value]
    if name == "picture_excludes":
        if isinstance(value, str):  # from the environment: patterns separated by ','
            value = [part.strip() for part in value.split(",") if part.strip()]
        if not isinstance(value, list):
            raise ConfigError(f"{name} must be a list of patterns")
        return [str(v) for v in value]
    if name in _PATHS:
        return path(value)
    if kind is bool:
        if isinstance(value, str):
            if value.strip().lower() not in ("1", "true", "yes", "on", "0", "false", "no", "off"):
                raise ConfigError(f"{name} must be true or false, got {value!r}")
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    try:
        return kind(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{name} must be a {kind.__name__}, got {value!r}") from None


def _setting(data: dict, name: str):
    return os.environ.get(ENV_PREFIX + name.upper(), data.get(name))


def load_config(path: str | Path | None = None) -> Config:
    """Read config.yaml (or only defaults and environment when path is None)."""
    data = {}
    base = Path.cwd()
    if path is not None:
        path = Path(path)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            raise ConfigError(f"config file {path} not found "
                              f"(copy config.example.yaml to config.yaml)") from None
        if not isinstance(data, dict):
            raise ConfigError(f"{path} must contain settings as 'key: value' lines")
        base = path.resolve().parent
    known = {f.name: f for f in fields(Config)}
    unknown = sorted(set(data) - set(known) - set(_RENAMED) - set(_UNUSED))
    if unknown:
        raise ConfigError(f"unknown setting(s) in {path}: {', '.join(unknown)}")

    values = {}
    for old, new in _RENAMED.items():  # the old name counts while the new one isn't set
        value = _setting(data, old)
        if value is None or _setting(data, new) is not None:
            continue
        if new == "photo_crop":
            values[new] = str(value)
        else:
            flag = _convert(old, value, bool, base)
            values[new] = (("year" if flag else "random") if new == "photo_match"
                           else ("any" if flag else "none"))
    for name, f in known.items():
        value = _setting(data, name)
        if value is None:
            continue
        kind = f.type if f.type in (int, float, bool) else str
        values[name] = _convert(name, value, kind, base)
    cfg = Config(**values)
    for name in ("db_path", "output_dir", "pictures_folder"):
        if name not in values:
            setattr(cfg, name, base / getattr(cfg, name))
    if "cache_dir" not in values:
        cfg.cache_dir = cfg.db_path.parent / "cache"
    if "admin_password_file" not in values:
        cfg.admin_password_file = cfg.db_path.parent / "admin-password"
    cfg.base_url = cfg.base_url.rstrip("/")
    cfg.db_backend = cfg.db_backend.lower()
    cfg.deck = cfg.deck.strip()
    for name in ("photo_match", "photo_year_fallback", "photo_crop", "output_format",
                 "duplex"):
        setattr(cfg, name, getattr(cfg, name).strip().lower())
    cfg.qr_error_correction = cfg.qr_error_correction.strip().upper()
    cfg.page = card_settings.convert("page", cfg.page)  # A4, Letter or grid, however typed
    cfg.library_folders = [Path(os.path.abspath(folder)) for folder in cfg.library_folders]
    cfg.validate()
    return cfg
