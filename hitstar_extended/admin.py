"""The admin page: decks, their versions, songs, photos, tags and prints, in a browser.

'hitstar-extended admin' runs it apart from the player ('serve'): the player only reads,
while this page writes song tags and prints. Everything is under /admin:

    /admin/            the page (admin_ui/), in English or French
    /admin/api/...     what the page asks and changes (JSON)

Unless config admin_login is false, everything but the page itself and the login asks
for a login (see auth.py). Without a login, the page answers only this computer and
private networks (a home network, a VPN): never the internet, even behind a proxy.
Changes (anything but GET) need the header X-Hitstar: 1, which other websites' pages
can't send. Only files in the library folders can be listed, shown or added (see
files.py).

Changes to a version are made one at a time. Long ones (adding folders, finding moved
songs, printing) are tasks (see jobs.py): while one works on a version, other changes to
that version wait for it.
"""

import ipaddress
import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (
    auth,
    db,
    decks,
    files,
    framing,
    jobs,
    matching,
    photos,
    prints,
    songs,
    tags,
)
from .errors import Conflict, NotFound, UserError

UI = Path(__file__).with_name("admin_ui")
API = "/admin/api"
OPEN = {f"{API}/session", f"{API}/login"}  # answered without a login
SMALL = 10  # adding up to this many files (no folders) answers at once; more is a task
AUDIO_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4",
               ".flac": "audio/flac", ".ogg": "audio/ogg", ".oga": "audio/ogg",
               ".opus": "audio/ogg"}
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
                               "img-src 'self' data: blob:; media-src 'self'; "
                               "connect-src 'self'; object-src 'none'; base-uri 'none'; "
                               "form-action 'self'; frame-ancestors 'none'",
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}
log = logging.getLogger("hitstar_extended.admin")

try:
    VERSION = package_version("hitstar-extended")
except PackageNotFoundError:  # running from a folder that isn't installed
    VERSION = "dev"


class NotLoggedIn(UserError):
    status = 401


class TooManyTries(UserError):
    status = 429


# --- what requests send -------------------------------------------------------------

class Login(BaseModel):
    password: str = Field(max_length=1024)


class Name(BaseModel):
    name: str | None = Field(default=None, max_length=200)


class DeckDelete(BaseModel):
    confirm: str = Field(max_length=200)


class NewDraft(BaseModel):
    base: int | None = None  # the version it starts from (default: the latest)


class SettingsChange(BaseModel):
    changes: dict[str, str | int | float]


class Paths(BaseModel):
    kind: Literal["music", "photos"]
    paths: list[str] = Field(default_factory=list)
    ids: list[int] = Field(default_factory=list)  # card ids (music) or photo ids


class PhotoChoice(BaseModel):
    photo_id: int | None = None  # None (and no path): chance chooses again
    path: str | None = None  # a photo file, which joins the version's photos


class SongFile(BaseModel):
    path: str


class TagChange(BaseModel):
    path: str
    changes: dict[str, str | int | None]


class Years(BaseModel):
    ids: list[int] = Field(default_factory=list)
    paths: list[str] = Field(default_factory=list)  # photo files, saved as photos first
    year: int | str | None = None  # None or "": found again from the photo


class PrintRun(BaseModel):
    what: Literal["all", "changes", "selection", "test-sheet"] = "all"
    card_ids: list[int] = Field(default_factory=list)


class Folders(BaseModel):
    folders: list[str] = Field(default_factory=list)


# --- turning rows into JSON ---------------------------------------------------------------

