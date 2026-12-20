"""Printing cards: the grid on the page, fronts and backs, as one PDF and JPG pages.

Pages alternate: fronts of a sheet, then the backs of the same sheet. Each back
sits where the sheet's flip brings it behind its front (see back_position);
nothing is ever mirrored, so the backs read normally. Both sides carry the card's
number and a three-letter code, so fronts and backs that got mixed up find each
other again.

A back has the colour of its picture (see colours.py): the picture sits in it
with a thin mat round it, beside or above the answer; the text never covers the
picture (see back_layout). Fronts look the same on every card.
"""

import functools
import hashlib
import io
import json
import math
from dataclasses import dataclass
from pathlib import Path

import pypdfium2
import qrcode
from qrcode.constants import ERROR_CORRECT_H, ERROR_CORRECT_M
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from . import colours, framing, pictures

MM = 72 / 25.4  # PDF points per millimetre
PRINT_DPI = 300  # pictures are scaled down to this resolution

LINE = (0.72, 0.74, 0.80)  # the front's cut line
NUMBER = (0.25, 0.27, 0.33)  # the front's number and code
CODE_LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford's base 32: no I, L, O or U

_FONT_ROOTS = ("/usr/share/fonts", "/usr/local/share/fonts", "~/.local/share/fonts", "~/.fonts")
# TrueType fonts for letters DejaVu Sans lacks, tried in this order. (reportlab can't
# embed the Noto CJK fonts: their outlines are CFF.)
_FALLBACK_FONT_FILES = (
    "DroidSansFallbackFull.ttf",  # Chinese and Japanese: package fonts-droid-fallback
    "NanumGothic.ttf",            # Korean: package fonts-nanum
)


def card_url(base_url: str, token: str) -> str:
    """What a card's QR code says."""
    return f"{base_url.rstrip('/')}/c/{token}"


def card_code(token: str) -> str:
    """Three letters from the card's token. With the number they tell cards apart even
    between decks, which reuse numbers; they say nothing about the song."""
    value = int.from_bytes(hashlib.sha256(token.encode()).digest()[:2], "big")
    return "".join(CODE_LETTERS[(value >> shift) & 31] for shift in (10, 5, 0))


def card_label(card) -> str:
    """What both sides of a card say, to put fronts and backs together again."""
    return f"No. {card['card_number']} · {card_code(card['token'])}"


@functools.cache
def _font_file(name: str) -> Path | None:
    for root in _FONT_ROOTS:
        folder = Path(root).expanduser()
        if folder.is_dir():
            for path in sorted(folder.rglob(name)):
                return path
    return None


@functools.cache
def load_fonts() -> tuple[str, str]:
    """(regular, bold): DejaVu Sans covers accents and most alphabets; Helvetica only Latin-1."""
    regular, bold = _font_file("DejaVuSans.ttf"), _font_file("DejaVuSans-Bold.ttf")
    if not (regular and bold):
        return "Helvetica", "Helvetica-Bold"
    pdfmetrics.registerFont(TTFont("DejaVuSans", str(regular)))
    pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", str(bold)))
    return "DejaVuSans", "DejaVuSans-Bold"


@functools.cache
def _fallback_fonts() -> tuple[str, ...]:
    names = []
    for file_name in _FALLBACK_FONT_FILES:
        if path := _font_file(file_name):
            pdfmetrics.registerFont(TTFont(path.stem, str(path)))
            names.append(path.stem)
    return tuple(names)


@functools.cache
def _has_glyph(font: str, char: str) -> bool:
    glyphs = getattr(getattr(pdfmetrics.getFont(font), "face", None), "charToGlyph", None)
    if glyphs is None:  # Helvetica and the other built-in fonts: Western European letters
        try:
            char.encode("cp1252")
        except UnicodeEncodeError:
            return False
        return True
    return ord(char) in glyphs


def _font_for(char: str, font: str) -> str | None:
    """The font that prints char: the given one, or else the first fallback font that can."""
    if char.isspace() or _has_glyph(font, char):
        return font
    return next((f for f in _fallback_fonts() if _has_glyph(f, char)), None)


def _runs(text: str, font: str) -> list[tuple[str, str]]:
    """text split into (piece, font) runs; letters no font has stay in the given font."""
    runs: list[list[str]] = []
    for char in text:
        use = _font_for(char, font) or font
        if runs and runs[-1][1] == use:
            runs[-1][0] += char
        else:
            runs.append([char, use])
    return [(piece, use) for piece, use in runs]


