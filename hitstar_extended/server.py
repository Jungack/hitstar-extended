"""The player website: the page behind each card's QR code.

Public routes, all under the card's secret token:
    GET  /c/{token}         the player page (shows nothing about the song)
    GET  /c/{token}/audio   the song without tags, Ogg as M4A (HEAD and Range work)
    POST /c/{token}/reveal  year, artist, title and the photo as a data URL
Everything else answers 404. A card plays when a committed version of its deck has it,
so the printed cards of every version keep working; Reveal shows the card as the newest
of those versions has it. The admin page is another program (admin.py): this one only
reads the database and the files.
"""

import argparse
import base64
import logging
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from . import audio, db, photos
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


def serve(config, host: str, port: int) -> None:
    import uvicorn

    uvicorn.run(create_app(config), host=host, port=port)


def main() -> None:
    """hitstar-extended-server: the player, as in version 1 ('hitstar-extended serve')."""
    parser = argparse.ArgumentParser(prog="hitstar-extended-server",
                                     description="hitstar-extended: the player website")
    parser.add_argument("--config", default="config.yaml", help="config file (config.yaml)")
    parser.add_argument("--host", default="0.0.0.0", help="address to listen on (0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="port (8000)")
    args = parser.parse_args()
    serve(load_config(args.config), args.host, args.port)


if __name__ == "__main__":
    main()
