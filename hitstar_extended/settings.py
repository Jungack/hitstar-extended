"""A version's settings: how photos go with songs, and how its cards are printed.

Every version has its own, saved with it: a new version starts with the settings of the
version it comes from, and a committed version prints the same way forever. New decks
start with the defaults from the config file.
"""

import json
from dataclasses import asdict, dataclass, fields

from .errors import UserError

MATCH_MODES = ("year", "random")  # a photo of the song's year, or any photo
YEAR_FALLBACKS = ("nearest", "any", "none")  # a year without photos: nearest year, any, none
CROPS = ("center", "smart")
PAGE_SIZES_MM = {"A4": (210.0, 297.0), "Letter": (215.9, 279.4)}
PAGES = (*PAGE_SIZES_MM, "grid")
DUPLEX_MODES = ("long-edge", "short-edge", "none")
QR_ERROR_CORRECTIONS = ("M", "H")
OUTPUT_FORMATS = ("pdf", "jpg", "both")

# Settings that change how a card looks: when they change, every card needs printing again.
LOOKS = ("crop", "card_w_cm", "card_h_cm", "corner_radius_mm", "qr_error_correction")


@dataclass
class Settings:
    match: str = "year"
    year_fallback: str = "nearest"
    crop: str = "center"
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
        return self.grid_size_mm if self.page == "grid" else PAGE_SIZES_MM[self.page]

    @property
    def per_sheet(self) -> int:
        return self.rows * self.cols

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    def looks(self) -> tuple:
        return tuple(getattr(self, name) for name in LOOKS)

    def validate(self) -> "Settings":
        def one_of(name, allowed):
            if getattr(self, name) not in allowed:
                raise UserError("settings.choice", f"{name} must be one of "
                                f"{', '.join(allowed)}, got {getattr(self, name)!r}",
                                name=name, allowed=list(allowed), value=getattr(self, name))

        one_of("match", MATCH_MODES)
        one_of("year_fallback", YEAR_FALLBACKS)
        one_of("crop", CROPS)
        one_of("page", PAGES)
        one_of("duplex", DUPLEX_MODES)
        one_of("qr_error_correction", QR_ERROR_CORRECTIONS)
        one_of("output_format", OUTPUT_FORMATS)
        if not (0 < self.card_w_cm <= 100 and 0 < self.card_h_cm <= 100):
            raise UserError("settings.card_size", "card_w_cm and card_h_cm must be greater "
                            "than 0 and at most 100")
        if not (1 <= self.rows <= 20 and 1 <= self.cols <= 20):
            raise UserError("settings.grid", "rows and cols must be between 1 and 20")
        if not (0 <= self.margin_mm <= 100 and 0 <= self.spacing_mm <= 100):
            raise UserError("settings.margins", "margin_mm and spacing_mm must be between "
                            "0 and 100")
        max_radius = min(self.card_size_mm) / 2
        if not 0 <= self.corner_radius_mm <= max_radius:
            raise UserError("settings.radius", f"corner_radius_mm must be between 0 and "
                            f"{max_radius:g}, got {self.corner_radius_mm:g}",
                            max=round(max_radius, 2))
        if not 72 <= self.jpg_dpi <= 1200:
            raise UserError("settings.dpi", f"jpg_dpi must be between 72 and 1200, "
                            f"got {self.jpg_dpi}")
        need_w, need_h = self.grid_size_mm
        page_w, page_h = self.page_size_mm
        if need_w > page_w + 1e-6 or need_h > page_h + 1e-6:
            raise UserError(
                "settings.too_big",
                f"{self.rows} rows x {self.cols} columns of {self.card_w_cm:g} x "
                f"{self.card_h_cm:g} cm cards need {need_w:g} x {need_h:g} mm with these "
                f"margins and spacing, but {self.page} is {page_w:g} x {page_h:g} mm. Use "
                f"fewer rows or columns, smaller margins, or page: grid.",
                need_w=round(need_w, 1), need_h=round(need_h, 1), page=self.page,
                page_w=page_w, page_h=page_h)
        return self


_KINDS = {f.name: f.type for f in fields(Settings)}


def convert(name: str, value):
    """A setting's value from text (command line, environment) or JSON, as its type."""
    kind = _KINDS.get(name)
    if kind is None:
        raise UserError("settings.unknown", f"unknown setting {name!r}; the settings are: "
                        f"{', '.join(_KINDS)}", name=name)
    if kind is str:
        if not isinstance(value, str):
            raise UserError("settings.type", f"{name} must be text", name=name)
        value = value.strip()
        if name == "qr_error_correction":
            return value.upper()
        if name == "page":  # A4, Letter and grid, however they are typed
            return {page.lower(): page for page in PAGES}.get(value.lower(), value)
        return value.lower()
    if isinstance(value, bool):
        raise UserError("settings.type", f"{name} must be a number", name=name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise UserError("settings.type", f"{name} must be a number, got {value!r}",
                        name=name) from None
    if kind is int:
        if number != int(number):
            raise UserError("settings.type", f"{name} must be a whole number, got {value!r}",
                            name=name)
        return int(number)
    return number


def changed(settings: Settings, changes: dict) -> Settings:
    """New settings: these with some values changed, checked."""
    values = asdict(settings)
    for name, value in changes.items():
        values[name] = convert(name, value)
    return Settings(**values).validate()


def from_json(text: str) -> Settings:
    """Saved settings; values a newer or older program saved that this one doesn't know
    are left out, missing ones get their default."""
    data = json.loads(text or "{}")
    return Settings(**{k: v for k, v in data.items() if k in _KINDS})
