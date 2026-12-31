import pypdfium2
import pytest
from PIL import Image

from hitstar_extended import colours, printing
from hitstar_extended.settings import Settings
from tests.helpers import PICTURES

MM = printing.MM

LONG_TITLE = ("The Unreasonably Long Title of a Song That Never Seems to End "
              "(Extended Radio Edit)")


def make_press(tmp_path, **settings) -> printing.Press:
    return printing.Press(Settings(**settings).validate(), "https://cards.home.arpa",
                          tmp_path / "cache")


def photo(name):
    return str(PICTURES / name) if name else None


def fake_cards(count, picture="2000/DSC00042.jpg", **fields):
    cards = []
    for number in range(1, count + 1):
        card = {"card_number": number, "token": f"token-{number:04d}-abcdefghijkl",
                "year": 2000, "artist": f"Artist {number}", "title": f"Title {number}",
                "photo": photo(picture)}
        card.update(fields)
        cards.append(card)
    return cards


def write(tmp_path, cards, press=None, name="cards.pdf"):
    press = press or make_press(tmp_path)
    path = tmp_path / name
    result = printing.write_pdf(cards, press, path)
    return path, result


def pages(path, dpi=100, mode="L"):
    document = pypdfium2.PdfDocument(str(path))
    try:
        return [document[i].render(scale=dpi / 72).to_pil().convert(mode)
                for i in range(len(document))]
    finally:
        document.close()


def texts(path) -> list[str]:
    document = pypdfium2.PdfDocument(str(path))
    try:
        return [document[i].get_textpage().get_text_range() for i in range(len(document))]
    finally:
        document.close()


def page_size_mm(path, index=0):
    document = pypdfium2.PdfDocument(str(path))
    try:
        width, height = document[index].get_size()
    finally:
        document.close()
    return round(width / printing.MM, 2), round(height / printing.MM, 2)


def ink_box(image, threshold=250):
    """Bounding box of everything that isn't white."""
    return image.point(lambda v: 255 if v < threshold else 0).getbbox()


# --- layout ----------------------------------------------------------------------------

def test_slots_follow_margins_and_spacing(tmp_path):
    assert printing.slots(Settings()) == [(10, 10), (100, 10), (10, 70), (100, 70),
                                      (10, 130), (100, 130)]


@pytest.mark.parametrize("page, duplex, expected", [
    ("A4", "long-edge", (115.0, 10.0)),       # portrait, turned like a book: left-right
    ("A4", "short-edge", (10.0, 232.0)),      # portrait, turned like a calendar: top-bottom
    ("grid", "long-edge", (0.0, 110.0)),      # landscape 170 x 165: long edge is the top
    ("grid", "short-edge", (85.0, 0.0)),
    ("A4", "none", (10.0, 10.0)),
])
def test_back_lands_behind_its_front(tmp_path, page, duplex, expected):
    settings = {"page": page, "duplex": duplex}
    if page == "grid":
        settings.update(margin_mm=0, spacing_mm=0)
    layout = Settings(**settings)
    x, y = printing.slots(layout)[0]
    assert printing.back_position(x, y, layout) == pytest.approx(expected)


@pytest.mark.parametrize("page, back_corner", [("A4", "top right"), ("grid", "bottom left")])
def test_rendered_back_is_where_the_flip_puts_it(tmp_path, page, back_corner):
    settings = {"page": page} if page == "A4" else {"page": "grid", "margin_mm": 0,
                                                    "spacing_mm": 0}
    path, _ = write(tmp_path, fake_cards(1), make_press(tmp_path, **settings))
    front, back = pages(path)
    left, top, _, _ = ink_box(back)
    width, height = back.size
    corner = ("top" if top < height / 3 else "bottom") + " " + \
             ("left" if left < width / 3 else "right")
    assert corner == back_corner
    assert ink_box(front)[0] < width / 3 and ink_box(front)[1] < height / 3  # front top left


def test_pages_and_cards_have_the_exact_size(tmp_path):
    press = make_press(tmp_path, page="grid", margin_mm=0, spacing_mm=0)
    path, result = write(tmp_path, fake_cards(7), press)
    assert result["pages"] == 4
    assert page_size_mm(path) == (170.0, 165.0)
    a4, _ = write(tmp_path, fake_cards(1), name="a4.pdf")
    assert page_size_mm(a4) == (210.0, 297.0)
    front = pages(a4, dpi=508)[0]  # 20 pixels per millimetre
    # The cut line's centre, measured across the card 5 mm from its left edge and
    # across its middle: from line to line it is 85 x 55 mm.
    across = [front.getpixel((x, 20 * 37)) for x in range(front.width)]
    down = [front.getpixel((20 * 15, y)) for y in range(front.height)]
    left, right = line_centres(across)
    top, bottom = line_centres(down)
    assert (left / 20, top / 20) == pytest.approx((10, 10), abs=0.05)
    assert ((right - left) / 20, (bottom - top) / 20) == pytest.approx((85, 55), abs=0.05)