def text_width(text: str, font: str, size: float) -> float:
    return sum(pdfmetrics.stringWidth(piece, use, size) for piece, use in _runs(text, font))


def draw_text(pdf, x: float, y: float, text: str, font: str, size: float) -> None:
    for piece, use in _runs(text, font):
        pdf.setFont(use, size)
        pdf.drawString(x, y, piece)
        x += pdfmetrics.stringWidth(piece, use, size)


def unprintable(text: str, font: str) -> str:
    """The letters of text that no installed font can print."""
    return "".join(dict.fromkeys(char for char in text if _font_for(char, font) is None))


# --- where the cards go ----------------------------------------------------------------

def slots(config) -> list[tuple[float, float]]:
    """Top-left corner of each card on a page, in mm from the page's top-left, row by row."""
    card_w, card_h = config.card_size_mm
    return [(config.margin_mm + col * (card_w + config.spacing_mm),
             config.margin_mm + row * (card_h + config.spacing_mm))
            for row in range(config.rows) for col in range(config.cols)]


def back_position(x: float, y: float, config) -> tuple[float, float]:
    """Where the back of the card at (x, y) goes on the back page.

    Flipping a sheet over its long edge turns a portrait page left to right,
    but a landscape page top to bottom; over the short edge it is the other
    way round. (Like a printer's duplex setting, this refers to the page as
    it shows in the PDF.)
    """
    page_w, page_h = config.page_size_mm
    card_w, card_h = config.card_size_mm
    if config.duplex == "none":
        return x, y
    if (config.duplex == "long-edge") == (page_h >= page_w):
        return page_w - x - card_w, y
    return x, page_h - y - card_h


# --- text ------------------------------------------------------------------------------

def _wrap(text: str, font: str, size: float, width: float) -> list[str]:
    """Greedy word wrap; a word wider than the line is broken between letters."""
    width += 1e-6  # a word shrunk to the exact width fits
    lines, line = [], ""
    for word in text.split():
        while text_width(word, font, size) > width and len(word) > 1:
            cut = len(word) - 1
            while cut > 1 and text_width(word[:cut], font, size) > width:
                cut -= 1
            if line:
                lines.append(line)
                line = ""
            lines.append(word[:cut])
            word = word[cut:]
        trial = f"{line} {word}".strip()
        if text_width(trial, font, size) <= width:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + [line] if line else lines


def fit_text(text: str, font: str, size: float, min_size: float, width: float,
             max_lines: int) -> tuple[list[str], float]:
    """Lines and font size for text in a box: shrink first, so that words stay whole and
    the lines fit; cut with '…' only as a last resort."""
    longest = max((text_width(word, font, 1) for word in text.split()), default=0)
    if longest * size > width:
        size = max(min_size, width / longest)
    while True:
        lines = _wrap(text, font, size, width)
        if len(lines) <= max_lines or size <= min_size:
            break
        size = max(min_size, size - 0.25)
    if len(lines) > max_lines:
        last = lines[max_lines - 1]
        while last and text_width(last + "…", font, size) > width:
            last = last[:-1].rstrip()
        lines = lines[:max_lines - 1] + [last + "…"]
    return lines, size


# --- one card --------------------------------------------------------------------------

def _card_outline(pdf, x, y, w, h, config, stroke=0, clip=False) -> None:
    path = pdf.beginPath()
    radius = config.corner_radius_mm * MM
    if radius > 0:
        path.roundRect(x, y, w, h, radius)
    else:
        path.rect(x, y, w, h)
    if clip:
        pdf.clipPath(path, stroke=0, fill=0)
    else:
        pdf.drawPath(path, stroke=stroke, fill=0)


def _qr_modules(url: str, error_correction: str) -> list[list[bool]]:
    level = ERROR_CORRECT_H if error_correction == "H" else ERROR_CORRECT_M
    code = qrcode.QRCode(error_correction=level, border=0)
    code.add_data(url)
    code.make(fit=True)
    return code.get_matrix()


