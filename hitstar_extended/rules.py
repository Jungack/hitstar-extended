"""The rules of the game: one A4 page in French or English, for a deck's draft or one of
its versions.

The deck's name is the game's name, in large letters at the top. The cards give what
the page says about this game: how many cards, which years, and a bar for each decade.
Nothing on the page gives a song away.
"""

from collections import Counter
from datetime import date
from pathlib import Path

from reportlab.lib.colors import Color
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

from .printing import draw_text, fit_text, load_fonts, text_width, unprintable

LANGUAGES = ("fr", "en")
WIN = 10  # cards in a timeline to win

TEXT = {
    "fr": {
        "kicker": "RÈGLES DU JEU",
        "tagline": "Écoutez la chanson, devinez son année et placez la carte au bon "
                   "endroit dans votre frise chronologique.",
        "cards": ("{n} carte", "{n} cartes"),
        "draft": "Brouillon",
        "version": "Version {label}",
        "months": ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
                   "septembre", "octobre", "novembre", "décembre"),
        "need": ("Il vous faut", [
            ("Les cartes, un téléphone avec Internet pour scanner les QR codes, une "
             "enceinte si possible, et au moins 2 joueurs ou 2 équipes.")]),
        "setup": ("Mise en place", [
            ("Mélangez les cartes et posez-les en pile, QR code vers le haut. Chaque joueur "
             "pioche une carte et la retourne : son année commence sa frise.")]),
        "turn": ("À votre tour", [
            ("<b>Piochez</b> la carte du dessus sans regarder son dos et <b>scannez</b> son "
             "QR code avec le téléphone."),
            ("<b>Écoutez</b> la chanson tous ensemble : la page n'affiche que le numéro de "
             "la carte."),
            ("<b>Placez</b> la carte dans votre frise, QR code visible : avant, entre ou après "
             "vos cartes, selon son année."),
            ("<b>Retournez-la</b> (ou touchez « Reveal » sur le téléphone) : l'année, "
             "l'artiste, le titre et une photo apparaissent."),
            ("<b>Bonne place</b> : elle reste dans votre frise, année visible. <b>Mauvaise "
             "place</b> : elle est défaussée. Au suivant !")]),
        "same_year": "<b>Même année</b> qu'une carte de votre frise ? Juste avant ou juste "
                     "après, c'est bon.",
        "win": ("Gagner", [
            f"Le premier joueur qui a <b>{WIN} cartes</b> dans sa frise gagne.",
            "Partie rapide : 5 cartes. Longue soirée : 15."]),
        "variants": ("Variantes", [
            ("<b>Expert</b> : nommez aussi l'artiste ou le titre, sinon la carte est "
             "défaussée."),
            "<b>Équipes</b> : une frise par équipe, qui discute avant de placer la carte.",
            ("<b>Tous ensemble</b> : une seule frise pour tout le monde. Combien de cartes "
             "avant trois erreurs ?")]),
        "decades": "Les chansons de ce jeu, par décennie",
        "decade": "{decade}",
        "footer": "Fait avec hitstar-extended",
    },
    "en": {
        "kicker": "HOW TO PLAY",
        "tagline": "Listen to the song, guess its year and put the card in the right place "
                   "in your timeline.",
        "cards": ("{n} card", "{n} cards"),
        "draft": "Draft",
        "version": "Version {label}",
        "months": ("January", "February", "March", "April", "May", "June", "July", "August",
                   "September", "October", "November", "December"),
        "need": ("You need", [
            ("The cards, a phone with internet to scan the QR codes, a speaker if you have "
             "one, and at least 2 players or 2 teams.")]),
        "setup": ("Setup", [
            ("Shuffle the cards into a pile, QR side up. Each player draws a card and turns "
             "it over: its year starts their timeline.")]),
        "turn": ("Your turn", [
            ("<b>Draw</b> the top card without looking at its back and <b>scan</b> its QR "
             "code with the phone."),
            "<b>Listen</b> to the song together: the page shows only the card's number.",
            ("<b>Place</b> the card in your timeline, QR side up: before, between or after "
             "your cards, by its year."),
            ("<b>Turn it over</b> (or tap Reveal on the phone): the year, artist, title and a "
             "photo appear."),
            ("<b>Right place</b>: it stays in your timeline, year side up. <b>Wrong "
             "place</b>: it is discarded. Next player!")]),
        "same_year": "<b>Same year</b> as a card in your timeline? Right before or right "
                     "after it both count.",
        "win": ("Winning", [
            f"The first player with <b>{WIN} cards</b> in their timeline wins.",
            "Quick game: 5 cards. Long night: 15."]),
        "variants": ("Variations", [
            "<b>Expert</b>: also name the artist or the title, or the card is discarded.",
            ("<b>Teams</b>: one timeline per team, which talks it over before placing the "
             "card."),
            ("<b>All together</b>: one timeline for everyone. How many cards before three "
             "mistakes?")]),
        "decades": "The songs in this game, by decade",
        "decade": "{decade}s",
        "footer": "Made with hitstar-extended",
    },
}