def version_json(row: dict | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        out["settings"] = asdict(settings)
    out["label"] = decks.label(row)
    out["folder"] = decks.folder_name(row)
    return out


def deck_json(row: dict) -> dict:
    out = dict(row)
    for key in ("latest", "draft"):
        if key in out:
            out[key] = version_json(out[key])
    return out


def create_app(config) -> FastAPI:
    with db.opened(config):  # create or check the database before the first request
        pass
    library = files.library_of(config)
    runner = jobs.Runner()
    throttle = auth.Throttle()
    lock = threading.RLock()  # one change at a time
    heavy = threading.BoundedSemaphore(2)  # photos opened at once: the server may be small
    checking = threading.BoundedSemaphore(2)  # password checks at once (16 MiB each)
    zipping = threading.Lock()
    seen: dict[str, float] = {}  # sessions checked in the last minute
    app = FastAPI(title="hitstar-extended admin", docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.runner, app.state.throttle = runner, throttle

    def error(status: int, code: str, message: str, **params) -> JSONResponse:
        return JSONResponse({"code": code, "message": message, "params": params},
                            status_code=status, headers={"Cache-Control": "no-store"})

    @app.exception_handler(UserError)
    async def user_error(request: Request, exc: UserError):
        return error(exc.status, exc.code, exc.message, **exc.params)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        details = "; ".join(f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                            for item in exc.errors()[:5])  # never the values: passwords
        return error(422, "request.invalid", f"the request is not valid: {details}",
                     details=details)

    @app.exception_handler(db.DatabaseError)
    async def database_error(request: Request, exc: db.DatabaseError):
        return error(503, "database", str(exc))

    @app.exception_handler(framing.FramingError)
    async def framing_error(request: Request, exc: framing.FramingError):
        return error(503, "print.framing", str(exc), message=str(exc))

    def logged_in(session: str | None) -> bool:
        if not config.admin_login:
            return True
        if not session:
            return False
        now = time.monotonic()
        if now - seen.get(session, -1e9) < 60:
            return True
        with db.opened(config) as store:
            ok = auth.check_session(store, session)
        if ok:
            if len(seen) > 1000:
                seen.clear()
            seen[session] = now
        else:
            seen.pop(session, None)
        return ok

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if not config.admin_login and not nearby(request):
            return error(403, "auth.login_off", "admin_login is false, so the admin page "
                         "answers only this computer and private networks (home, VPN): "
                         "set a password and turn admin_login on to open it from here")
        if path.startswith(API + "/"):
            if request.method not in ("GET", "HEAD") and request.headers.get("x-hitstar") != "1":
                return error(403, "request.header", "this needs the header X-Hitstar: 1")
            if path not in OPEN and not await run_in_threadpool(
                    logged_in, request.cookies.get(auth.COOKIE)):
                return error(401, "auth.required", "log in first")
        response = await call_next(request)
        for name, value in HEADERS.items():
            response.headers.setdefault(name, value)
        if path.startswith("/admin/static/") or path == "/admin/":
            response.headers["Cache-Control"] = "no-cache"
        elif "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    @contextmanager
    def changing(version_id: int):
        """A change to a version: one at a time, and not while a task works on it."""
        with lock:
            if runner.busy(version_id):
                raise Conflict("version.busy", "a task is working on this version: wait "
                               "until it is done", id=version_id)
            with db.opened(config) as store:
                yield store, decks.version(store, version_id)

    def rematch_drafts(store, content_hash: str | None = None, photo_ids=None) -> None:
        decks.match_again(store, content_hash, photo_ids, skip=runner.busy)

    # --- logging in -----------------------------------------------------------------------

    @app.get(f"{API}/session")
    def session_info(request: Request):
        return {"login": config.admin_login,
                "logged_in": logged_in(request.cookies.get(auth.COOKIE)),
                "password_set": auth.read_password(config.admin_password_file) is not None,
                "version": VERSION}

    @app.post(f"{API}/login")
    def login(body: Login, request: Request):
        if not config.admin_login:
            return {"ok": True}
        address = request.client.host if request.client else "unknown"
        if throttle.blocked(address):
            log.warning("login failed from %s", address)
            raise TooManyTries("auth.throttled", "too many wrong passwords: try again in "
                               "15 minutes", minutes=auth.WINDOW // 60)
        stored = auth.read_password(config.admin_password_file)
        if stored is None:
            raise Conflict("auth.no_password", "no password is set yet: set one with "
                           "'hitstar-extended password' on the server")
        with checking:
            right = auth.verify_password(body.password, stored)
        if not right:
            throttle.failed(address)
            log.warning("login failed from %s", address)
            raise NotLoggedIn("auth.wrong", "wrong password")
        throttle.succeeded(address)
        with db.opened(config) as store:
            session = auth.start_session(store)
        response = JSONResponse({"ok": True})
        response.set_cookie(auth.COOKIE, session, max_age=auth.SESSION_DAYS * 86400,
                            path="/admin", httponly=True, samesite="strict",
                            secure=request.url.scheme == "https")
        return response

    @app.post(f"{API}/logout")
    def logout(request: Request):
        session = request.cookies.get(auth.COOKIE)
        seen.pop(session or "", None)
        with db.opened(config) as store:
            auth.end_session(store, session)
        response = JSONResponse({"ok": True})
        response.delete_cookie(auth.COOKIE, path="/admin")
        return response

    # --- the library folders ------------------------------------------------------------

    @app.get(f"{API}/library")
    def library_roots():
        return {"folders": library.roots()}

    def mark_music(store, listing: dict, version_id: int | None) -> None:
        cards = decks.card_rows(store, version_id) if version_id else []
        by_path = {r["song_path"]: r for r in cards if r["song_path"]}
        by_hash = {r["content_hash"]: r for r in cards}
        keys = {db.path_key(item["path"]): item for item in listing["files"]}
        hashes = {}
        if keys and by_hash:
            marks = ", ".join("?" for _ in keys)
            for row in store.query(f"SELECT path_key, content_hash FROM hash_cache "
                                   f"WHERE path_key IN ({marks})", tuple(keys)):
                hashes[row["path_key"]] = row["content_hash"]
        for key, item in keys.items():
            item["tags"] = songs.cached_tags(store, Path(item["path"])) if item["usable"] \
                else None
            card = by_path.get(item["path"]) or by_hash.get(hashes.get(key))
            item["card"] = {"card_id": card["card_id"], "card_number": card["card_number"]} \
                if card else None
        for folder in listing["folders"]:
            prefix = folder["path"].rstrip(os.sep) + os.sep
            folder["in_version"] = sum(1 for path in by_path if path.startswith(prefix))

    def mark_photos(store, listing: dict, version_id: int | None) -> None:
        pool = {p["path"]: p for p in decks.photo_rows(store, version_id)} if version_id \
            else {}
        keys = [db.path_key(item["path"]) for item in listing["files"]]
        known = {}
        if keys:
            marks = ", ".join("?" for _ in keys)
            known = {row["path"]: row for row in store.query(
                f"SELECT * FROM photos WHERE path_key IN ({marks})", tuple(keys))}
        for item in listing["files"]:
            photo = pool.get(item["path"]) or known.get(item["path"])
            if photo:
                item["photo_id"], item["year"] = photo["photo_id"], photo["year"]
                item["year_source"] = photo["year_source"]
            else:
                item["photo_id"] = None
                item["year"], item["year_source"] = photos.year_from_path(Path(item["path"]),
                                                                          library)
            item["in_version"] = item["path"] in pool
            item["used"] = pool[item["path"]]["used"] if item["in_version"] else 0
        for folder in listing["folders"]:
            prefix = folder["path"].rstrip(os.sep) + os.sep
            folder["in_version"] = sum(1 for path in pool if path.startswith(prefix))

    @app.get(f"{API}/browse")
    def browse(kind: Literal["music", "photos"], path: str = "", version: int | None = None,
               offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000)):
        if path:
            listing = library.listing(Path(path), kind)
        else:
            listing = {"path": None, "parent": None, "others": 0, "files": [],
                       "folders": [{"name": root["path"], "path": root["path"],
                                    "missing": not root["exists"]}
                                   for root in library.roots()]}
        listing["total"] = len(listing["files"])
        listing["offset"] = offset
        listing["files"] = listing["files"][offset:offset + limit]
        with lock, db.opened(config) as store:
            (mark_music if kind == "music" else mark_photos)(store, listing, version)
        return listing

    @app.get(f"{API}/thumb")
    def thumb(path: str, size: int = 320):
        path = library.check(path)
        if not files.is_photo_file(path):
            raise UserError("photo.not_photo", f"{path} is not a photo", path=str(path))
        with heavy:
            out = photos.thumbnail(path, size, Path(config.cache_dir))
        return FileResponse(out, media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=604800"})

    @app.get(f"{API}/photo")
    def photo(path: str):
        path = library.check(path)
        if not files.is_photo_file(path):
            raise UserError("photo.not_photo", f"{path} is not a photo", path=str(path))
        try:
            with heavy:
                data = photos.display_jpeg(path, 1600)
        except Exception as exc:  # noqa: BLE001 - Pillow raises many kinds for damaged files
            raise UserError("photo.unreadable", f"can't open {path}: {exc}",
                            path=str(path)) from None
        return Response(data, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.get(f"{API}/audio")
    def audio(path: str):
        path = library.check(path)
        if not files.is_song_file(path) or not path.is_file():
            raise UserError("song.not_audio", f"{path} is not a song file", path=str(path))
        return FileResponse(path, media_type=AUDIO_TYPES[path.suffix.lower()],
                            headers={"Cache-Control": "private, max-age=3600"})

    # --- song tags ----------------------------------------------------------------------

    @app.get(f"{API}/tags")
    def read_tags(path: str):
        path = library.check(path)
        with db.opened(config) as store:
            edits = store.query("SELECT * FROM tag_edits WHERE path = ? ORDER BY edit_id DESC "
                                "LIMIT 10", (str(path),))
        return {"path": str(path), "tags": tags.read(path),
                "edits": [{**e, "old_tags": json.loads(e["old_tags"]),
                           "new_tags": json.loads(e["new_tags"])} for e in edits]}

    @app.put(f"{API}/tags")
    def write_tags(body: TagChange):
        path = library.check(body.path)
        if not files.is_song_file(path):
            raise UserError("song.not_audio", f"{path} is not a song file", path=str(path))
        with lock, db.opened(config) as store:
            after = songs.write_tags(store, path, body.changes)
            for song in songs.at_path(store, path):
                rematch_drafts(store, content_hash=song["content_hash"])
        return {"tags": after}

    @app.get(f"{API}/tag-edits")
    def tag_edits(limit: int = 100):
        with db.opened(config) as store:
            return {"edits": songs.tag_edits(store, min(max(limit, 1), 500))}

    @app.post(f"{API}/tag-edits/{{edit_id}}/undo")
    def undo_tag_edit(edit_id: int):
        with lock, db.opened(config) as store:
            edit = store.one("SELECT path FROM tag_edits WHERE edit_id = ?", (edit_id,))
            if edit is None:
                raise NotFound("tags.no_edit", f"there is no tag edit {edit_id}", id=edit_id)
            library.check(edit["path"])
            after = songs.undo_tag_edit(store, edit_id)
            for song in songs.at_path(store, edit["path"]):
                rematch_drafts(store, content_hash=song["content_hash"])
        return {"tags": after}

    # --- decks --------------------------------------------------------------------------

    @app.get(f"{API}/decks")
    def deck_list():
        with db.opened(config) as store:
            return {"decks": [deck_json(row) for row in decks.decks(store)]}

    @app.post(f"{API}/decks")
    def deck_create(body: Name):
        with lock, db.opened(config) as store:
            return {"deck": decks.create_deck(store, config, body.name or "")}

    @app.get(f"{API}/decks/{{deck_id}}")
    def deck_view(deck_id: int):
        with db.opened(config) as store:
            row = decks.deck(store, deck_id)
            return {"deck": row,
                    "versions": [version_json(v) for v in decks.versions(store, deck_id)],
                    "logs": store.logs(deck_id, 30)}

    @app.patch(f"{API}/decks/{{deck_id}}")
    def deck_rename(deck_id: int, body: Name):
        with lock, db.opened(config) as store:
            return {"deck": decks.rename_deck(store, config, decks.deck(store, deck_id),
                                              body.name or "")}

    @app.delete(f"{API}/decks/{{deck_id}}")
    def deck_delete(deck_id: int, body: DeckDelete):
        with lock, db.opened(config) as store:
            row = decks.deck(store, deck_id)
            if body.confirm != row["name"]:
                raise UserError("deck.confirm", "type the deck's name to delete it")
            if any(runner.busy(v["version_id"]) for v in decks.versions(store, deck_id)):
                raise Conflict("version.busy", "a task is working on this deck: wait until "
                               "it is done", id=deck_id)
            decks.delete_deck(store, row)
        return {"ok": True}

    @app.post(f"{API}/decks/{{deck_id}}/drafts")
    def draft_new(deck_id: int, body: NewDraft):
        with lock, db.opened(config) as store:
            row = decks.deck(store, deck_id)
            base = decks.version(store, body.base) if body.base else None
            if base is not None and base["deck_id"] != deck_id:
                raise NotFound("version.not_found", f"there is no version {body.base}",
                               id=body.base)
            return {"version": version_json(decks.new_draft(store, config, row, base))}

    # --- versions -----------------------------------------------------------------------

    @app.get(f"{API}/versions/{{version_id}}")
    def version_view(version_id: int):
        busy = runner.busy(version_id)
        with lock, db.opened(config) as store:
            row = decks.version(store, version_id)
            deck = decks.deck(store, row["deck_id"])
            report = decks.check(store, row, refresh=row["status"] == decks.DRAFT and not busy)
            others = [version_json(v) for v in decks.versions(store, row["deck_id"])]
        runs = prints.runs(config, deck, row) if row["status"] == decks.COMMITTED else []
        return {"deck": deck, "version": version_json(row), "versions": others,
                "report": report, "runs": runs, "busy": busy, "base_url": config.base_url,
                "base_url_unusable": config.base_url_unusable}

    @app.patch(f"{API}/versions/{{version_id}}")
    def version_rename(version_id: int, body: Name):
        with changing(version_id) as (store, row):
            return {"version": version_json(decks.rename_version(store, config, row,
                                                                 body.name))}

    @app.delete(f"{API}/versions/{{version_id}}")
    def version_discard(version_id: int):
        with changing(version_id) as (store, row):
            decks.discard_draft(store, row)
        return {"ok": True}

    @app.post(f"{API}/versions/{{version_id}}/commit")
    def version_commit(version_id: int, body: Name):
        with changing(version_id) as (store, row):
            result = decks.commit(store, config, row, body.name or None)
        return {"version": version_json(result["version"]), "counts": result["counts"]}

    @app.put(f"{API}/versions/{{version_id}}/settings")
    def version_settings(version_id: int, body: SettingsChange):
        with changing(version_id) as (store, row):
            return {"settings": asdict(decks.set_settings(store, row, body.changes))}

    @app.post(f"{API}/versions/{{version_id}}/add")
    def version_add(version_id: int, body: Paths, response: Response):
        paths = [library.check(path) for path in body.paths]
        if not paths:
            raise UserError("add.nothing", "pick files or folders to add")
        if len(paths) <= SMALL and all(path.is_file() for path in paths):
            with changing(version_id) as (store, row):
                add = decks.add_songs if body.kind == "music" else decks.add_photos
                return {"report": add(store, config, decks.editable(row), paths)}
        with lock, db.opened(config) as store:
            decks.editable(decks.version(store, version_id))
            if runner.busy(version_id):
                raise Conflict("version.busy", "a task is working on this version: wait "
                               "until it is done", id=version_id)
            job = runner.submit(f"add-{body.kind}", lambda job: decks.add_files(
                config, version_id, body.kind, paths, job.progress, lock), version_id,
                kind=body.kind, paths=[str(p) for p in paths[:20]], count=len(paths))
        response.status_code = 202
        return {"job": job.as_dict()}

    @app.post(f"{API}/versions/{{version_id}}/remove")
    def version_remove(version_id: int, body: Paths):
        paths = [library.check(path, must_exist=False) for path in body.paths]
        with changing(version_id) as (store, row):
            decks.editable(row)
            if body.kind == "music":
                ids = set(body.ids) | set(decks.cards_at(store, row, paths))
                return {"removed": decks.remove_cards(store, row, sorted(ids))}
            ids = set(body.ids) | set(decks.photos_at(store, row, paths))
            return decks.remove_photos(store, row, sorted(ids))

    @app.post(f"{API}/versions/{{version_id}}/shuffle")
    def version_shuffle(version_id: int):
        with changing(version_id) as (store, row):
            return {"changes": decks.shuffle(store, row)}

    @app.put(f"{API}/versions/{{version_id}}/cards/{{card_id}}/photo")
    def card_photo(version_id: int, card_id: int, body: PhotoChoice):
        with changing(version_id) as (store, row):
            photo_id = body.photo_id
            if body.path:
                photo_id = photos.of_file(store, library, library.check(body.path))["photo_id"]
            decks.set_photo(store, row, card_id, photo_id)
            return {"card": decks.card_row(store, version_id, card_id)}

    @app.put(f"{API}/versions/{{version_id}}/cards/{{card_id}}/song")
    def card_song(version_id: int, card_id: int, body: SongFile):
        with changing(version_id) as (store, row):
            decks.replace_song_file(store, config, row, card_id, Path(body.path))
            matching.update(store, version_id, row["settings"])
            return {"card": decks.card_row(store, version_id, card_id)}

    @app.get(f"{API}/versions/{{version_id}}/cards/{{card_id}}/{{side}}.png")
    def card_preview(version_id: int, card_id: int, side: Literal["front", "back"]):
        with db.opened(config) as store:
            row = decks.version(store, version_id)
            card = decks.card_row(store, version_id, card_id)
        with heavy:
            data = prints.preview(config, row, card, side)
        return Response(data, media_type="image/png")

    @app.post(f"{API}/versions/{{version_id}}/relink")
    def version_relink(version_id: int, body: Folders, response: Response):
        """Find the version's song and photo files that moved, in folders (default: the
        library)."""
        folders = [library.check(folder) for folder in body.folders] or \
            [folder for folder in library.folders if folder.is_dir()]
        with lock, db.opened(config) as store:
            row = decks.version(store, version_id)
            report = decks.check(store, row, refresh=row["status"] == decks.DRAFT)
            wanted = {card["content_hash"] for card in report["cards"] if card["song_problem"]}
            photo_ids = {p["photo_id"] for p in report["photos"]} | \
                {card["photo_id"] for card in report["cards"] if card["photo_id"]}
            gone = photos.gone(store, photo_ids)
            if not wanted and not gone:
                return {"report": {"songs": {"found": [], "missing": 0},
                                   "photos": {"found": [], "missing": 0}}}
            if runner.busy(version_id):
                raise Conflict("version.busy", "a task is working on this version: wait "
                               "until it is done", id=version_id)

            def task(job: jobs.Job) -> dict:
                def progress(done, total):
                    job.progress("looking", done, total)

                found = songs.relink(config, library, folders, wanted, progress,
                                     job.cancelled, lock) if wanted else []
                moved = photos.relink(config, library, folders, gone, progress,
                                      job.cancelled, lock) if gone else []
                return {"songs": {"found": found, "missing": len(wanted) - len(found)},
                        "photos": {"found": moved, "missing": len(gone) - len(moved)}}

            job = runner.submit("relink", task, version_id, missing=len(wanted) + len(gone))
        response.status_code = 202
        return {"job": job.as_dict()}

    # --- printing and downloads ---------------------------------------------------------

    @app.post(f"{API}/versions/{{version_id}}/print")
    def version_print(version_id: int, body: PrintRun, response: Response):
        unusable = config.base_url_unusable
        if unusable:
            raise UserError("print.base_url", f"base_url is {config.base_url}: {unusable}",
                            base_url=config.base_url)
        with lock, db.opened(config) as store:
            row = decks.version(store, version_id)
            if row["status"] != decks.COMMITTED:
                raise UserError("print.draft", "commit the draft first: its new cards get "
                                "their QR codes then")
            prints.choose(store, row, body.what, body.card_ids)  # says now what's wrong
            if runner.busy(version_id):
                raise Conflict("version.busy", "a task is working on this version: wait "
                               "until it is done", id=version_id)
            job = runner.submit("print", lambda job: prints.run(
                config, version_id, body.what, body.card_ids, job.progress), version_id,
                what=body.what, count=len(body.card_ids))
        response.status_code = 202
        return {"job": job.as_dict()}

    def print_folder(version_id: int, what: str) -> tuple[dict, dict, Path]:
        if what not in prints.WHATS:
            raise NotFound("print.what", "no such print run", what=what)
        with db.opened(config) as store:
            row = decks.version(store, version_id)
            deck = decks.deck(store, row["deck_id"])
        return deck, row, prints.folder_for(config, deck, row, what)

    @app.get(f"{API}/versions/{{version_id}}/files/{{what}}/{{name}}")
    def download(version_id: int, what: str, name: str, inline: bool = False):
        _deck, _row, folder = print_folder(version_id, what)
        if name not in {item["name"] for item in prints.files_in(folder)}:
            raise NotFound("print.no_file", f"no file {name} here", name=name)
        return FileResponse(folder / name, filename=name,
                            content_disposition_type="inline" if inline else "attachment",
                            headers={"Cache-Control": "no-cache"})

    @app.get(f"{API}/versions/{{version_id}}/zip/{{what}}")
    def download_zip(version_id: int, what: str):
        deck, row, _folder = print_folder(version_id, what)
        with zipping:
            out = prints.zip_of(config, deck, row, what)
        name = f"{deck['name']} - {decks.folder_name(row)}" + \
            ("" if what == "all" else f" - {what}") + ".zip"
        return FileResponse(out, filename=name, media_type="application/zip",
                            headers={"Cache-Control": "no-cache"})

    # --- photos -------------------------------------------------------------------------

    @app.put(f"{API}/photos/year")
    def photo_year(body: Years):
        with lock, db.opened(config) as store:
            ids = list(body.ids) + [photos.of_file(store, library, library.check(path))["photo_id"]
                                    for path in body.paths]
            changed = [photos.set_year(store, library, photo_id, body.year) for photo_id in ids]
            rematch_drafts(store, photo_ids=ids)
        return {"photos": changed}

    # --- tasks --------------------------------------------------------------------------

    @app.get(f"{API}/jobs")
    def job_list():
        return {"jobs": [job.as_dict() for job in runner.all()]}

    @app.get(f"{API}/jobs/{{job_id}}")
    def job_view(job_id: int):
        job = runner.get(job_id)
        if job is None:
            raise NotFound("job.not_found", f"there is no task {job_id}", id=job_id)
        return {"job": job.as_dict()}

    @app.post(f"{API}/jobs/{{job_id}}/cancel")
    def job_cancel(job_id: int):
        return {"cancelled": runner.cancel(job_id)}

    # --- the page -----------------------------------------------------------------------

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/admin/")

    @app.get("/admin", include_in_schema=False)
    def admin_root():
        return RedirectResponse("/admin/")

    @app.get("/admin/", include_in_schema=False)
    def index():
        return FileResponse(UI / "index.html", media_type="text/html")

    app.mount("/admin/static", StaticFiles(directory=UI), name="static")
    return app


def nearby(request: Request) -> bool:
    """Whether a request comes from this computer or a private network (home, VPN)."""
    try:
        address = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_private or address.is_loopback


# Behind a proxy on this computer (nginx), the browser's address is the last one the proxy
# adds to X-Forwarded-For: failed logins are logged with it, for fail2ban. Addresses a
# browser puts there itself come before it and don't count.
UVICORN_OPTIONS = {"proxy_headers": True, "forwarded_allow_ips": "127.0.0.1,::1",
                   "access_log": False}


def serve(config, host: str, port: int) -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if config.admin_login and auth.read_password(config.admin_password_file) is None:
        log.warning("no password is set: set one with 'hitstar-extended password'")
    if not config.admin_login:
        log.warning("admin_login is false: no password, so only this computer and private "
                    "networks can open the page")
    uvicorn.run(create_app(config), host=host, port=port, **UVICORN_OPTIONS)

