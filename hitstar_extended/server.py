"""The player website: the page behind each card's QR code.

Public routes, all under the card's secret token:
    GET  /c/{token}         the player page (shows nothing about the song)
    GET  /c/{token}/audio   the song without tags, Ogg as M4A (HEAD and Range work)
    POST /c/{token}/reveal  year, artist, title and the picture as a data URL
Everything else answers 404; the builder has no web routes.
"""

import argparse
import base64
import logging
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from . import audio, db, library, pictures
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


def create_app(config) -> FastAPI:
    with db.opened(config):  # create or check the database before the first request
        pass
    app = FastAPI(title="hitstar-extended", docs_url=None, redoc_url=None, openapi_url=None)

    def find_card(token: str) -> dict | None:
        if not TOKEN_RE.fullmatch(token):
            return None
        with db.opened(config) as store:
            return store.playable_card(token)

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
            path = audio.player_file(library.song_files(card["path"], config.music_folders),
                                     card["kind"], card["content_hash"], config.cache_dir)
        except (OSError, audio.AudioError) as exc:
            log.warning("card %s can't play: %s", card["card_number"], exc)
            return not_found("the song file is not in the music folders")
        return FileResponse(path, media_type=audio.MEDIA_TYPES[path.suffix[1:]],
                            headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/c/{token}/reveal")
    def reveal(token: str):
        card = find_card(token)
        if card is None:
            return not_found()
        picture = None
        if card["picture"]:
            folder = Path(card["picture_folder"] or config.pictures_folder).resolve()
            path = (folder / card["picture"]).resolve()
            try:
                if path.is_relative_to(folder):
                    data = base64.b64encode(pictures.display_jpeg(path)).decode("ascii")
                    picture = f"data:image/jpeg;base64,{data}"
            except OSError as exc:
                log.warning("card %s shows no picture: %s", card["card_number"], exc)
        return JSONResponse({"year": card["year"], "artist": card["artist"],
                             "title": card["title"], "picture": picture}, headers=HEADERS)

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(prog="hitstar-extended-server", description="hitstar-extended: the player website")
    parser.add_argument("--config", default="config.yaml", help="config file (config.yaml)")
    parser.add_argument("--host", default="0.0.0.0", help="address to listen on (0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="port (8000)")
    args = parser.parse_args()
    uvicorn.run(create_app(load_config(args.config)), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
