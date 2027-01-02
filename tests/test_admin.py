"""The admin page's API: logging in, the library folders, decks, versions, tags, prints."""

import configparser
import io
import json
import logging
import os
import re
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from hitstar_extended import admin, auth, db, decks, jobs, server, tags
from tests import helpers
from tests.conftest import PROJECT, make_config

API = "/admin/api"
PASSWORD = "correct horse battery"
FILTER = PROJECT / "deploy/fail2ban/filter.d/hitstar-extended-admin.conf"


def make_site(config, library, login=True) -> SimpleNamespace:
    auth.write_password(config.admin_password_file, PASSWORD)
    app = admin.create_app(config)
    client = TestClient(app, headers={"X-Hitstar": "1"})
    if login:
        assert client.post(f"{API}/login", json={"password": PASSWORD}).status_code == 200
    return SimpleNamespace(config=config, app=app, client=client, library=library,
                           runner=app.state.runner)


@pytest.fixture
def site(tmp_path, library):
    return make_site(make_config(tmp_path, library), library)


@pytest.fixture
def logged_out(tmp_path, library):
    return make_site(make_config(tmp_path, library), library, login=False)


def ok(response, status=200) -> dict:
    assert response.status_code == status, response.text
    return response.json()


def finished(site, response) -> dict:
    """The result of a task the request started."""
    job = ok(response, 202)["job"]
    site.runner.wait()
    job = ok(site.client.get(f"{API}/jobs/{job['id']}"))["job"]
    assert job["state"] == "done", job
    return job["result"]


def new_deck(site, name="Family") -> tuple[dict, int]:
    deck = ok(site.client.post(f"{API}/decks", json={"name": name}))["deck"]
    versions = ok(site.client.get(f"{API}/decks/{deck['deck_id']}"))["versions"]
    return deck, next(v["version_id"] for v in versions if v["status"] == "draft")


def add(site, version_id, kind, *paths):
    return site.client.post(f"{API}/versions/{version_id}/add",
                            json={"kind": kind, "paths": [str(p) for p in paths]})


# --- logging in ---------------------------------------------------------------------------

def test_logging_in_and_out(logged_out, caplog):
    client = logged_out.client
    assert ok(client.get(f"{API}/session")) == {"login": True, "logged_in": False,
                                                 "password_set": True,
                                                 "version": admin.VERSION}
    assert ok(client.get(f"{API}/decks"), 401)["code"] == "auth.required"
    with caplog.at_level(logging.WARNING, "hitstar_extended.admin"):
        assert ok(client.post(f"{API}/login", json={"password": "wrong password"}),
                  401)["code"] == "auth.wrong"
    assert "login failed from testclient" in caplog.text
    response = client.post(f"{API}/login", json={"password": PASSWORD})
    cookie = response.headers["set-cookie"]
    for part in ("hitstar_admin=", "HttpOnly", "Max-Age=1209600", "Path=/admin",
                 "SameSite=strict"):
        assert part in cookie
    assert "Secure" not in cookie  # plain http: a secure cookie would never come back
    assert ok(client.get(f"{API}/session"))["logged_in"] is True
    assert ok(client.get(f"{API}/decks")) == {"decks": []}
    ok(client.post(f"{API}/logout"))
    assert ok(client.get(f"{API}/decks"), 401)["code"] == "auth.required"


def test_sessions_are_kept_in_the_database_and_end_with_a_new_password(site):
    with db.opened(site.config) as store:
        assert store.value("SELECT COUNT(*) AS n FROM sessions") == 1
        assert auth.end_all_sessions(store) == 1
    fresh = TestClient(admin.create_app(site.config), cookies=site.client.cookies)
    assert ok(fresh.get(f"{API}/decks"), 401)["code"] == "auth.required"


def test_the_cookie_is_secure_over_https(tmp_path, library):
    config = make_config(tmp_path, library)
    auth.write_password(config.admin_password_file, PASSWORD)
    client = TestClient(admin.create_app(config), base_url="https://testserver",
                        headers={"X-Hitstar": "1"})
    response = client.post(f"{API}/login", json={"password": PASSWORD})
    assert "Secure" in response.headers["set-cookie"]