def _draw_front(pdf, x, y, w, h, card, config, fonts) -> None:
    """QR code, card number and code; nothing else, so nothing hints at the song."""
    pdf.setStrokeColorRGB(*LINE)
    pdf.setLineWidth(0.5)
    _card_outline(pdf, x, y, w, h, config, stroke=1)

    modules = _qr_modules(card_url(config.base_url, card["token"]), config.qr_error_correction)
    count = len(modules) + 8  # with the 4-module quiet zone on each side
    side = min(w * 0.9, h * 0.72)
    module = side / count
    number_size = min(w, h) / (55 * MM) * 11
    group = side + number_size * 1.2
    left = x + (w - side) / 2
    top = y + h - (h - group) / 2
    pdf.setFillColorRGB(0, 0, 0)
    for row, cells in enumerate(modules):
        col = 0
        while col < len(cells):
            if not cells[col]:
                col += 1
                continue
            start = col
            while col < len(cells) and cells[col]:
                col += 1
            pdf.rect(left + (start + 4) * module, top - (row + 5) * module,
                     (col - start) * module, module, stroke=0, fill=1)
    pdf.setFillColorRGB(*NUMBER)
    pdf.setFont(fonts[1], number_size)
    pdf.drawCentredString(x + w / 2, top - side - number_size * 0.9, card_label(card))


# --- the back --------------------------------------------------------------------------

MAT = 0.04  # the mat round the picture, as a share of the card's short side
LOW_DPI = 150  # pictures with fewer pixels than this per inch print blurry


@dataclass(frozen=True)
class BackLayout:
    """Where things go on a back: boxes (x, y, width, height) in points from the card's
    lower left corner, the margin round the picture and the text, and the part of the
    picture that shows (fractions of it)."""
    panel: tuple
    mat: float
    picture: tuple | None = None
    crop: tuple | None = None
    side: str = "all"  # where the panel is: "left", "bottom", or "all" without a picture


def back_layout(w: float, h: float, picture_size=None, people=()) -> BackLayout:
    """The picture beside or above the answer's panel, for a back of any size and shape.

    The whole back has the panel's colour, and the picture sits in it with a thin mat
    on its other three sides: no picture touches the card's edge, so cards printed
    edge to edge stay apart, and a cut a little off the line still looks right. The
    panel takes the room the picture doesn't need, within limits. Of the two
    arrangements the one wins that keeps more of the people whole and shows more of
    the picture, larger.
    """
    short = min(w, h)
    mat = MAT * short
    if picture_size is None:
        return BackLayout(panel=(0, 0, w, h), mat=mat)
    ratio = picture_size[0] / picture_size[1]
    beside = min(max(w - mat - ratio * (h - 2 * mat), 0.42 * short), 0.5 * w)
    below = min(max(h - mat - (w - 2 * mat) / ratio, 0.3 * short), 0.5 * h)
    best = None
    for side, panel, picture in (
            ("left", (0, 0, beside, h), (beside, mat, w - beside - mat, h - 2 * mat)),
            ("bottom", (0, 0, w, below), (mat, below, w - 2 * mat, h - below - mat))):
        aspect = picture[2] / picture[3]
        crop, kept = framing.window(picture_size, aspect, people)
        shown = min(aspect, ratio) / max(aspect, ratio)
        score = (1 + kept) / 2 * shown * math.sqrt(picture[2] * picture[3] / (w * h))
        if best is None or score > best[0] + 1e-9:
            best = (score, BackLayout(panel, mat, picture, crop, side))
    return best[1]


def _fit_lines(parts, width: float, height: float) -> list[tuple]:
    """Lines (text, font, size, colour) of parts (text, font, size, min_size, max_lines,
    colour) wrapped to width and shrunk together until they fit height; lines are only
    dropped, marked with '…', when even the smallest sizes don't fit."""
    factor, height = 1.0, height + 1e-6  # words that need exactly the height fit
    while True:
        lines = []
        for text, font, size, min_size, max_lines, colour in parts:
            wrapped, used = fit_text(text, font, max(min_size, size * factor), min_size,
                                     width, max_lines)
            lines += [(line, font, used, colour) for line in wrapped]
        if _height(lines) <= height or all(size * factor <= min_size
                                           for _, _, size, min_size, _, _ in parts):
            break
        factor -= 0.05
    if _height(lines) > height and len(lines) > 1:
        while len(lines) > 1 and _height(lines) > height:
            lines.pop()
        text, font, size, colour = lines[-1]
        while text and text_width(text + "…", font, size) > width:
            text = text[:-1].rstrip()
        lines[-1] = (text + "…", font, size, colour)
    return lines


def _height(lines) -> float:
    return sum(1.22 * size for _, _, size, _ in lines)