NBSP = "\u00a0"


def _typeset(value, french: bool):
    """Curly apostrophes; in French also a no-break space before : ; ! ? and inside « »,
    so that no line starts with one of them."""
    if isinstance(value, str):
        value = value.replace("'", "’")
        if french:
            for before, after in ((" :", NBSP + ":"), (" ;", NBSP + ";"), (" !", NBSP + "!"),
                                  (" ?", NBSP + "?"), ("« ", "«" + NBSP), (" »", NBSP + "»")):
                value = value.replace(before, after)
        return value
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], list):
        return value[0], [_typeset(item, french) for item in value[1]]
    return value


TEXT = {lang: {key: _typeset(value, lang == "fr") for key, value in words.items()}
        for lang, words in TEXT.items()}

# --- the look --------------------------------------------------------------------------

PAGE_W, PAGE_H = A4
MARGIN = 36.0
GAP = 12.0  # between boxes
PAD = 13.0  # inside a box
RADIUS = 11.0
BOTTOM = 40.0  # the lowest box ends here, above the footer
CHART = 135.0  # the decade chart's box is at least this high: the text shrinks for it
STEP = 7.5  # radius of the turn's step numbers
TIMELINE = 30.0  # the row of cards under "winning"

INK = Color(0.15, 0.13, 0.22)
MUTED = Color(0.42, 0.39, 0.50)
PAPER = Color(1.0, 0.965, 0.92)
WHITE = Color(1, 1, 1)
HEADER = (Color(0.20, 0.10, 0.36), Color(0.64, 0.15, 0.43), Color(0.96, 0.52, 0.20))

# Each box: its tint and its accent colour.
THEMES = {
    "need": (Color(0.85, 0.95, 0.91), Color(0.03, 0.45, 0.40)),
    "setup": (Color(0.87, 0.92, 0.99), Color(0.16, 0.34, 0.74)),
    "turn": (Color(1.0, 0.91, 0.82), Color(0.78, 0.33, 0.04)),
    "win": (Color(0.99, 0.88, 0.92), Color(0.62, 0.12, 0.39)),
    "variants": (Color(0.92, 0.89, 0.99), Color(0.39, 0.24, 0.70)),
    "decades": (Color(1.0, 1.0, 1.0), Color(0.20, 0.10, 0.36)),
}


def write(path: Path, lang: str, deck_name: str, years: list[int], version: dict | None,
          today: date) -> Path:
    """The rules for cards of these years as an A4 PDF; version None means the draft."""
    words = TEXT[lang]
    regular, bold = fonts = load_fonts()
    if regular != "Helvetica":  # <b> in the paragraphs needs the bold font as family
        registerFontFamily(regular, normal=regular, bold=bold, italic=regular,
                           boldItalic=bold)
    pdf = canvas.Canvas(str(path), pagesize=A4, invariant=True)
    pdf.setTitle(f"{deck_name} – {words['kicker'].capitalize()}")
    pdf.setFillColor(PAPER)
    pdf.rect(0, 0, PAGE_W, PAGE_H, stroke=0, fill=1)

    bottom = _header(pdf, deck_name, words, fonts)
    top = _chips(pdf, bottom, _facts(words, lang, years, version, today), fonts) - 16
    width = PAGE_W - 2 * MARGIN
    half = (width - GAP) / 2
    left, right = MARGIN, MARGIN + half + GAP
    rows = [([(left, half, "need", words["need"]), (right, half, "setup", words["setup"])],
             None),
            ([(left, width, "turn", words["turn"])], words["same_year"]),
            ([(left, half, "win", words["win"]), (right, half, "variants", words["variants"])],
             None)]
    size = 10.5
    while size > 8 and top - BOTTOM - CHART < sum(
            _row_height(boxes, fonts, size, note) + GAP for boxes, note in rows):
        size -= 0.25
    for boxes, note in rows:
        top = _row(pdf, top, boxes, fonts, size, note) - GAP
    _decades(pdf, top, years, words, fonts)

    pdf.setFillColor(MUTED)
    pdf.setFont(regular, 8)
    pdf.drawCentredString(PAGE_W / 2, 20, words["footer"])
    pdf.showPage()
    pdf.save()
    return path