def test_without_a_password_nobody_logs_in(logged_out):
    logged_out.config.admin_password_file.unlink()
    response = logged_out.client.post(f"{API}/login", json={"password": PASSWORD})
    assert ok(response, 409)["code"] == "auth.no_password"
    assert ok(logged_out.client.get(f"{API}/session"))["password_set"] is False


def test_too_many_wrong_passwords_wait_15_minutes(logged_out, caplog):
    client = logged_out.client
    with caplog.at_level(logging.WARNING, "hitstar_extended.admin"):
        for _ in range(auth.MAX_FAILURES):
            assert client.post(f"{API}/login", json={"password": "guess"}).status_code == 401
        response = client.post(f"{API}/login", json={"password": PASSWORD})  # even right
    assert ok(response, 429)["code"] == "auth.throttled"
    assert caplog.text.count("login failed from testclient") == auth.MAX_FAILURES + 1


def test_changes_need_the_page_header(logged_out):
    bare = TestClient(logged_out.app)
    assert ok(bare.post(f"{API}/login", json={"password": PASSWORD}), 403)["code"] == \
        "request.header"
    ok(logged_out.client.post(f"{API}/login", json={"password": PASSWORD}))
    bare.cookies = logged_out.client.cookies
    assert ok(bare.get(f"{API}/decks")) == {"decks": []}  # reading needs no header
    assert bare.post(f"{API}/decks", json={"name": "Family"}).status_code == 403


def test_admin_login_can_be_turned_off_for_this_computer_and_home(tmp_path, library):
    """Without a login, the page answers only this computer and private networks: a proxy
    that passes on requests from the internet can't open it to everyone."""
    config = make_config(tmp_path, library, admin_login=False)
    app = admin.create_app(config)
    for address in ("127.0.0.1", "::1", "192.168.1.20", "10.8.0.2", "fd00::5",
                    "::ffff:192.168.1.20"):
        client = TestClient(app, headers={"X-Hitstar": "1"}, client=(address, 50000))
        assert ok(client.get(f"{API}/session"))["login"] is False, address
        assert ok(client.get(f"{API}/decks")) == {"decks": []}, address
    for address in ("8.8.8.8", "2a00:1450:4001:800::200e", "::ffff:8.8.8.8", "testclient"):
        client = TestClient(app, headers={"X-Hitstar": "1"}, client=(address, 50000))
        for response in (client.get("/admin/"), client.get(f"{API}/decks"),
                         client.post(f"{API}/decks", json={"name": "Family"})):
            assert ok(response, 403)["code"] == "auth.login_off", address
    with db.opened(config) as store:
        assert store.query("SELECT * FROM decks") == []


def test_requests_that_dont_fit_never_echo_what_was_sent(logged_out):
    secret = "x" * 2000
    response = logged_out.client.post(f"{API}/login", json={"password": secret})
    assert ok(response, 422)["code"] == "request.invalid"
    assert secret not in response.text


def test_pages_have_safe_headers(site):
    page = site.client.get("/admin/")
    assert page.status_code == 200 and "<title>" in page.text
    assert page.headers["cache-control"] == "no-cache"
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"
    script = site.client.get("/admin/static/app.js")
    assert script.status_code == 200 and "javascript" in script.headers["content-type"]
    assert site.client.get(f"{API}/decks").headers["cache-control"] == "no-store"
    assert site.client.get("/admin", follow_redirects=False).headers["location"] == "/admin/"


def test_logged_addresses_are_the_browsers_behind_the_proxy(tmp_path, library, caplog):
    """nginx adds the browser's address to X-Forwarded-For; an address the browser put
    there itself must not be the one fail2ban bans."""
    config = make_config(tmp_path, library)
    auth.write_password(config.admin_password_file, PASSWORD)
    with helpers.serving(server.create_site(config), **server.UVICORN_OPTIONS) as url, \
            caplog.at_level(logging.WARNING, "hitstar_extended.admin"):
        for forwarded in ("203.0.113.7", "198.51.100.1, 203.0.113.7"):
            request = urllib.request.Request(
                f"{url}{API}/login", data=json.dumps({"password": "guess"}).encode(),
                headers={"Content-Type": "application/json", "X-Hitstar": "1",
                         "X-Forwarded-For": forwarded}, method="POST")
            with pytest.raises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request, timeout=20)
            assert caught.value.code == 401
    assert caplog.text.count("login failed from 203.0.113.7") == 2
    assert "198.51.100.1" not in caplog.text


