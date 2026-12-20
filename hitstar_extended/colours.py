"""Colours of a card's back, taken from its picture.

The back takes a deep shade of the picture's main colour, and the year a light
tint of it: each back goes with its picture, and cards printed edge to edge stand
apart. The main colour is the hue that covers most of the picture, colourful parts
counting more than greyish ones, the way a phone takes its colours from the
wallpaper or a music player from the album cover. Every colour has a fixed
lightness, so the text stands out the same on every card: a black-and-white photo
gives grey, a sepia print warm brown. Fronts don't use any of this; they look the
same on every card.

Colours are mixed in Oklab (bottosson.github.io/posts/oklab), where one lightness
looks equally light in every hue.
"""

import math
from dataclasses import dataclass

from PIL import Image

# Each colour's lightness (0 black, 1 white) and the most chroma it takes on.
TONES = {"panel": (0.30, 0.09), "year": (0.85, 0.11), "artist": (0.97, 0.015),
         "title": (0.87, 0.03), "label": (0.70, 0.04)}
SAMPLE = 64  # the picture is looked at this small, in pixels
COLOURFUL = 0.1  # chroma from which a colour counts in full
SAME_HUE = 30  # degrees within which hues add up


# --- Oklab -----------------------------------------------------------------------------

def _linear(channel: float) -> float:
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def _gamma(value: float) -> float:
    return 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


def oklch(rgb) -> tuple[float, float, float]:
    """Lightness, chroma and hue (degrees) of an sRGB colour, channels 0 to 1."""
    r, g, b = (_linear(channel) for channel in rgb)
    l_, m, s = (math.copysign(abs(v) ** (1 / 3), v) for v in (
        0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b,
        0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b,
        0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b))
    lightness = 0.2104542553 * l_ + 0.7936177850 * m - 0.0040720468 * s
    a = 1.9779984951 * l_ - 2.4285922050 * m + 0.4505937099 * s
    b_ = 0.0259040371 * l_ + 0.7827717662 * m - 0.8086757660 * s
    return lightness, math.hypot(a, b_), math.degrees(math.atan2(b_, a)) % 360


def _linear_rgb(lightness: float, chroma: float, hue: float) -> tuple:
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    l_ = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (4.0767416621 * l_ - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l_ + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l_ - 0.7034186147 * m + 1.7076147010 * s)


def srgb(lightness: float, chroma: float, hue: float) -> tuple[float, float, float]:
    """The sRGB colour of this lightness and hue, with as much of the chroma as sRGB has."""
    def inside(c):
        return all(-1e-9 <= v <= 1 + 1e-9 for v in _linear_rgb(lightness, c, hue))

    if not inside(chroma):
        low, high = 0.0, chroma
        for _ in range(30):
            low, high = ((low + high) / 2, high) if inside((low + high) / 2) \
                else (low, (low + high) / 2)
        chroma = low
    return tuple(_gamma(min(1.0, max(0.0, v))) for v in _linear_rgb(lightness, chroma, hue))


# --- the palette -----------------------------------------------------------------------

@dataclass(frozen=True)
class Palette:
    """sRGB colours, channels 0 to 1."""
    panel: tuple  # the panel and the mat round the picture
    year: tuple
    artist: tuple
    title: tuple
    label: tuple  # number and code


def palette(chroma: float, hue: float) -> Palette:
    """The back's colours for a main colour of this chroma and hue (degrees)."""
    return Palette(**{name: srgb(lightness, min(chroma, most), hue)
                      for name, (lightness, most) in TONES.items()})


DEFAULT = palette(0.05, 285)  # a back without picture: indigo


def of_picture(image: Image.Image) -> Palette:
    return palette(*main_colour(image))


def main_colour(image: Image.Image) -> tuple[float, float]:
    """Chroma and hue of the picture's main colour."""
    small = image.convert("RGB")
    small.thumbnail((SAMPLE, SAMPLE))
    quantized = small.quantize(colors=32, method=Image.Quantize.MEDIANCUT)
    rgb = quantized.getpalette()
    total = small.width * small.height
    colours = []
    for count, index in quantized.getcolors():
        _, chroma, hue = oklch([v / 255 for v in rgb[3 * index:3 * index + 3]])
        colours.append((count / total, chroma, hue))

    def score(colour):
        """How much of the picture has about this hue, colourful parts counting more;
        of similar hues, the more colourful one stands for them."""
        _, chroma, hue = colour
        around = sum(share * min(1.0, c / COLOURFUL) for share, c, h in colours
                     if abs((h - hue + 180) % 360 - 180) <= SAME_HUE)
        return around * (0.6 + 0.4 * min(1.0, chroma / (1.5 * COLOURFUL)))

    _, chroma, hue = max(colours, key=score)
    return chroma, hue