def _facts(words, lang, years, version, today) -> list[str]:
    count = len(years)
    number = f"{count:,}".replace(",", NBSP if lang == "fr" else ",")
    first, last = min(years), max(years)
    if version is None:
        edition, day = words["draft"], today
    else:
        edition = (f"{version['name']} ({version['label']})" if version["name"]
                   else words["version"].format(label=version["label"]))
        day = date.fromisoformat(version["created_at"][:10])
    month = words["months"][day.month - 1]
    when = f"{'1er' if lang == 'fr' and day.day == 1 else day.day} {month} {day.year}"
    return [words["cards"][count > 1].format(n=number),
            f"{first} – {last}" if first != last else str(first),
            f"{edition} · {when}"]


def _header(pdf, deck_name, words, fonts) -> float:
    """The coloured band with the game's name; returns its lower edge."""
    regular, bold = fonts
    text_w = PAGE_W - 2 * MARGIN - 128  # the record takes the right side
    title, size = fit_text(deck_name, bold, 32, 17, text_w, 2)
    tagline, tag_size = fit_text(words["tagline"], regular, 11, 9, text_w, 3)
    height = 42 + 1.15 * size * len(title) + 7 + 1.4 * tag_size * len(tagline) + 26
    bottom = PAGE_H - height

    pdf.saveState()
    band = pdf.beginPath()
    band.rect(0, bottom, PAGE_W, height)
    pdf.clipPath(band, stroke=0, fill=0)
    pdf.linearGradient(0, bottom, PAGE_W, PAGE_H, HEADER, (0, 0.55, 1))
    if not unprintable("♪♫", regular):
        _notes(pdf, bottom, height, regular)
    _record(pdf, PAGE_W - MARGIN - 50, bottom + height / 2 + 2, min(70, height / 2 + 10))
    pdf.restoreState()

    y = PAGE_H - 38
    pdf.saveState()  # the letter spacing is for the kicker only
    kicker = pdf.beginText(MARGIN, y)
    kicker.setFont(bold, 10)
    kicker.setCharSpace(2.4)
    kicker.setFillColor(Color(1, 0.86, 0.72))
    kicker.textOut(words["kicker"])
    pdf.drawText(kicker)
    pdf.restoreState()
    y -= 4
    pdf.setFillColor(WHITE)
    for line in title:
        y -= 1.15 * size
        draw_text(pdf, MARGIN, y + 0.2 * size, line, bold, size)
    y -= 7
    pdf.setFillColor(Color(1, 0.92, 0.88))
    for line in tagline:
        y -= 1.4 * tag_size
        draw_text(pdf, MARGIN, y + 0.3 * tag_size, line, regular, tag_size)
    return bottom


def _notes(pdf, bottom, height, font) -> None:
    pdf.setFillColor(WHITE)
    pdf.setFillAlpha(0.13)
    for x, y, size, angle, note in ((0.56, 0.78, 30, 12, "♪"), (0.64, 0.30, 22, -10, "♫"),
                                    (0.47, 0.12, 16, 8, "♪"), (0.71, 0.86, 18, -14, "♫"),
                                    (0.95, 0.10, 20, 10, "♪")):
        pdf.saveState()
        pdf.translate(x * PAGE_W, bottom + y * height)
        pdf.rotate(angle)
        pdf.setFont(font, size)
        pdf.drawString(0, 0, note)
        pdf.restoreState()
    pdf.setFillAlpha(1)