def line_centres(pixels):
    """Centres of the first and the last dark line in a row of pixels."""
    dark = [i for i, value in enumerate(pixels) if value < 245]
    runs, start = [], dark[0]
    for a, b in zip(dark, dark[1:] + [None], strict=True):
        if b != a + 1:
            weights = [(255 - pixels[i], i) for i in range(start, a + 1)]
            runs.append(sum(w * i for w, i in weights) / sum(w for w, _ in weights) + 0.5)
            start = b
    return runs[0], runs[-1]


SIZES = [(8.5, 5.5), (7.5, 5), (5.5, 8.5), (5, 7.5), (6.3, 8.8), (12, 7), (6, 6)]
SHAPES = ["2000/DSC00042.jpg", "2000/IMG_2041.jpg", "2000/Screenshot 2000-07-14.png",
          "2000/PARTY.JPG"]  # 4:3, upright by EXIF 3:4, 16:9 and square


@pytest.mark.parametrize("w, h", SIZES)
def test_every_card_size_has_room_for_the_answer(tmp_path, w, h):
    press = make_press(tmp_path, card_w_cm=w, card_h_cm=h, rows=2, cols=2, page="grid")
    cards = fake_cards(4, title=LONG_TITLE)
    for card, picture in zip(cards, SHAPES, strict=True):
        card["photo"] = photo(picture)
    path, result = write(tmp_path, cards, press)
    assert result["warnings"] == []
    assert "…" not in texts(path)[1]
    # The text never covers a picture.
    document = pypdfium2.PdfDocument(str(path))
    try:
        page = document[1]
        text = page.get_textpage()
        letters = [text.get_charbox(i) for i in range(text.count_chars())
                   if not text.get_text_range(i, 1).isspace()]
        images = [obj.get_bounds() for obj in page.get_objects()
                  if isinstance(obj, pypdfium2.PdfImage)]
    finally:
        document.close()
    assert len(images) == 4 and letters
    for left, bottom, right, top in letters:
        for x0, y0, x1, y1 in images:
            assert right <= x0 + 0.01 or left >= x1 - 0.01 or top <= y0 + 0.01 or \
                bottom >= y1 - 0.01


@pytest.mark.parametrize("w, h", SIZES)
@pytest.mark.parametrize("ratio", [16 / 9, 4 / 3, 1, 3 / 4, 9 / 16])
def test_the_picture_sits_in_a_mat_undistorted(w, h, ratio):
    w, h = w * 10 * MM, h * 10 * MM
    size = (round(1200 * ratio), 1200)
    ratio = size[0] / size[1]
    layout = printing.back_layout(w, h, size)
    x, y, width, height = layout.picture
    mat = layout.mat
    assert mat == pytest.approx(0.04 * min(w, h))
    if layout.side == "left":  # the mat above, right and below; the panel at the left
        assert (y, x + width, y + height) == pytest.approx((mat, w - mat, h - mat))
        assert layout.panel == pytest.approx((0, 0, x, h))
    else:
        assert (x, x + width, y + height) == pytest.approx((mat, w - mat, h - mat))
        assert layout.panel == pytest.approx((0, 0, w, y))
    left, top, right, bottom = layout.crop
    assert (right - left) * ratio / (bottom - top) == pytest.approx(width / height)


def test_wide_pictures_go_above_the_answer_and_tall_ones_beside_it():
    w, h = 75 * MM, 50 * MM
    assert printing.back_layout(w, h, (1920, 1080)).side == "bottom"
    assert printing.back_layout(w, h, (3000, 4000)).side == "left"


# --- what is printed ------------------------------------------------------------------

def test_fronts_show_only_number_and_code_backs_the_answer(tmp_path):
    cards = fake_cards(2, artist="Grauwerk", title="Stille Straßen", year=1994, picture=None)
    path, _ = write(tmp_path, cards)
    front, back = texts(path)
    labels = [printing.card_label(card) for card in cards]
    assert labels[0] == f"No. 1 · {printing.card_code(cards[0]['token'])}"
    assert front.split() == " ".join(labels).split()
    for word in ("1994", "Grauwerk", "Stille Straßen", *labels):
        assert word in back


