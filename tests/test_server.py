import base64
import io
import shutil

import mutagen
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from hitstar_extended import audio, db, library
from hitstar_extended.server import create_app
from tests import helpers
from tests.helpers import MUSIC, MUSIC_LATER


def scan(config, folders=(MUSIC,)):
    with db.opened(config) as store:
        deck = store.deck("default") or store.create_deck("default")
        library.scan(store, deck, list(folders), config)
        return store.cards(deck["deck_id"])


@pytest.fixture
def cards(config):
    return scan(config)


@pytest.fixture
def client(config, cards):
    return TestClient(create_app(config))


def card_titled(cards, title):
    return next(card for card in cards if card["title"] == title)


def spoilers(card) -> list[str]:
    words = [card["artist"], card["title"], card["album"], str(card["year"])]
    if card["picture"]:
        words += [card["picture"], card["picture"].split("/")[-1]]
    return [w for w in words if w]


def test_page_shows_the_number_and_nothing_about_the_song(client, cards):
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
                 "/docs", "/openapi.json", "/redoc", "/", "/audio/" + token):
        assert client.get(path).status_code == 404, path
    assert client.post("/c/unknown-token-1234567890/reveal").status_code == 404
    assert client.get(f"/c/{token}/reveal").status_code == 405


def test_reveal_gives_the_answer_and_the_picture_inline(client, cards):
    """Lead 10: there is no picture URL; the picture only comes with the answer."""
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


def test_card_without_picture_reveals_without_one(client, cards):
    card = card_titled(cards, "Stille Straßen")  # 1994 has no picture folder
    assert client.post(f"/c/{card['token']}/reveal").json()["picture"] is None


@pytest.mark.parametrize("title", ["Pixel Heart", "Les Néons de Minuit", "Boulevard Binaire",
                                   "Regen über Köln"])
def test_audio_is_the_tag_free_song(client, cards, config, title):
    card = card_titled(cards, title)
    with db.opened(config) as store:
        song = store.song(card["content_hash"])
    response = client.get(f"/c/{card['token']}/audio")
    assert response.status_code == 200
    served = audio.SERVED_AS[song["kind"]]  # Ogg is converted to M4A
    assert response.headers["content-type"] == audio.MEDIA_TYPES[served]
    assert response.headers["accept-ranges"] == "bytes"
    if served == song["kind"]:
        file = library.song_files(song["path"], config.music_folders)[0]
        clean, _ = audio.parse(file.read_bytes(), song["kind"])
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


def test_printed_versions_keep_playing_after_the_draft_changes(client, cards, config):
    """Lead 3: the server only looked at the draft."""
    committed, never = cards[0], cards[1]
    with db.opened(config) as store:
        deck = store.deck("default")
        store.set_deleted(never["card_id"], True)
        store.commit_version(deck["deck_id"])
        store.set_deleted(committed["card_id"], True)
    for path in ("", "/audio"):
        assert client.get(f"/c/{committed['token']}{path}").status_code == 200
        assert client.get(f"/c/{never['token']}{path}").status_code == 404
    assert client.post(f"/c/{committed['token']}/reveal").json()["title"] == committed["title"]


def test_the_player_follows_moved_files(config, tmp_path):
    library_folder = helpers.copy_tree(MUSIC / "Hollow Pines", tmp_path / "old")
    card = scan(config, [library_folder])[0]
    library_folder.rename(tmp_path / "new")
    client = TestClient(create_app(config))
    assert client.get(f"/c/{card['token']}/audio").status_code == 404  # until the next scan
    scan(config, [tmp_path / "new"])
    assert client.get(f"/c/{card['token']}/audio").status_code == 200


def test_the_music_folder_can_move_like_the_pictures_folder(config, tmp_path):
    """Copy the music to another computer, next to other music, and only change
    music_folders there: every card plays without a scan."""
    home = helpers.copy_tree(MUSIC, tmp_path / "home" / "music")
    config.music_folders = [home]
    cards = scan(config, [home])
    server = helpers.copy_tree(home, tmp_path / "server" / "music")
    helpers.copy_tree(MUSIC_LATER, server)  # other music in the same folders
    shutil.rmtree(home)
    shutil.rmtree(config.cache_dir / "audio", ignore_errors=True)  # no converted copies
    config.music_folders = [tmp_path / "elsewhere", server]
    client = TestClient(create_app(config))
    for card in cards:
        assert client.get(f"/c/{card['token']}/audio").status_code == 200, card["title"]


def test_a_file_with_other_audio_is_not_played(config, tmp_path):
    path = helpers.copy(helpers.MP3, tmp_path / "lib")
    card = scan(config, [tmp_path / "lib"])[0]
    path.write_bytes(helpers.mp3_frames()[:20000])  # same file name, different audio
    response = TestClient(create_app(config)).get(f"/c/{card['token']}/audio")
    assert response.status_code == 404
    assert not list((config.cache_dir / "audio").glob("*"))