def test_the_fail2ban_filter_matches_the_logged_lines():
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(FILTER)
    failregex = parser["Definition"]["failregex"].strip()
    assert parser["Definition"]["journalmatch"].strip() == \
        "_SYSTEMD_UNIT=hitstar-extended.service"
    pattern = re.compile(failregex.replace("<ADDR>", r"(?P<addr>[0-9A-Fa-f:.]+)"))
    record = logging.LogRecord("hitstar_extended.admin", logging.WARNING, "", 0,
                               "login failed from %s", ("203.0.113.7",), None)
    message = logging.Formatter("%(levelname)s %(name)s: %(message)s").format(record)
    for address in ("203.0.113.7", "2001:db8::7"):
        line = f"server hitstar-extended[812]: {message.replace('203.0.113.7', address)}"
        assert pattern.search(line).group("addr") == address
    assert not pattern.search("server hitstar-extended[812]: INFO hitstar_extended.admin: "
                              "login failed from 203.0.113.7 (a song title)")
    # the player's requests share the log: a path can't pass for a failed login
    assert not pattern.search('server hitstar-extended[812]: INFO:     127.0.0.1:50000 - '
                              '"GET /c/login%20failed%20from%20203.0.113.7 HTTP/1.1" 404')


@pytest.mark.skipif(sys.platform != "linux", reason="each thread's own priority is Linux's")
def test_long_tasks_run_at_a_lower_priority_than_the_rest():
    def priority(job=None):
        return os.getpriority(os.PRIO_PROCESS, threading.get_native_id())

    before = priority()
    runner = jobs.Runner()
    job = runner.submit("test", priority)
    runner.wait()
    assert job.result == max(before, jobs.NICE)
    assert priority() == before  # the thread that asked keeps its priority


# --- the library folders --------------------------------------------------------------

def test_only_the_library_folders_can_be_seen(site, library):
    client = site.client
    assert ok(client.get(f"{API}/library"))["folders"] == \
        [{"path": str(library), "name": "library", "exists": True}]
    top = ok(client.get(f"{API}/browse", params={"kind": "music"}))
    assert [f["path"] for f in top["folders"]] == [str(library)]
    (library / "music" / ".private").mkdir()
    for path, code in (("/etc", "path.outside"), (str(library / "music" / ".private"),
                                                  "path.hidden"),
                       (f"{library}/../..", "path.outside"), ("music", "path.invalid")):
        response = client.get(f"{API}/browse", params={"kind": "music", "path": path})
        assert ok(response, 400)["code"] == code, path
    for route in ("thumb", "photo", "audio", "tags"):
        assert client.get(f"{API}/{route}", params={"path": "/etc/passwd"}).status_code == 400


def test_browsing_music_shows_tags_and_which_songs_are_in_the_version(site, library):
    _deck, draft = new_deck(site)
    folder = library / "music" / "Grauwerk" / "Betonblumen"
    ok(add(site, draft, "music", folder / "01. Regen über Köln.flac"))
    listing = ok(site.client.get(f"{API}/browse", params={"kind": "music",
                                                          "path": str(folder),
                                                          "version": draft}))
    assert [f["name"] for f in listing["files"]] == ["01. Regen über Köln.flac",
                                                     "02. Stille Straßen.flac",
                                                     "03. Nachtzug.flac"]
    first = listing["files"][0]
    assert (first["tags"]["artist"], first["tags"]["year"]) == ("Grauwerk", 1994)
    assert first["card"] is not None and listing["files"][1]["card"] is None
    up = ok(site.client.get(f"{API}/browse", params={"kind": "music", "version": draft,
                                                     "path": str(folder.parent)}))
    assert up["folders"][0]["in_version"] == 1 and up["parent"] == str(library / "music")
    page = ok(site.client.get(f"{API}/browse", params={"kind": "music", "path": str(folder),
                                                       "offset": 1, "limit": 1}))
    assert (page["total"], [f["name"] for f in page["files"]]) == \
        (3, ["02. Stille Straßen.flac"])
    song = site.client.get(f"{API}/audio", params={"path": str(folder / "03. Nachtzug.flac")},
                           headers={"Range": "bytes=0-3"})
    assert song.status_code == 206 and song.content == b"fLaC"