def _record(pdf, x, y, r) -> None:
    """A vinyl record: grooves, a shine and an orange label."""
    pdf.setFillColor(Color(0.07, 0.05, 0.09))
    pdf.circle(x, y, r, stroke=0, fill=1)
    pdf.setStrokeColor(Color(0.30, 0.27, 0.34))
    pdf.setLineWidth(0.45)
    for groove in range(10):
        pdf.circle(x, y, r * (0.44 + 0.052 * groove), stroke=1, fill=0)
    pdf.setStrokeColor(WHITE)
    pdf.setStrokeAlpha(0.22)
    pdf.setLineWidth(r * 0.05)
    for start in (25, 205):
        pdf.arc(x - 0.8 * r, y - 0.8 * r, x + 0.8 * r, y + 0.8 * r, start, 38)
    pdf.setStrokeAlpha(1)
    pdf.setFillColor(HEADER[2])
    pdf.circle(x, y, 0.34 * r, stroke=0, fill=1)
    pdf.setFillColor(HEADER[1])
    pdf.circle(x, y, 0.22 * r, stroke=0, fill=1)
    pdf.setFillColor(PAPER)
    pdf.circle(x, y, 0.05 * r, stroke=0, fill=1)


def _chips(pdf, centre, texts, fonts) -> float:
    """The game's facts in white pills across the header's lower edge; returns their
    lower edge."""
    bold = fonts[1]
    height, pad, dot, gap, size = 26, 12, 10, 10, 10.5
    room = PAGE_W - 2 * MARGIN

    def widths(size):
        return [text_width(text, bold, size) + 2 * pad + dot for text in texts]

    while sum(widths(size)) + gap * (len(texts) - 1) > room and size > 7.5:
        size -= 0.25
    if sum(widths(size)) + gap * (len(texts) - 1) > room:  # a very long version name
        others = sum(widths(size)[:-1]) + gap * (len(texts) - 1) + 2 * pad + dot
        texts = texts[:-1] + fit_text(texts[-1], bold, size, size, room - others, 1)[0]
    x = (PAGE_W - sum(widths(size)) - gap * (len(texts) - 1)) / 2
    colours = (THEMES["turn"][1], THEMES["setup"][1], THEMES["win"][1])
    for text, width, colour in zip(texts, widths(size), colours, strict=True):
        pdf.setFillColor(HEADER[0])
        pdf.setFillAlpha(0.18)
        pdf.roundRect(x + 0.8, centre - height / 2 - 1.8, width, height, height / 2,
                      stroke=0, fill=1)
        pdf.setFillAlpha(1)
        pdf.setFillColor(WHITE)
        pdf.roundRect(x, centre - height / 2, width, height, height / 2, stroke=0, fill=1)
        pdf.setFillColor(colour)
        pdf.circle(x + pad + 3.5, centre, 3.5, stroke=0, fill=1)
        pdf.setFillColor(INK)
        draw_text(pdf, x + pad + dot, centre - 0.36 * size, text, bold, size)
        x += width + gap
    return centre - height / 2


def _style(fonts, colour=INK, size=10.0) -> ParagraphStyle:
    return ParagraphStyle("rules", fontName=fonts[0], fontSize=size, leading=size * 1.36,
                          textColor=colour)


def _box_parts(width, theme, content, fonts, size, note=None):
    """The paragraphs of a box and the height it needs; the turn's steps are numbered."""
    title, texts = content
    indent = 25 if theme == "turn" else 0
    parts = []
    for text in texts:
        paragraph = Paragraph(text, _style(fonts, size=size))
        parts.append((paragraph, paragraph.wrap(width - 2 * PAD - indent, PAGE_H)[1], indent))
    if note:
        paragraph = Paragraph(note, _style(fonts, THEMES[theme][1], size))
        parts.append((paragraph, paragraph.wrap(width - 2 * PAD, PAGE_H)[1], 0))
    height = PAD + 24 + sum(h for _, h, _ in parts) + _spacing(theme) * (len(parts) - 1) + PAD
    if theme == "win":
        height += TIMELINE
    return title, parts, height


def _spacing(theme) -> float:
    return 7.5 if theme == "turn" else 6


def _row_height(boxes, fonts, size, note=None) -> float:
    return max(_box_parts(width, theme, content, fonts, size, note)[2]
               for _, width, theme, content in boxes)


