"""Settings from config.yaml, each overridable by an environment variable HITSTAR_EXTENDED_<KEY>.

Relative paths count from the folder of the config file.
"""

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from urllib.parse import urlsplit

import yaml

ENV_PREFIX = "HITSTAR_EXTENDED_"

PAGE_SIZES_MM = {"A4": (210.0, 297.0), "Letter": (215.9, 279.4)}
DUPLEX_MODES = ("long-edge", "short-edge", "none")
QR_ERROR_CORRECTIONS = ("M", "H")
OUTPUT_FORMATS = ("pdf", "jpg", "both")
PICTURE_CROPS = ("center", "smart")
DB_BACKENDS = ("sqlite", "mariadb")
EXAMPLE_DOMAINS = ("example.com", "example.net", "example.org")  # reserved for examples


class ConfigError(ValueError):
    pass


@dataclass
class Config:
    music_folders: list[Path] = field(default_factory=list)
    pictures_folder: Path = Path("pictures")
    db_path: Path = Path("cards.db")
    cache_dir: Path | None = None  # default: "cache" next to db_path
    db_backend: str = "sqlite"
    db_host: str = "localhost"
    db_port: int = 3306
    db_socket: str = ""
    db_user: str = ""
    db_password: str = ""
    db_name: str = ""
    base_url: str = "http://localhost:8000"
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
    output_dir: Path = Path("output")  # print runs go to <output_dir>/<deck>/<folder>
    deck: str = "default"  # the deck the builder's commands use when none is named
    jpg_dpi: int = 300
    picture_crop: str = "center"  # or "smart": keep the people whole (see framing.py)
    pictures_by_year: bool = True  # False: any picture can go on any card
    picture_any_year_fallback: bool = False
    pick_songs: bool = False  # True: only songs picked on the command line get a card
    music_excludes: list[str] = field(default_factory=list)
    picture_excludes: list[str] = field(default_factory=list)

    def __post_init__(self):
        if self.cache_dir is None:
            self.cache_dir = Path(self.db_path).parent / "cache"

    @property
    def card_size_mm(self) -> tuple[float, float]:
        return self.card_w_cm * 10.0, self.card_h_cm * 10.0

    @property
    def grid_size_mm(self) -> tuple[float, float]:
        """Width and height the card grid needs, margins included."""
        card_w, card_h = self.card_size_mm
        return (self.cols * card_w + (self.cols - 1) * self.spacing_mm + 2 * self.margin_mm,
                self.rows * card_h + (self.rows - 1) * self.spacing_mm + 2 * self.margin_mm)

    @property
    def page_size_mm(self) -> tuple[float, float]:
        if self.page == "grid":
            return self.grid_size_mm
        return PAGE_SIZES_MM[self.page]

    def validate(self) -> None:
        def one_of(name, allowed):
            if getattr(self, name) not in allowed:
                raise ConfigError(f"{name} must be one of {', '.join(allowed)}, "
                                  f"got {getattr(self, name)!r}")

        one_of("page", (*PAGE_SIZES_MM, "grid"))
        one_of("duplex", DUPLEX_MODES)
        one_of("qr_error_correction", QR_ERROR_CORRECTIONS)
        one_of("output_format", OUTPUT_FORMATS)
        one_of("picture_crop", PICTURE_CROPS)
        one_of("db_backend", DB_BACKENDS)
        if self.card_w_cm <= 0 or self.card_h_cm <= 0:
            raise ConfigError("card_w_cm and card_h_cm must be greater than 0")
        if self.rows < 1 or self.cols < 1:
            raise ConfigError("rows and cols must be at least 1")
        if self.margin_mm < 0 or self.spacing_mm < 0:
            raise ConfigError("margin_mm and spacing_mm must not be negative")
        max_radius = min(self.card_size_mm) / 2
        if not 0 <= self.corner_radius_mm <= max_radius:
            raise ConfigError(f"corner_radius_mm must be between 0 and {max_radius:g}, "
                              f"got {self.corner_radius_mm:g}")
        if self.jpg_dpi < 72:
            raise ConfigError(f"jpg_dpi must be at least 72, got {self.jpg_dpi}")
        need_w, need_h = self.grid_size_mm
        page_w, page_h = self.page_size_mm
        if need_w > page_w + 1e-6 or need_h > page_h + 1e-6:
            raise ConfigError(
                f"{self.rows} rows x {self.cols} columns of {self.card_w_cm:g} x "
                f"{self.card_h_cm:g} cm cards need {need_w:g} x {need_h:g} mm with these "
                f"margins and spacing, but {self.page} is {page_w:g} x {page_h:g} mm. "
                f"Use fewer rows or columns, smaller margins, or page: grid.")
        url = urlsplit(self.base_url)
        if url.scheme not in ("http", "https") or not url.hostname or url.query or url.fragment:
            raise ConfigError(f"base_url must look like https://cards.example.com "
                              f"(optionally with a path), got {self.base_url!r}")
        if self.db_backend == "mariadb":
            for name in ("db_user", "db_name"):
                if not getattr(self, name):
                    raise ConfigError(f"{name} is required when db_backend is mariadb")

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


_PATHS = {"pictures_folder", "db_path", "cache_dir", "output_dir"}
_LISTS = {"music_folders", "music_excludes", "picture_excludes"}


def _convert(name: str, value, kind, base: Path):
    def path(value) -> Path:
        p = Path(os.path.expandvars(os.path.expanduser(str(value))))
        return p if p.is_absolute() else base / p

    if name in _LISTS:
        if isinstance(value, str):  # from the environment
            separator = os.pathsep if name == "music_folders" else ","
            value = [part.strip() for part in value.split(separator) if part.strip()]
        if not isinstance(value, list):
            raise ConfigError(f"{name} must be a list")
        return [path(v) for v in value] if name == "music_folders" else [str(v) for v in value]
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
    unknown = sorted(set(data) - set(known))
    if unknown:
        raise ConfigError(f"unknown setting(s) in {path}: {', '.join(unknown)}")

    values = {}
    for name, f in known.items():
        value = os.environ.get(ENV_PREFIX + name.upper(), data.get(name))
        if value is None:
            continue
        kind = f.type if f.type in (int, float, bool) else str
        values[name] = _convert(name, value, kind, base)
    cfg = Config(**values)
    if "db_path" not in values:
        cfg.db_path = base / cfg.db_path
        if "cache_dir" not in values:
            cfg.cache_dir = cfg.db_path.parent / "cache"
    if "pictures_folder" not in values:
        cfg.pictures_folder = base / cfg.pictures_folder
    if "output_dir" not in values:
        cfg.output_dir = base / cfg.output_dir
    cfg.base_url = cfg.base_url.rstrip("/")
    cfg.output_format = cfg.output_format.lower()
    cfg.picture_crop = cfg.picture_crop.lower()
    cfg.db_backend = cfg.db_backend.lower()
    cfg.deck = cfg.deck.strip()
    cfg.validate()
    return cfg