def test_photos_show_as_thumbnails_with_their_year(site, library):
    folder = library / "pictures" / "2000"
    listing = ok(site.client.get(f"{API}/browse", params={"kind": "photos",
                                                          "path": str(folder)}))
    party = next(f for f in listing["files"] if f["name"] == "PARTY.JPG")
    assert (party["year"], party["year_source"], party["in_version"]) == \
        (2000, "folder", False)
    thumb = site.client.get(f"{API}/thumb", params={"path": party["path"], "size": 160})
    assert thumb.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(thumb.content)) as img:
        assert max(img.size) == 160
    big = site.client.get(f"{API}/photo", params={"path": party["path"]})
    assert big.status_code == 200 and big.content[:2] == b"\xff\xd8"
    changed = ok(site.client.put(f"{API}/photos/year", json={"paths": [party["path"]],
                                                             "year": 1999}))["photos"][0]
    assert (changed["year"], changed["year_source"]) == (1999, "manual")
    again = ok(site.client.put(f"{API}/photos/year", json={"ids": [changed["photo_id"]],
                                                           "year": None}))["photos"][0]
    assert (again["year"], again["year_source"]) == (2000, "folder")
    assert ok(site.client.put(f"{API}/photos/year", json={"ids": [changed["photo_id"]],
                                                          "year": "soon"}),
              400)["code"] == "photo.year"


# --- song tags ------------------------------------------------------------------------

def test_tags_are_edited_and_undone_and_drafts_follow(site, library):
    _deck, draft = new_deck(site)
    path = library / "music/Grauwerk/Betonblumen/02. Stille Straßen.flac"
    ok(add(site, draft, "music", path))
    after = ok(site.client.put(f"{API}/tags", json={"path": str(path),
                                                    "changes": {"year": 1988,
                                                                "title": "Stille Strassen"}}))
    assert (after["tags"]["year"], after["tags"]["title"]) == (1988, "Stille Strassen")
    assert tags.read(path)["year"] == 1988
    card = ok(site.client.get(f"{API}/versions/{draft}"))["report"]["cards"][0]
    assert (card["year"], card["title"]) == (1988, "Stille Strassen")
    edits = ok(site.client.get(f"{API}/tag-edits"))["edits"]
    assert edits[0]["old_tags"] == {"year": 1994, "title": "Stille Straßen"}
    ok(site.client.post(f"{API}/tag-edits/{edits[0]['edit_id']}/undo"))
    assert tags.read(path)["year"] == 1994
    after_undo = ok(site.client.get(f"{API}/tags", params={"path": str(path)}))["edits"]
    assert [bool(e["undone_at"]) for e in after_undo] == [False, True]  # the undo, the edit
    assert after_undo[0]["new_tags"] == {"year": 1994, "title": "Stille Straßen"}
    assert ok(site.client.put(f"{API}/tags", json={"path": str(path),
                                                   "changes": {"year": "199"}}),
              400)["code"] == "tags.year"


# --- decks and versions ---------------------------------------------------------------

@pytest.fixture
def any_site(config, library):
    """A logged-in admin page on SQLite and on MariaDB."""
    return make_site(config, library)