def _least(parts, width: float) -> float:
    """The height parts need at least in a column this wide: at their smallest sizes."""
    smallest = [(text, font, least, least, most, colour)
                for text, font, _, least, most, colour in parts]
    return _height(_fit_lines(smallest, width, math.inf))


def _stack(pdf, x: float, top: float, lines, centre: bool = False) -> None:
    """Lines one below the other, the first one's capitals touching top."""
    baseline = top + 0.46 * lines[0][2]
    for text, font, size, colour in lines:
        baseline -= 1.22 * size
        pdf.setFillColorRGB(*colour)
        start = x - text_width(text, font, size) / 2 if centre else x
        draw_text(pdf, start, baseline, text, font, size)


def _draw_answer(pdf, x, y, w, h, layout: BackLayout, card, fonts,
                 palette: colours.Palette) -> list[tuple]:
    """Year, artist, title, number and code in the panel; returns the lines it drew.

    The year goes above artist and title, or beside them in a low panel, whichever
    lets it be larger; number and code go at the bottom."""
    regular, bold = fonts
    scale = min(w, h) / (55 * MM)
    px, py, pw, ph = layout.panel
    px, py, pad = x + px, y + py, layout.mat
    inner_w, inner_h = pw - 2 * pad, ph - 2 * pad
    year = str(card["year"])
    one = text_width(year, bold, 1)
    label = (card_label(card), regular, 6 * scale, palette.label)
    words = [(card["artist"], bold, 10 * scale, 6 * scale, 3, palette.artist),
             (card["title"], regular, 8.5 * scale, 5.5 * scale, 7, palette.title)]
    spacer = ("", regular, 0.4 * words[0][2], palette.title)  # between year and words
    under = _height([spacer]) + 2.2 * label[2]  # what goes under the year besides the words
    largest = min((34 if layout.side == "all" else 24) * scale, inner_w / one)
    above = min(largest, (inner_h - under - _least(words, inner_w)) / 0.76)
    beside = min(26 * scale, (inner_h - 1.7 * label[2]) / 0.76, 0.3 * pw / one)
    column = max(beside * one, text_width(label[0], regular, label[2])) + 1.5 * pad
    if (layout.side == "bottom" and beside > above
            and _least(words, inner_w - column) <= inner_h):
        year_line = (year, bold, beside, palette.year)
        lines = _fit_lines(words, inner_w - column, inner_h)
        _stack(pdf, px + pad, py + ph - pad, [year_line])
        _stack(pdf, px + pad + column, py + ph - pad, lines)
        _stack(pdf, px + pad, py + pad + 0.76 * label[2], [label])
        return [year_line, label, *lines]
    above = max(above, largest / 2)  # with less room the words are cut short instead
    year_line = (year, bold, above, palette.year)
    lines = [year_line, spacer, *_fit_lines(words, inner_w, inner_h - 0.76 * above - under)]
    if layout.side == "all":  # no picture: the answer in the middle of the card
        block = 0.76 * above + _height(lines[1:])
        _stack(pdf, px + pw / 2, py + (ph + block) / 2, lines, centre=True)
        _stack(pdf, px + pw / 2, py + pad + 0.76 * label[2], [label], centre=True)
    else:
        _stack(pdf, px + pad, py + ph - pad, lines)
        _stack(pdf, px + pad, py + pad + 0.76 * label[2], [label])
    return [year_line, label, *lines[2:]]


def _draw_back(pdf, x, y, w, h, card, config, fonts, picture_folder, warnings) -> None:
    """The picture in a mat of its colour, beside or above year, artist, title, number
    and code."""
    picture = Path(picture_folder) / card["picture"] if card["picture"] else None
    if picture and not picture.is_file():
        warnings.append(f"card {card['card_number']}: picture {card['picture']} not found, "
                        f"printed without picture")
        picture = None
    layout, image, palette = back_layout(w, h), None, colours.DEFAULT
    if picture:
        people = (framing.subjects_in(picture, config.cache_dir)
                  if config.picture_crop == "smart" else ())
        layout = back_layout(w, h, pictures.upright_size(picture), people)
        width, height = layout.picture[2:]
        image = pictures.cropped(picture, layout.crop, (round(width / 72 * PRINT_DPI),
                                                        round(height / 72 * PRINT_DPI)))
        palette = colours.of_picture(image)
        dpi = image.width / (width / 72)
        if dpi < LOW_DPI:
            warnings.append(f"card {card['card_number']}: picture {card['picture']} has only "
                            f"{dpi:.0f} dpi on this card and may print blurry")
    pdf.saveState()
    _card_outline(pdf, x, y, w, h, config, clip=True)
    pdf.setFillColorRGB(*palette.panel)
    pdf.rect(x, y, w, h, stroke=0, fill=1)
    if image:
        qx, qy, qw, qh = layout.picture
        data = io.BytesIO()
        image.save(data, "JPEG", quality=90)
        pdf.drawImage(ImageReader(data), x + qx, y + qy, qw, qh)
    lines = _draw_answer(pdf, x, y, w, h, layout, card, fonts, palette)
    pdf.restoreState()
    missing = "".join(dict.fromkeys(char for text, font, _, _ in lines
                                    for char in unprintable(text, font)))
    if missing:
        warnings.append(f"card {card['card_number']}: no installed font has {missing} "
                        f"(see README, Printing)")