def test_card_codes_tell_cards_apart():
    codes = [printing.card_code(f"token-{i}") for i in range(200)]
    assert all(len(code) == 3 and set(code) <= set(printing.CODE_LETTERS) for code in codes)
    assert len(set(codes)) >= 198  # 32,768 codes: two cards rarely share one
    assert printing.card_code("token-7") == codes[7]


def test_backs_take_the_colour_of_their_picture_and_fronts_stay_alike(tmp_path):
    folder = tmp_path / "pictures"
    (folder / "2000").mkdir(parents=True)
    Image.new("RGB", (1200, 900), (40, 90, 200)).save(folder / "2000" / "blue.jpg")
    Image.new("RGB", (1200, 900), (200, 40, 40)).save(folder / "2000" / "red.jpg")
    press = make_press(tmp_path, page="grid", rows=1, cols=2, margin_mm=0, spacing_mm=0,
                       duplex="none", corner_radius_mm=0)
    cards = fake_cards(2)
    cards[0]["photo"], cards[1]["photo"] = str(folder / "2000/blue.jpg"), \
        str(folder / "2000/red.jpg")
    printing.write_pdf(cards, press, tmp_path / "colours.pdf")
    front, back = pages(tmp_path / "colours.pdf", mode="RGB")
    middle = round(27.5 / 25.4 * 100)
    blue, red = (back.getpixel((round(x / 25.4 * 100), middle)) for x in (1, 86))  # the mats
    assert blue[2] > blue[0] + 30 and red[0] > red[2] + 30
    plain = [dict(card, photo=None) for card in cards]
    printing.write_pdf(plain, press, tmp_path / "plain.pdf")
    assert front.tobytes() == pages(tmp_path / "plain.pdf", mode="RGB")[0].tobytes()


def test_small_pictures_are_reported(tmp_path):
    folder = tmp_path / "pictures"
    (folder / "2000").mkdir(parents=True)
    Image.new("RGB", (240, 180), "gray").save(folder / "2000" / "tiny.jpg")
    cards = fake_cards(1, photo=str(folder / "2000/tiny.jpg"))
    result = printing.write_pdf(cards, make_press(tmp_path), tmp_path / "cards.pdf")
    assert len(result["warnings"]) == 1
    assert result["warnings"][0].startswith(f"card 1: photo {folder}/2000/tiny.jpg has only ")
    assert result["warnings"][0].endswith(" dpi on this card and may print blurry")


def test_long_titles_fit_and_impossible_ones_are_cut(tmp_path):
    font, _ = printing.load_fonts()
    lines, size = printing.fit_text(LONG_TITLE, font, 9, 6, 221, 3)
    assert len(lines) <= 3 and size == 9 and "".join(lines).replace(" ", "") == \
        LONG_TITLE.replace(" ", "")
    endless = "La " * 200
    lines, size = printing.fit_text(endless, font, 9, 6, 221, 3)
    assert len(lines) == 3 and size == 6 and lines[-1].endswith("…")
    word = "Supercalifragilistic" * 6
    lines, _ = printing.fit_text(word, font, 9, 6, 100, 3)
    assert all(printing.text_width(line, font, 6) <= 100 for line in lines)


def test_words_shrink_rather_than_break():
    _, bold = printing.load_fonts()
    width = printing.text_width("Boulevard", bold, 8)  # fits at 8 points, not at 10
    lines, size = printing.fit_text("Boulevard Binaire", bold, 10, 6, width, 3)
    assert lines == ["Boulevard", "Binaire"] and size == pytest.approx(8)


def test_chinese_and_japanese_print_with_the_fallback_font(tmp_path):
    if "DroidSansFallbackFull" not in printing._fallback_fonts():
        pytest.skip("the fonts-droid-fallback font is not installed")
    cards = fake_cards(1, artist="宇多田ヒカル", title="First Love（初恋）· 東京の夜", picture=None)
    path, result = write(tmp_path, cards)
    assert result["warnings"] == []
    back = texts(path)[1]
    for word in ("宇多田ヒカル", "First Love（初恋）", "東京の夜"):
        assert word in back


def test_letters_no_installed_font_has_are_reported(tmp_path):
    path, result = write(tmp_path, fake_cards(1, title="Hieroglyph 𓂀𓂀 song", picture=None))
    assert result["warnings"] == ["card 1: no installed font has 𓂀 (see README, Printing)"]
    assert "Hieroglyph" in texts(path)[1]


