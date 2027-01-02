"""The website: the player behind each card's QR code, and the admin page.

The player's routes, all under the card's secret token:
    GET  /c/{token}         the player page (shows nothing about the song)
    GET  /c/{token}/audio   the song without tags, Ogg as M4A (HEAD and Range work)
    POST /c/{token}/reveal  year, artist, title and the photo as a data URL
A card plays when a committed version of its deck has it, so the printed cards of every
version keep working; Reveal shows the card as the newest of those versions has it.
These routes only read the database and the files.

/admin and everything under it is the admin page (admin.py), behind its password, unless
it is turned off (--no-admin). Everything else answers 404. One program serves both, on
one port.
"""

import argparse
import base64
import logging
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from . import audio, auth, db, photos
from .config import load_config

TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")
PAGE = Path(__file__).with_name("player.html").read_text(encoding="utf-8")
NOT_FOUND_PAGE = ("<!doctype html><meta charset='utf-8'><meta name='viewport' "
                  "content='width=device-width, initial-scale=1'><title>Music card</title>"
                  "<p style='font:18px system-ui;text-align:center;margin-top:30vh'>"
                  "This card doesn't exist (any more).</p>")
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                               "style-src 'unsafe-inline'; img-src data:; media-src 'self'; "
                               "connect-src 'self'; base-uri 'none'; form-action 'none'; "
                               "frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
log = logging.getLogger("hitstar_extended.server")


def playable_card(store, token: str) -> dict | None:
    """The card behind a QR code with its song file, as the newest committed version that
    has it shows it; None when no committed version has it."""
    card = store.one("SELECT c.card_id, c.card_number, c.content_hash, s.path, s.kind "
                     "FROM cards c JOIN songs s ON s.content_hash = c.content_hash "
                     "WHERE c.token = ?", (token,))
    if card is None:
        return None
    shown = store.one("SELECT vc.year, vc.artist, vc.title, p.path AS photo FROM version_cards "
                      "vc JOIN versions v ON v.version_id = vc.version_id LEFT JOIN photos p "
                      "ON p.photo_id = vc.photo_id WHERE vc.card_id = ? AND v.status = "
                      "'committed' ORDER BY v.number DESC LIMIT 1", (card["card_id"],))
    return {**card, **shown} if shown else None


def create_app(config) -> FastAPI:
    with db.opened(config):  # create or check the database before the first request
        pass
    app = FastAPI(title="hitstar-extended", docs_url=None, redoc_url=None, openapi_url=None)

    def find_card(token: str) -> dict | None:
        if not TOKEN_RE.fullmatch(token):
            return None
        with db.opened(config) as store:
            return playable_card(store, token)

    def not_found(message: str = "no such card") -> JSONResponse:
        return JSONResponse({"error": message}, status_code=404, headers=HEADERS)

    @app.get("/c/{token}")
    def page(token: str):
        card = find_card(token)
        if card is None:
            return HTMLResponse(NOT_FOUND_PAGE, status_code=404, headers=HEADERS)
        html = PAGE.replace("{{token}}", token).replace("{{number}}", str(card["card_number"]))
        return HTMLResponse(html, headers=HEADERS)

    @app.api_route("/c/{token}/audio", methods=["GET", "HEAD"])
    def song(token: str):
        card = find_card(token)
        if card is None:
            return not_found()
        try:
            path = audio.player_file([Path(card["path"])], card["kind"], card["content_hash"],
                                     config.cache_dir)
        except (OSError, audio.AudioError) as exc:
            log.warning("card %s can't play: %s", card["card_number"], exc)
            return not_found("the song file is missing")
        return FileResponse(path, media_type=audio.MEDIA_TYPES[path.suffix[1:]],
                            headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/c/{token}/reveal")
    def reveal(token: str):
        card = find_card(token)
        if card is None:
            return not_found()
        picture = None
        if card["photo"]:
            try:
                data = base64.b64encode(photos.display_jpeg(Path(card["photo"]))).decode("ascii")
                picture = f"data:image/jpeg;base64,{data}"
            except OSError as exc:
                log.warning("card %s shows no photo: %s", card["card_number"], exc)
        return JSONResponse({"year": card["year"], "artist": card["artist"],
                             "title": card["title"], "picture": picture}, headers=HEADERS)

    return app


class Site:
    """The player, with the admin page under /admin: requests to /admin and below go to
    the admin page, all others (and the server's start and stop) to the player."""

    def __init__(self, player: FastAPI, admin_page: FastAPI | None = None):
        self.player, self.admin = player, admin_page

    async def __call__(self, scope, receive, send):
        if self.admin is not None and scope["type"] == "http" and is_admin(scope["path"]):
            await self.admin(scope, receive, send)
        else:
            await self.player(scope, receive, send)


def is_admin(path: str) -> bool:
    return path == "/admin" or path.startswith("/admin/")


def create_site(config, admin_page: bool = True) -> Site:
    """The player and, unless admin_page is false, the admin page."""
    if not admin_page:
        return Site(create_app(config))
    from . import admin  # only when it is served: it needs more memory than the player

    return Site(create_app(config), admin.create_app(config))


# Behind a proxy on this computer (nginx), the browser's address is the last one the proxy
# adds to X-Forwarded-For: the admin page logs failed logins with it, for fail2ban.
# Addresses a browser puts there itself come before it and don't count.
UVICORN_OPTIONS = {"proxy_headers": True, "forwarded_allow_ips": "127.0.0.1,::1"}


class PlayerRequestsOnly(logging.Filter):
    """Keeps the admin page's requests out of the access log: a page of thumbnails alone
    asks for hundreds of them. The player's requests stay, as they always were."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        path = args[2] if len(args) > 2 and isinstance(args[2], str) else ""
        return not is_admin(path.split("?", 1)[0])


def serve(config, host: str, port: int, admin_page: bool = True) -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if admin_page and not config.admin_login:
        log.warning("admin_login is false: the admin page asks for no password, so it "
                    "answers only this computer and private networks")
    elif admin_page and auth.read_password(config.admin_password_file) is None:
        log.warning("the admin page has no password yet: set one with "
                    "'hitstar-extended password'")
    settings = uvicorn.Config(create_site(config, admin_page), host=host, port=port,
                              **UVICORN_OPTIONS)
    logging.getLogger("uvicorn.access").addFilter(PlayerRequestsOnly())
    uvicorn.Server(settings).run()


def main() -> None:
    """hitstar-extended-server: the same as 'hitstar-extended serve'."""
    parser = argparse.ArgumentParser(prog="hitstar-extended-server",
                                     description="hitstar-extended: the player website and "
                                                 "the admin page")
    parser.add_argument("--config", default="config.yaml", help="config file (config.yaml)")
    parser.add_argument("--host", default="0.0.0.0", help="address to listen on (0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="port (8000)")
    parser.add_argument("--no-admin", action="store_true",
                        help="only the player: no admin page under /admin")
    args = parser.parse_args()
    serve(load_config(args.config), args.host, args.port, admin_page=not args.no_admin)


if __name__ == "__main__":
    main()
