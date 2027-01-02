"""The player website: what a phone gets behind each card's QR code."""

import base64
import io
import logging
import shutil
from pathlib import Path

import mutagen
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from hitstar_extended import audio, db, decks, songs
from hitstar_extended.files import Library
from hitstar_extended.server import (
    PlayerRequestsOnly,
    Site,
    create_app,
    create_site,
    serve,
)
from tests import helpers


@pytest.fixture
def deck(config):
    return helpers.new_deck(config, commit=True)


@pytest.fixture
def cards(config, deck):
    return helpers.cards_of(config, deck["version"]["version_id"])


@pytest.fixture
def client(config, deck):
    return TestClient(create_app(config))


def card_titled(cards, title):
    return next(card for card in cards if card["title"] == title)


def spoilers(card) -> list[str]:
    words = [card["artist"], card["title"], card["album"], str(card["year"])]
    if card["photo_path"]:
        words += [card["photo_path"], Path(card["photo_path"]).name]
    return [w for w in words if w]


def test_page_shows_the_number_and_nothing_about_the_song(client, cards):
    assert len(cards) == helpers.GOOD_SONGS
    for card in cards:
        response = client.get(f"/c/{card['token']}")
        assert response.status_code == 200
        assert f"<strong>{card['card_number']}</strong>" in response.text
        assert "<title>Music card</title>" in response.text
        for word in spoilers(card):
            assert word not in response.text, (card["card_number"], word)
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_unknown_cards_and_other_routes_are_404(client, cards):
    token = cards[0]["token"]
    for path in ("/c/unknown-token-1234567890", "/c/short", "/c/../etc/passwd",
                 "/c/unknown-token-1234567890/audio", f"/c/{token}/picture",
                 "/docs", "/openapi.json", "/redoc", "/", "/audio/" + token,
                 "/admin/", "/admin/api/session", "/admin/static/app.js"):
        assert client.get(path).status_code == 404, path
    assert client.post("/c/unknown-token-1234567890/reveal").status_code == 404
    assert client.get(f"/c/{token}/reveal").status_code == 405


def test_reveal_gives_the_answer_and_the_photo_inline(client, cards):
    """There is no photo URL: the photo only comes with the answer."""
    card = card_titled(cards, "Y2K Sunrise")
    response = client.post(f"/c/{card['token']}/reveal")
    assert response.status_code == 200
    answer = response.json()
    assert (answer["year"], answer["artist"], answer["title"]) == \
        (2000, "The Paper Comets", "Y2K Sunrise")
    assert response.headers["cache-control"] == "no-store"
    prefix = "data:image/jpeg;base64,"
    assert answer["picture"].startswith(prefix)
    with Image.open(io.BytesIO(base64.b64decode(answer["picture"][len(prefix):]))) as shown:
        assert max(shown.size) <= 1200 and not shown.getexif()


def test_a_card_without_photo_reveals_without_one(config, deck):
    other = helpers.new_deck(config, name="No photos", photos=(), commit=True)
    card = helpers.cards_of(config, other["version"]["version_id"])[0]
    answer = TestClient(create_app(config)).post(f"/c/{card['token']}/reveal").json()
    assert answer["picture"] is None and answer["title"] == card["title"]


@pytest.mark.parametrize("title", ["Pixel Heart", "Les Néons de Minuit", "Boulevard Binaire",
                                   "Regen über Köln"])
def test_audio_is_the_tag_free_song(client, cards, config, title):
    card = card_titled(cards, title)
    with db.opened(config) as store:
        song = songs.get(store, card["content_hash"])
    response = client.get(f"/c/{card['token']}/audio")
    assert response.status_code == 200
    served = audio.SERVED_AS[song["kind"]]  # Ogg is converted to M4A
    assert response.headers["content-type"] == audio.MEDIA_TYPES[served]
    assert response.headers["accept-ranges"] == "bytes"
    if served == song["kind"]:
        clean, _ = audio.parse(Path(song["path"]).read_bytes(), song["kind"])
        assert response.content == clean
    played = mutagen.File(io.BytesIO(response.content))
    assert audio.kind_of(played) == served and not played.tags
    for word in spoilers(card):
        assert word.encode() not in response.content