def test_from_a_new_deck_to_printed_cards(any_site, library):
    site, client = any_site, any_site.client
    deck, draft = new_deck(site)
    assert ok(client.post(f"{API}/decks", json={"name": "Family"}), 409)["code"] == \
        "deck.exists"
    report = finished(site, add(site, draft, "music", library / "music/Grauwerk",
                                library / "music/The Paper Comets"))
    assert (report["files"], report["added"]) == (7, 7)
    small = ok(add(site, draft, "music",
                   library / "music/Hollow Pines/Static Season/02 Nachtzug.mp3"))["report"]
    assert small["added"] == 1
    finished(site, add(site, draft, "photos", library / "pictures"))
    view = ok(client.get(f"{API}/versions/{draft}"))
    assert view["report"]["counts"]["cards"] == 8 and view["report"]["needs"] == []
    assert view["version"]["label"] == "draft"
    assert all(c["photo_id"] for c in view["report"]["cards"])

    settings = ok(client.put(f"{API}/versions/{draft}/settings",
                             json={"changes": {"match": "random", "rows": 2}}))["settings"]
    assert (settings["match"], settings["rows"]) == ("random", 2)
    assert ok(client.put(f"{API}/versions/{draft}/settings",
                         json={"changes": {"rows": 0}}), 400)["code"] == "settings.grid"
    ok(client.post(f"{API}/versions/{draft}/shuffle"))
    card = view["report"]["cards"][0]
    photo = str(library / "pictures/2012/beach.png")
    pinned = ok(client.put(f"{API}/versions/{draft}/cards/{card['card_id']}/photo",
                           json={"path": photo}))["card"]
    assert (pinned["photo_path"], pinned["pinned"]) == (photo, 1)
    front = client.get(f"{API}/versions/{draft}/cards/{card['card_id']}/front.png")
    assert front.headers["content-type"] == "image/png" and front.content[:4] == b"\x89PNG"
    assert ok(client.post(f"{API}/versions/{draft}/print", json={"what": "all"}),
              400)["code"] == "print.draft"

    committed = ok(client.post(f"{API}/versions/{draft}/commit", json={"name": "Noël"}))
    assert (committed["version"]["number"], committed["version"]["name"]) == (1, "Noël")
    assert ok(client.put(f"{API}/versions/{draft}/settings",
                         json={"changes": {"rows": 3}}), 400)["code"] == "version.committed"
    result = finished(site, client.post(f"{API}/versions/{draft}/print",
                                        json={"what": "test-sheet"}))
    assert result["cards"] == 4 and "cards.pdf" in result["files"]
    runs = ok(client.get(f"{API}/versions/{draft}"))["runs"]
    assert [run["what"] for run in runs] == ["test-sheet"]
    pdf = client.get(f"{API}/versions/{draft}/files/test-sheet/cards.pdf")
    assert pdf.content[:4] == b"%PDF"
    assert pdf.headers["content-disposition"].startswith("attachment")
    inline = client.get(f"{API}/versions/{draft}/files/test-sheet/cards.pdf",
                        params={"inline": True})
    assert inline.headers["content-disposition"].startswith("inline")
    for name in ("../../config.yaml", "missing.pdf"):
        assert client.get(f"{API}/versions/{draft}/files/test-sheet/{name}").status_code \
            == 404
    archive = client.get(f"{API}/versions/{draft}/zip/test-sheet")
    assert "Family%20-%20No%C3%ABl%20-%20test-sheet.zip" in \
        archive.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(archive.content)) as opened:
        assert "Family - Noël - test-sheet/cards.pdf" in opened.namelist()

    second = ok(client.post(f"{API}/decks/{deck['deck_id']}/drafts", json={}))["version"]
    removed = ok(client.post(f"{API}/versions/{second['version_id']}/remove",
                             json={"kind": "music",
                                   "paths": [str(library / "music/Grauwerk")]}))
    assert removed["removed"] == 3
    assert ok(client.get(f"{API}/versions/{second['version_id']}"))["report"]["counts"][
        "removed"] == 3
    ok(client.delete(f"{API}/versions/{second['version_id']}"))
    assert ok(client.request("DELETE", f"{API}/decks/{deck['deck_id']}",
                             json={"confirm": "family"}), 400)["code"] == "deck.confirm"
    ok(client.request("DELETE", f"{API}/decks/{deck['deck_id']}", json={"confirm": "Family"}))
    assert ok(client.get(f"{API}/decks")) == {"decks": []}