# --- whole print runs ------------------------------------------------------------------

def write_pdf(cards, config, picture_folder: Path, path: Path) -> dict:
    """All cards, a page of fronts followed by the page of their backs; returns a summary."""
    fonts = load_fonts()
    page_w, page_h = (v * MM for v in config.page_size_mm)
    card_w, card_h = (v * MM for v in config.card_size_mm)
    places = slots(config)
    warnings: list[str] = []
    pdf = canvas.Canvas(str(path), pagesize=(page_w, page_h), invariant=True)
    pdf.setTitle("hitstar-extended cards")
    sheets = [cards[i:i + len(places)] for i in range(0, len(cards), len(places))]
    for sheet in sheets:
        for side in ("front", "back"):
            for card, (x, y) in zip(sheet, places, strict=False):  # the last sheet may be short
                if side == "back":
                    x, y = back_position(x, y, config)
                left, bottom = x * MM, page_h - y * MM - card_h
                if side == "front":
                    _draw_front(pdf, left, bottom, card_w, card_h, card, config, fonts)
                else:
                    _draw_back(pdf, left, bottom, card_w, card_h, card, config, fonts,
                               picture_folder, warnings)
            pdf.showPage()
    pdf.save()
    return {"pages": 2 * len(sheets), "warnings": warnings}


def write_jpgs(pdf_path: Path, folder: Path, dpi: int) -> list[Path]:
    """Every PDF page as page-NN-front.jpg / page-NN-back.jpg, exactly as the PDF looks."""
    written = []
    document = pypdfium2.PdfDocument(str(pdf_path))
    try:
        for index in range(len(document)):
            image = document[index].render(scale=dpi / 72).to_pil().convert("RGB")
            path = folder / f"page-{index + 1:02d}-{'front' if index % 2 == 0 else 'back'}.jpg"
            image.save(path, "JPEG", quality=92, dpi=(dpi, dpi))
            written.append(path)
    finally:
        document.close()
    return written


def render(cards, config, picture_folder: Path, folder: Path, output_format: str,
           about: dict) -> dict:
    """Write a print run into folder: cards.pdf and/or JPG pages, and manifest.json."""
    folder.mkdir(parents=True, exist_ok=True)
    for old in [*folder.glob("page-*.jpg"), folder / "cards.pdf", folder / "manifest.json"]:
        old.unlink(missing_ok=True)
    pdf_path = folder / "cards.pdf"
    result = write_pdf(cards, config, picture_folder, pdf_path)
    result["folder"] = folder
    if output_format in ("jpg", "both"):
        result["jpgs"] = write_jpgs(pdf_path, folder, config.jpg_dpi)
    if output_format == "jpg":
        pdf_path.unlink()
    else:
        result["pdf"] = pdf_path
    manifest = {**about, "cards": [card["card_number"] for card in cards],
                "card_size_cm": [config.card_w_cm, config.card_h_cm], "page": config.page,
                "rows": config.rows, "cols": config.cols, "duplex": config.duplex,
                "picture_crop": config.picture_crop, "base_url": config.base_url}
    write_manifest(folder, manifest)
    return result


def write_manifest(folder: Path, manifest: dict) -> None:
    """manifest.json: what a print run holds (deck, source, card numbers, layout)."""
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    (folder / "manifest.json").write_text(text, encoding="utf-8")


def update_manifest(folder: Path, **changes) -> bool:
    """Change some values of a print run's manifest.json; False when there is none."""
    path = folder / "manifest.json"
    if not path.is_file():
        return False
    write_manifest(folder, {**json.loads(path.read_text(encoding="utf-8")), **changes})
    return True