def test_audio_supports_range_and_head_requests(client, cards):
    url = f"/c/{cards[0]['token']}/audio"
    whole = client.get(url).content
    part = client.get(url, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.headers["content-range"] == f"bytes 100-199/{len(whole)}"
    assert part.content == whole[100:200]
    probe = client.get(url, headers={"Range": "bytes=0-1"})  # what Safari asks first
    assert probe.status_code == 206 and probe.content == whole[:2]
    tail = client.get(url, headers={"Range": "bytes=-10"})
    assert tail.content == whole[-10:]
    assert client.get(url, headers={"Range": f"bytes={len(whole) + 5}-"}).status_code == 416
    head = client.head(url)
    assert head.status_code == 200 and head.content == b""
    assert int(head.headers["content-length"]) == len(whole)


def test_every_committed_version_keeps_playing_and_drafts_never_play(config, deck, cards,
                                                                       client, library):
    removed, repinned = card_titled(cards, "Pixel Heart"), card_titled(cards, "Chrome Horizon")
    with db.opened(config) as store:
        draft = decks.new_draft(store, config, decks.deck(store, deck["deck"]["deck_id"]))
    decks.add_files(config, draft["version_id"], "music", [library / "music-later"])
    with db.opened(config) as store:
        draft = decks.version(store, draft["version_id"])
        decks.remove_cards(store, draft, [removed["card_id"]])
        other = next(p for p in decks.photo_rows(store, draft["version_id"])
                     if p["photo_id"] != repinned["photo_id"])
        decks.set_photo(store, draft, repinned["card_id"], other["photo_id"])
        new = [c for c in decks.card_rows(store, draft["version_id"]) if c["token"] is None]
    assert len(new) == 3  # the draft's new cards have no QR code yet
    assert client.post(f"/c/{removed['token']}/reveal").json()["title"] == "Pixel Heart"
    shown = client.post(f"/c/{repinned['token']}/reveal").json()["picture"]

    with db.opened(config) as store:
        decks.commit(store, config, decks.version(store, draft["version_id"]))
    # v1's removed card still plays as v1 has it, v2's change shows, v2's new cards play.
    assert client.get(f"/c/{removed['token']}/audio").status_code == 200
    assert client.post(f"/c/{repinned['token']}/reveal").json()["picture"] != shown
    for card in helpers.cards_of(config, draft["version_id"]):
        assert client.get(f"/c/{card['token']}").status_code == 200


def test_the_player_follows_relinked_song_files(config, deck, cards, library):
    card = card_titled(cards, "Pixel Heart")
    old = Path(card["song_path"])
    moved = library / "music" / "Moved" / old.name
    moved.parent.mkdir()
    old.rename(moved)
    client = TestClient(create_app(config))
    assert client.get(f"/c/{card['token']}/audio").status_code == 404
    found = songs.relink(config, Library(config.library_folders), [library / "music"],
                         {card["content_hash"]})
    assert found == [(str(old), str(moved))]
    assert client.get(f"/c/{card['token']}/audio").status_code == 200


def test_a_file_with_other_audio_is_not_played(config, deck, cards):
    card = card_titled(cards, "Pixel Heart")
    Path(card["song_path"]).write_bytes(helpers.mp3_frames()[:20000])  # other audio
    shutil.rmtree(config.cache_dir / "audio", ignore_errors=True)
    response = TestClient(create_app(config)).get(f"/c/{card['token']}/audio")
    assert response.status_code == 404
    assert not list((config.cache_dir / "audio").glob("*"))


# --- one program: the player and the admin page ------------------------------------------

def test_one_program_serves_the_player_and_the_admin_page(config, cards):
    site = TestClient(create_site(config))
    token = cards[0]["token"]
    page = site.get(f"/c/{token}")
    assert page.status_code == 200 and "<title>Music card</title>" in page.text
    assert site.get(f"/c/{token}/audio").status_code == 200
    assert site.post(f"/c/{token}/reveal").json()["title"] == cards[0]["title"]
    admin_page = site.get("/admin/")
    assert admin_page.status_code == 200
    assert "<title>hitstar-extended admin</title>" in admin_page.text
    assert site.get("/admin", follow_redirects=False).headers["location"] == "/admin/"
    assert site.get("/admin/api/session").json()["logged_in"] is False
    assert site.get("/admin/api/decks").status_code == 401  # the password guards it
    for path in ("/", "/administrator", "/admin-old", "/c"):  # neither page's
        assert site.get(path, follow_redirects=False).status_code == 404, path
    # each part keeps its own rules: the player's page may run its inline script only
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "script-src 'self'" in admin_page.headers["content-security-policy"]
    assert "x-frame-options" not in page.headers


def test_without_the_admin_page_only_the_player_answers(config, cards):
    site = TestClient(create_site(config, admin_page=False))
    assert site.get(f"/c/{cards[0]['token']}").status_code == 200
    for path in ("/admin", "/admin/", "/admin/api/session", "/admin/static/app.js"):
        assert site.get(path, follow_redirects=False).status_code == 404, path


def test_the_admin_pages_limits_dont_reach_the_player(config, cards):
    """Without a login (admin_login: false) the admin page refuses the internet, and its
    changes need a header: the player's cards still play for every phone."""
    config.admin_login = False
    phone = TestClient(create_site(config), client=("8.8.8.8", 50000))
    token = cards[0]["token"]
    assert phone.get(f"/c/{token}").status_code == 200
    assert phone.post(f"/c/{token}/reveal").status_code == 200
    assert phone.get("/admin/").status_code == 403
    assert phone.get("/admin/api/decks").status_code == 403


def test_the_access_log_keeps_the_players_requests_only():
    def logged(path: str) -> bool:
        record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0,
                                   '%s - "%s %s HTTP/%s" %d',
                                   ("203.0.113.7:50000", "GET", path, "1.1", 200), None)
        return PlayerRequestsOnly().filter(record)

    assert logged("/c/abcdefghijklmnop") and logged("/c/abcdefghijklmnop/audio")
    assert logged("/administrator") and logged("/")
    assert not logged("/admin/api/photos/thumb?path=x")
    assert not logged("/admin") and not logged("/admin?lang=fr")


def test_serve_runs_both_behind_a_proxy(config, monkeypatch):
    import uvicorn

    started = []
    monkeypatch.setattr(uvicorn.Server, "run",
                        lambda self, sockets=None: started.append(self.config))
    serve(config, "127.0.0.1", 8123)
    serve(config, "127.0.0.1", 8123, admin_page=False)
    with_admin, player_only = started
    assert isinstance(with_admin.app, Site) and with_admin.app.admin is not None
    assert player_only.app.admin is None
    assert (with_admin.host, with_admin.port) == ("127.0.0.1", 8123)
    assert with_admin.proxy_headers and with_admin.forwarded_allow_ips == "127.0.0.1,::1"
    assert any(isinstance(item, PlayerRequestsOnly)
               for item in logging.getLogger("uvicorn.access").filters)
