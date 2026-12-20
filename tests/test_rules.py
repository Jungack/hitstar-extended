import re
from datetime import date

import pypdfium2
import pytest

from hitstar_extended import rules

V1 = {"label": "v1", "name": None, "created_at": "2026-12-01T16:14:56+00:00"}
NAMED = {"label": "v2", "name": "Noël 2026", "created_at": "2027-01-17T09:00:00+00:00"}
TODAY = date(2026, 12, 18)


def page_text(path) -> str:
    document = pypdfium2.PdfDocument(str(path))
    try:
        assert len(document) == 1
        assert [round(side) for side in document[0].get_size()] == [595, 842]  # A4
        return " ".join(document[0].get_textpage().get_text_range().split())
    finally:
        document.close()


def test_the_facts_say_how_many_cards_which_years_and_which_version():
    fr, en = rules.TEXT["fr"], rules.TEXT["en"]
    assert rules._facts(fr, "fr", [1999], V1, TODAY) == \
        ["1 carte", "1999", "Version v1 · 1er décembre 2026"]
    assert rules._facts(en, "en", [1990, 1935, 1999], NAMED, TODAY) == \
        ["3 cards", "1935 – 1999", "Noël 2026 (v2) · 17 January 2027"]
    assert rules._facts(fr, "fr", [2000] * 1234, None, TODAY) == \
        ["1\u00a0234 cartes", "2000", "Brouillon · 18 décembre 2026"]
    assert rules._facts(en, "en", [2000] * 1234, None, TODAY)[0] == "1,234 cards"


@pytest.mark.parametrize("lang", rules.LANGUAGES)
def test_a_long_name_and_many_decades_still_fit_one_page(tmp_path, lang):
    name = "Les plus grands tubes de la famille, des grands-parents aux petits-enfants"
    path = rules.write(tmp_path / "rules.pdf", lang, name, list(range(1900, 2027)), NAMED, TODAY)
    text = page_text(path)
    assert "Les plus grands tubes" in text and "petits-enfants" in text
    assert "127 cart" in text or "127 cards" in text
    for decade in range(1900, 2030, 10):
        assert str(decade) in text


def test_the_rules_name_the_game_and_count_the_decades(tmp_path):
    """The page gets only the years of the cards, so it can't give a song away."""
    years = [1935, 1960, 1961, 1999]
    text = page_text(rules.write(tmp_path / "fr.pdf", "fr", "Les tubes de la famille Dupont",
                                 years, V1, TODAY))
    assert "Les tubes de la famille Dupont" in text
    assert "4 cartes" in text and "1935 – 1999" in text and "10 cartes" in text
    counts = re.findall(r"\b([0-9]) (19[3-9]0)\b", text)  # each decade's count, then its name
    assert ("1", "1930") in counts and ("2", "1960") in counts and ("0", "1970") in counts


def test_french_never_starts_a_line_with_punctuation():
    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], list):
            yield value[0]
            yield from value[1]

    french = [text for value in rules.TEXT["fr"].values() for text in strings(value)]
    assert french and all(" :" not in text and " ?" not in text and " !" not in text
                          and "« " not in text and " »" not in text and "'" not in text
                          for text in french)
    assert "\u00a0:" in rules.TEXT["fr"]["setup"][1][0]
