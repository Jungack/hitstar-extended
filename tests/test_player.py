"""The player page in a real browser (headless Chromium) at phone size.

Screenshots go to .proof/player-*.png.
"""

from pathlib import Path
from urllib.parse import unquote

import pytest

from hitstar_extended import db, songs
from hitstar_extended.server import create_app
from tests.conftest import PROJECT, make_config
from tests.helpers import cards_of, new_deck, serving

playwright_api = pytest.importorskip("playwright.sync_api")
PROOF = PROJECT / ".proof"
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True,
         "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_4 like Mac OS X) "
                       "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.4 "
                       "Mobile/15E148 Safari/604.1"}


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """The player server on a free local port, with a committed deck of the test songs."""
    config = make_config(tmp_path_factory.mktemp("site"))
    deck = new_deck(config, commit=True)
    cards = cards_of(config, deck["version"]["version_id"])
    with db.opened(config) as store:
        kinds = {c["token"]: songs.get(store, c["content_hash"])["kind"] for c in cards}
    with serving(create_app(config)) as url:
        yield {"url": url, "cards": cards, "kinds": kinds}


@pytest.fixture(scope="module")
def browser():
    with playwright_api.sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def phone(browser):
    context = browser.new_context(**PHONE)
    page = context.new_page()
    yield page
    context.close()


def card_titled(site, title):
    return next(card for card in site["cards"] if card["title"] == title)


def spoilers(card) -> list[str]:
    words = [card["artist"], card["title"], card["album"], str(card["year"])]
    if card["photo_path"]:
        words += [Path(card["photo_path"]).stem]
    return [w for w in words if w]


def wait_until_playing(page, seconds=1.0):
    page.wait_for_function(f"() => !document.getElementById('audio').paused && "
                           f"document.getElementById('audio').currentTime > {seconds}",
                           timeout=15000)


def test_nothing_gives_the_song_away_before_reveal(site, phone):
    card = card_titled(site, "Millennium Bug Blues")
    requests = []
    phone.on("request", lambda request: requests.append(unquote(request.url)))
    phone.goto(f"{site['url']}/c/{card['token']}")
    phone.get_by_role("button", name="Play").click()
    wait_until_playing(phone)
    phone.screenshot(path=PROOF / "player-1-playing.png")

    seen = {
        "visible text": phone.locator("body").inner_text(),
        "page source": phone.content(),
        "title": phone.title(),
        "audio source": phone.eval_on_selector("#audio", "a => a.currentSrc"),
        "requests": " ".join(requests),
        "media session": phone.evaluate("navigator.mediaSession.metadata.title"),
    }
    for where, text in seen.items():
        for word in spoilers(card):
            assert word not in text, f"{word!r} shows in the {where}"
    assert seen["media session"] == f"Music card {card['card_number']}"
    assert not phone.locator("#answer").is_visible()

    phone.get_by_role("button", name="Reveal").click()
    phone.wait_for_selector("#answer", state="visible")
    for text in ("2000", "The Paper Comets", "Millennium Bug Blues"):
        assert phone.get_by_text(text, exact=True).is_visible()
    assert phone.locator("#picture").is_visible()
    assert not phone.get_by_role("button", name="Reveal").is_visible()
    phone.screenshot(path=PROOF / "player-2-revealed.png")


@pytest.mark.parametrize("title", ["Pixel Heart", "Les Néons de Minuit", "Boulevard Binaire",
                                   "Regen über Köln"])
def test_every_test_format_plays(site, phone, title):
    card = card_titled(site, title)
    phone.goto(f"{site['url']}/c/{card['token']}")
    phone.get_by_role("button", name="Play").click()
    wait_until_playing(phone, 1.5)
    assert phone.locator("#status").inner_text() == ""
    assert phone.eval_on_selector("#audio", "a => a.duration") > 20
    phone.get_by_role("button", name="Pause").click()
    assert phone.eval_on_selector("#audio", "a => a.paused")
    # Seeking needs range requests.
    phone.eval_on_selector("#seek", "s => { s.value = 15; s.dispatchEvent(new Event('input')); }")
    phone.get_by_role("button", name="Play").click()
    phone.wait_for_function("() => document.getElementById('audio').currentTime > 15.2")
    assert site["kinds"][card["token"]] in ("mp3", "m4a", "ogg", "flac")


def test_loading_shows_until_the_song_plays(site, phone):
    held = []
    phone.route("**/audio", held.append)  # hold the audio back, like a slow connection
    card = card_titled(site, "Pixel Heart")
    phone.goto(f"{site['url']}/c/{card['token']}")
    phone.get_by_role("button", name="Play").click()
    phone.wait_for_function("() => document.getElementById('status').textContent === 'Loading…'")
    assert phone.locator("#status").is_visible()
    for route in held:
        route.continue_()
    phone.unroute("**/audio")
    wait_until_playing(phone, 0.5)
    assert phone.locator("#status").inner_text() == ""


def test_long_text_fits_the_phone_screen(site, phone):
    card = card_titled(site, "The Unreasonably Long Title of a Song That Never Seems to End "
                             "(Extended Radio Edit)")
    phone.goto(f"{site['url']}/c/{card['token']}")
    phone.get_by_role("button", name="Reveal").click()
    phone.wait_for_selector("#answer", state="visible")
    assert phone.evaluate("document.documentElement.scrollWidth") <= 390
    box = phone.get_by_role("button", name="Play").bounding_box()
    assert box["width"] >= 120 and box["height"] >= 120  # a big button
    phone.screenshot(path=PROOF / "player-3-long-title.png", full_page=True)


def test_unknown_card_says_so(site, phone):
    response = phone.goto(f"{site['url']}/c/no-such-card-0123456789")
    assert response.status == 404
    assert "doesn't exist" in phone.locator("body").inner_text()