def test_qr_code_holds_the_card_url(tmp_path):
    press = make_press(tmp_path)
    card = fake_cards(1)[0]
    path, _ = write(tmp_path, [card], press)
    front = pages(path, dpi=600)[0]
    modules = printing._qr_modules(printing.card_url(press.base_url, card["token"]), "M")
    left, top, right, bottom = front.point(lambda v: 255 if v < 40 else 0).getbbox()
    size = (right - left) / len(modules)
    assert (bottom - top) / len(modules) == pytest.approx(size, rel=0.01)
    for row, cells in enumerate(modules):
        for col, dark in enumerate(cells):
            pixel = front.getpixel((int(left + (col + 0.5) * size), int(top + (row + 0.5) * size)))
            assert (pixel < 128) == dark, (row, col)
    assert size / 600 * 25.4 > 0.8  # modules of almost 1 mm scan easily


def test_back_text_is_opaque(tmp_path):
    """The answer's text prints at full strength (Qwen's was see-through)."""
    press = make_press(tmp_path, corner_radius_mm=0)
    path, _ = write(tmp_path, fake_cards(1, picture=None), press)
    back = pages(path, dpi=300, mode="RGB")[1]
    x, y = printing.back_position(10, 10, press.settings)
    card = back.crop(tuple(round(v / 25.4 * 300) for v in (x + 1, y + 1, x + 84, y + 54)))
    brightest = max((colour for _, colour in card.getcolors(1 << 24)), key=sum)
    artist = tuple(round(channel * 255) for channel in colours.DEFAULT.artist)
    assert brightest == pytest.approx(artist, abs=2)


def test_pictures_are_embedded_at_print_resolution(tmp_path):
    """A 4000 x 3000 photo goes into the PDF at 300 dpi."""
    path, _ = write(tmp_path, fake_cards(1, picture="2000/DSC00042.jpg"))
    document = pypdfium2.PdfDocument(str(path))
    try:
        sizes = [obj.get_px_size() for obj in document[1].get_objects()
                 if isinstance(obj, pypdfium2.PdfImage)]
    finally:
        document.close()
    width, height = printing.back_layout(85 * MM, 55 * MM, (4000, 3000)).picture[2:]
    assert sizes == [(round(width / 72 * 300), round(height / 72 * 300))]


def test_missing_picture_prints_without_picture_and_warns(tmp_path):
    path, result = write(tmp_path, fake_cards(1, picture="2000/gone.jpg"))
    assert result["warnings"] == [(f"card 1: photo {PICTURES}/2000/gone.jpg not found, "
                                   f"printed without photo")]
    assert "2000" in texts(path)[1]


def test_render_writes_pdf_jpgs_and_manifest(tmp_path):
    folder = tmp_path / "out"
    (folder).mkdir()
    (folder / "page-09-back.jpg").write_bytes(b"old")  # from an earlier, longer run
    result = printing.render(fake_cards(7), make_press(tmp_path, jpg_dpi=100), folder,
                             {"deck": "d"})
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["cards.pdf", "manifest.json", "page-01-front.jpg", "page-02-back.jpg",
                     "page-03-front.jpg", "page-04-back.jpg"]
    with Image.open(result["jpgs"][0]) as jpg:
        assert jpg.size == pytest.approx((210 / 25.4 * 100, 297 / 25.4 * 100), abs=1)
    printing.render(fake_cards(1), make_press(tmp_path, jpg_dpi=100, output_format="jpg"),
                    folder, {"deck": "d"})
    assert sorted(p.name for p in folder.iterdir()) == \
        ["manifest.json", "page-01-front.jpg", "page-02-back.jpg"]


def test_same_cards_give_the_same_pdf(tmp_path):
    """Reprints are identical, byte for byte."""
    first, _ = write(tmp_path, fake_cards(3), name="a.pdf")
    second, _ = write(tmp_path, fake_cards(3), name="b.pdf")
    assert first.read_bytes() == second.read_bytes()


def test_square_corners(tmp_path):
    path, _ = write(tmp_path, fake_cards(1), make_press(tmp_path, corner_radius_mm=0))
    corner = [pages(path, dpi=254)[0].getpixel((100 + dx, 100 + dy))
              for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    assert min(corner) < 200  # the cut line has a corner at 10 mm, 10 mm
    rounded, _ = write(tmp_path, fake_cards(1), name="rounded.pdf")
    assert min(pages(rounded, dpi=254)[0].getpixel((100 + dx, 100 + dy))
               for dx in (-1, 0, 1) for dy in (-1, 0, 1)) > 250
