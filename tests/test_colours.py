"""The colours of a back, taken from its picture."""

import pytest
from PIL import Image

from hitstar_extended import colours


def luminance(rgb) -> float:
    r, g, b = (colours._linear(channel) for channel in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(one, other) -> float:
    """The WCAG contrast ratio: 4.5 is enough for small text, 7 is very good."""
    high, low = sorted((luminance(one), luminance(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def picture(*stripes, size=(300, 200)) -> Image.Image:
    """Stripes of (colour, share of the picture)."""
    image = Image.new("RGB", size)
    top = 0
    for colour, share in stripes:
        height = round(share * size[1])
        image.paste(colour, (0, top, size[0], top + height))
        top += height
    return image


@pytest.mark.parametrize("lightness, chroma, hue", [
    (0.3, 0.05, 30), (0.85, 0.1, 200), (0.6, 0.0, 0), (0.5, 0.12, 145)])
def test_oklch_and_back(lightness, chroma, hue):
    back = colours.oklch(colours.srgb(lightness, chroma, hue))
    assert back[:2] == pytest.approx((lightness, chroma), abs=1e-6)
    if chroma:
        assert back[2] == pytest.approx(hue, abs=1e-4)


def test_colours_beyond_srgb_lose_chroma_not_lightness():
    rgb = colours.srgb(0.3, 0.4, 140)  # no green on screen is that colourful this dark
    lightness, chroma, hue = colours.oklch(rgb)
    assert all(0 <= channel <= 1 for channel in rgb)
    assert lightness == pytest.approx(0.3, abs=1e-4) and 0.05 < chroma < 0.4
    assert hue == pytest.approx(140, abs=0.5)


def test_the_main_colour_covers_most_of_the_picture():
    sea = picture(((40, 110, 190), 0.6), ((210, 210, 205), 0.3), ((230, 20, 30), 0.1))
    chroma, hue = colours.main_colour(sea)
    assert 230 <= hue <= 270 and chroma > 0.1  # blue, not the small red spot
    panel = colours.of_picture(sea).panel
    assert panel[2] > panel[0] + 0.1


def test_black_and_white_gives_grey_and_sepia_warm_brown():
    panel = colours.of_picture(picture(((30, 30, 30), 0.5), ((220, 220, 220), 0.5))).panel
    assert max(panel) - min(panel) < 0.01
    sepia = picture(((112, 74, 40), 0.4), ((205, 180, 140), 0.6))
    chroma, hue = colours.main_colour(sepia)
    assert 40 <= hue <= 90 and chroma < 0.1
    panel = colours.of_picture(sepia).panel
    assert panel[0] > panel[2] + 0.03


@pytest.mark.parametrize("chroma", [0.0, 0.05, 0.3])
def test_the_text_stands_out_on_every_colour(chroma):
    for hue in range(0, 360, 5):
        palette = colours.palette(chroma, hue)
        assert contrast(palette.artist, palette.panel) >= 7, hue
        assert contrast(palette.title, palette.panel) >= 7, hue
        assert contrast(palette.year, palette.panel) >= 4.5, hue
        assert contrast(palette.label, palette.panel) >= 4.5, hue