def _row(pdf, top, boxes, fonts, size, note=None) -> float:
    """Boxes side by side, as high as the highest; returns their lower edge."""
    laid = [(x, width, theme, *_box_parts(width, theme, content, fonts, size, note))
            for x, width, theme, content in boxes]
    height = max(box[-1] for box in laid)
    for x, width, theme, title, parts, _ in laid:
        tint, accent = THEMES[theme]
        pdf.setFillColor(tint)
        pdf.roundRect(x, top - height, width, height, RADIUS, stroke=0, fill=1)
        pdf.setFillColor(accent)
        draw_text(pdf, x + PAD, top - PAD - 12.5, title, fonts[1], 13)
        pdf.roundRect(x + PAD, top - PAD - 20, 28, 2.6, 1.3, stroke=0, fill=1)
        y = top - PAD - 24
        for number, (paragraph, h, indent) in enumerate(parts, 1):
            if indent:  # the step's number, beside its first line
                middle = y - 0.62 * size
                pdf.setFillColor(accent)
                pdf.circle(x + PAD + STEP, middle, STEP, stroke=0, fill=1)
                pdf.setFillColor(WHITE)
                pdf.setFont(fonts[1], 8.5)
                pdf.drawCentredString(x + PAD + STEP, middle - 3, str(number))
            paragraph.drawOn(pdf, x + PAD + indent, y - h)
            y -= h + _spacing(theme)
        if theme == "win":
            _timeline(pdf, x + PAD, top - height + PAD, width - 2 * PAD, fonts)
    return top - height


def _timeline(pdf, x, y, width, fonts) -> None:
    """The cards of a winning timeline, the last one with a star."""
    gap = 4.5
    card = min(17.0, (width - (WIN - 1) * gap) / WIN)
    for index in range(WIN):
        left = x + index * (card + gap)
        pdf.setFillColor(_blend(index / (WIN - 1)))
        pdf.roundRect(left, y, card, TIMELINE - 6, 2.5, stroke=0, fill=1)
    if not unprintable("★", fonts[1]):
        pdf.setFillColor(WHITE)
        pdf.setFont(fonts[1], 10)
        pdf.drawCentredString(x + (WIN - 1) * (card + gap) + card / 2, y + 8.5, "★")


def _decades(pdf, top, years, words, fonts) -> None:
    """A box with a bar per decade, from the oldest song's decade to the newest's."""
    regular, bold = fonts
    counts = Counter(year // 10 * 10 for year in years)
    decades = list(range(min(counts), max(counts) + 10, 10))
    width = PAGE_W - 2 * MARGIN
    bottom = BOTTOM
    tint, accent = THEMES["decades"]
    pdf.setFillColor(tint)
    pdf.roundRect(MARGIN, bottom, width, top - bottom, RADIUS, stroke=0, fill=1)
    pdf.setFillColor(accent)
    draw_text(pdf, MARGIN + PAD, top - PAD - 12.5, words["decades"], bold, 13)
    pdf.roundRect(MARGIN + PAD, top - PAD - 20, 28, 2.6, 1.3, stroke=0, fill=1)

    base = bottom + PAD + 14  # the decades' names go below the bars
    tallest = max(20, top - PAD - 24 - 16 - base)  # room for the counts above the bars
    slot = (width - 2 * PAD) / len(decades)
    bar = min(44, slot * 0.64)
    most = max(counts.values())
    for index, decade in enumerate(decades):
        centre = MARGIN + PAD + slot * (index + 0.5)
        count = counts.get(decade, 0)
        height = max(2.5, tallest * count / most) if count else 0
        if height:
            pdf.setFillColor(_blend(index / max(1, len(decades) - 1)))
            pdf.roundRect(centre - bar / 2, base, bar, height, min(5, bar / 4, height / 2),
                          stroke=0, fill=1)
        pdf.setFillColor(INK)
        pdf.setFont(bold, 9)
        pdf.drawCentredString(centre, base + height + 4, str(count))
        pdf.setFillColor(MUTED)
        pdf.setFont(regular, 8.5 if slot > 34 else 7)
        pdf.drawCentredString(centre, base - 12, words["decade"].format(decade=decade))


def _blend(share: float) -> Color:
    """A colour along the header's gradient: 0 its left end, 1 its right end."""
    first, last = (HEADER[0], HEADER[1]) if share <= 0.5 else (HEADER[1], HEADER[2])
    share = share * 2 if share <= 0.5 else share * 2 - 1
    return Color(*(a + (b - a) * share for a, b in zip(first.rgb(), last.rgb(), strict=True)))
