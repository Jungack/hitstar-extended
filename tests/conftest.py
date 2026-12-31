import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from hitstar_extended import db, framing
from hitstar_extended.config import Config
from tests.helpers import TEST_DATA, writable_copy

PROJECT = Path(__file__).resolve().parents[1]
# Playwright's browser lives in the project (installed with
# PLAYWRIGHT_BROWSERS_PATH=.venv/playwright-browsers uv run playwright install --only-shell chromium).
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(PROJECT / ".venv" / "playwright-browsers"))

MARIADB = PROJECT / ".tools" / "mariadb"
MODELS = PROJECT / ".tools" / "cache"  # smart cropping's model files go into models/ here


def make_config(tmp_path, library=TEST_DATA, **settings) -> Config:
    """An SQLite config whose library is the (read-only) test data, or another folder."""
    values = {"library_folders": [Path(library)], "db_path": tmp_path / "cards.db",
              "output_dir": tmp_path / "output", "base_url": "https://cards.home.arpa"}
    values.update(settings)
    config = Config(**values)
    config.validate()
    return config


@pytest.fixture
def library(tmp_path) -> Path:
    """A writable copy of the test data: music/, music-later/ and pictures/."""
    return writable_copy(TEST_DATA, tmp_path / "library")


@pytest.fixture(scope="session")
def people_models() -> Path:
    """The folder with smart cropping's two model files, downloaded into .tools/ the first
    time (about 36 MB). Tests that need them skip when that can't be done."""
    try:
        for name in framing.MODELS:
            framing.model_file(name, MODELS)
    except framing.FramingError as exc:
        pytest.skip(f"no models for smart cropping: {exc}")
    return framing.model_folder(MODELS)


@pytest.fixture
def people_cache(tmp_path, people_models) -> Path:
    """An empty cache folder that has the models."""
    cache = tmp_path / "cache"
    cache.mkdir(exist_ok=True)
    (cache / "models").symlink_to(people_models, target_is_directory=True)
    return cache


@pytest.fixture(scope="session")
def mariadb_socket():
    """A throwaway MariaDB server for the whole test run, with all its files in .tools/."""
    usr = MARIADB / "root" / "usr"
    if not (usr / "sbin" / "mariadbd").is_file():
        pytest.skip("MariaDB is not unpacked in .tools/mariadb: run scripts/fetch-mariadb.sh")
    run = Path(tempfile.mkdtemp(prefix="run-", dir=MARIADB))
    socket = run / "mysqld.sock"
    server = None
    try:
        (run / "tmp").mkdir()
        subprocess.run([usr / "bin" / "mariadb-install-db", "--no-defaults", f"--basedir={usr}",
                        f"--datadir={run / 'data'}", "--auth-root-authentication-method=normal",
                        "--skip-test-db"], check=True, capture_output=True)
        server = subprocess.Popen(
            [usr / "sbin" / "mariadbd", "--no-defaults", f"--datadir={run / 'data'}",
             f"--socket={socket}", "--skip-networking", f"--pid-file={run / 'mysqld.pid'}",
             f"--tmpdir={run / 'tmp'}", f"--lc-messages-dir={usr / 'share' / 'mysql'}",
             f"--log-error={run / 'error.log'}"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _wait_for_mariadb(socket, server, run)
        yield str(socket)
    finally:
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=60)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
        shutil.rmtree(run, ignore_errors=True)


def _wait_for_mariadb(socket, server, run, timeout=60):
    import pymysql
    deadline = time.monotonic() + timeout
    while True:
        if server.poll() is not None:
            log = (run / "error.log").read_text(errors="replace")[-2000:]
            raise RuntimeError(f"MariaDB did not start:\n{log}")
        try:
            pymysql.connect(unix_socket=str(socket), user="root").close()
            return
        except pymysql.err.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def _mariadb(socket, sql):
    import pymysql
    conn = pymysql.connect(unix_socket=socket, user="root", autocommit=True)
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def use_mariadb(request, config) -> Config:
    """Point config at a fresh MariaDB database, dropped after the test."""
    socket = request.getfixturevalue("mariadb_socket")
    name = "test_" + uuid.uuid4().hex[:16]
    _mariadb(socket, f"CREATE DATABASE {name} CHARACTER SET utf8mb4 COLLATE utf8mb4_bin")
    request.addfinalizer(lambda: _mariadb(socket, f"DROP DATABASE {name}"))
    config.db_backend, config.db_socket = "mariadb", socket
    config.db_user, config.db_name = "root", name
    config.validate()
    return config


@pytest.fixture(params=["sqlite", "mariadb"])
def config(request, tmp_path, library) -> Config:
    """A config on a writable copy of the test data, once with SQLite and once with a fresh
    MariaDB database."""
    config = make_config(tmp_path, library)
    if request.param == "mariadb":
        use_mariadb(request, config)
    return config


@pytest.fixture
def store(config):
    with db.opened(config) as store:
        yield store
