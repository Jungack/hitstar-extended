"""The player website: what a phone gets behind each card's QR code."""

import base64
import io
import shutil
from pathlib import Path

import mutagen
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from hitstar_extended import audio, db, decks, songs
from hitstar_extended.files import Library
from hitstar_extended.server import create_app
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
