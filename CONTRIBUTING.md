# Contributing

Bug reports, ideas and pull requests are welcome.

## Reporting a bug

Open an issue with:

- the command you ran, and the settings you changed in `config.yaml` (leave out passwords
  and your server's address);
- what happened, with the program's full output, and what you expected;
- your Linux distribution and the output of `uv --version`.

Please don't attach your music or your photos. If one file causes the problem, describe it
(format, tags), or make a small test file that shows the problem.

For security problems, follow [SECURITY.md](SECURITY.md) instead of opening an issue.

## Setting up

```bash
uv sync
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/playwright-browsers \
    uv run playwright install --only-shell chromium
uv run pytest
uv run ruff check
```

The README's [Development](README.md#development) section explains the optional MariaDB
tests and the model files for smart cropping.

## Pull requests

- Keep each pull request to one change. Describe what it changes for the people who use
  the program.
- Add or update tests. Tests use only the made-up songs and pictures in `test-data/`.
  Never add real music, or photos of real people. The one exception is public-domain
  pictures with a note on their source, like `tests/photos/README.md`.
- Run `uv run pytest` and `uv run ruff check` before you push.
- Printed cards must keep working. Don't change what a QR code holds, how card codes are
  made, or the player's addresses, unless old cards keep playing.
- When behaviour changes, update the README. Add a line to `CHANGELOG.md`, under a heading
  `## Unreleased` at the top.

By contributing, you agree that your contributions are licensed under the
[MIT License](LICENSE).