def test_a_version_waits_for_its_task(site, library, monkeypatch):
    _deck, draft = new_deck(site)
    started, release = threading.Event(), threading.Event()
    real = decks.add_files

    def slow(*args, **kwargs):
        started.set()
        release.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(decks, "add_files", slow)
    job = ok(add(site, draft, "music", library / "music/Grauwerk"), 202)["job"]
    assert started.wait(30)
    try:
        busy = site.client.put(f"{API}/versions/{draft}/settings",
                               json={"changes": {"rows": 2}})
        assert ok(busy, 409)["code"] == "version.busy"
        assert ok(site.client.get(f"{API}/versions/{draft}"))["busy"] is True
        assert ok(site.client.get(f"{API}/jobs"))["jobs"][0]["id"] == job["id"]
    finally:
        release.set()
    site.runner.wait()
    assert ok(site.client.get(f"{API}/jobs/{job['id']}"))["job"]["state"] == "done"
    ok(site.client.put(f"{API}/versions/{draft}/settings", json={"changes": {"rows": 2}}))


def test_a_task_can_be_cancelled_and_keeps_what_it_did(site, library, monkeypatch):
    _deck, draft = new_deck(site)
    started, release = threading.Event(), threading.Event()
    real = decks.add_song

    def slow_song(*args, **kwargs):
        started.set()
        release.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(decks, "add_song", slow_song)
    job = ok(add(site, draft, "music", library / "music/Grauwerk"), 202)["job"]
    assert started.wait(30)
    assert ok(site.client.post(f"{API}/jobs/{job['id']}/cancel"))["cancelled"] is True
    release.set()
    site.runner.wait()
    assert ok(site.client.get(f"{API}/jobs/{job['id']}"))["job"]["state"] == "cancelled"
    cards = ok(site.client.get(f"{API}/versions/{draft}"))["report"]["counts"]["cards"]
    assert cards == 1  # the song it was adding when it was cancelled


def test_moved_songs_are_found_again(site, library):
    _deck, draft = new_deck(site)
    song = library / "music/Grauwerk/Betonblumen/03. Nachtzug.flac"
    ok(add(site, draft, "music", song))
    moved = library / "music/Elsewhere/03. Nachtzug.flac"
    moved.parent.mkdir()
    song.rename(moved)
    needs = ok(site.client.get(f"{API}/versions/{draft}"))["report"]["needs"]
    assert [n["code"] for n in needs] == ["card.song_missing"]
    result = finished(site, site.client.post(f"{API}/versions/{draft}/relink", json={}))
    assert result == {"songs": {"found": [[str(song), str(moved)]], "missing": 0},
                      "photos": {"found": [], "missing": 0}}
    assert ok(site.client.get(f"{API}/versions/{draft}"))["report"]["needs"] == []


def test_moved_photos_are_found_again(site, library):
    _deck, draft = new_deck(site)
    photo = library / "pictures/2012/beach.png"
    ok(add(site, draft, "photos", photo))
    moved = library / "Shared/beach.png"
    moved.parent.mkdir()
    photo.rename(moved)
    report = ok(site.client.get(f"{API}/versions/{draft}"))["report"]
    assert report["counts"]["photos_missing"] == 1
    assert "photo.missing" in [w["code"] for w in report["warnings"]]
    result = finished(site, site.client.post(f"{API}/versions/{draft}/relink", json={}))
    assert result == {"songs": {"found": [], "missing": 0},
                      "photos": {"found": [[str(photo), str(moved)]], "missing": 0}}
    report = ok(site.client.get(f"{API}/versions/{draft}"))["report"]
    assert report["counts"]["photos_missing"] == 0
    assert [p["path"] for p in report["photos"]] == [str(moved)]
    nothing = ok(site.client.post(f"{API}/versions/{draft}/relink", json={}))
    assert nothing == {"report": {"songs": {"found": [], "missing": 0},
                                  "photos": {"found": [], "missing": 0}}}


def test_unknown_things_are_404(site):
    for path in (f"{API}/decks/99", f"{API}/versions/99", f"{API}/jobs/99"):
        assert site.client.get(path).status_code == 404, path


def test_the_page_files_exist_and_load_as_modules():
    ui = Path(admin.UI)
    index = (ui / "index.html").read_text(encoding="utf-8")
    assert '<script type="module" src="/admin/static/app.js">' in index
    for name in re.findall(r"""from ["']\./([\w-]+\.js)["']""",
                           "".join(p.read_text(encoding="utf-8") for p in ui.glob("*.js"))):
        assert (ui / name).is_file(), name
