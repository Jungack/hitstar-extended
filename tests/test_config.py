import os
from pathlib import Path

import pytest

from hitstar_extended.config import Config, ConfigError, load_config
from tests.conftest import PROJECT


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("HITSTAR_EXTENDED_"):
            monkeypatch.delenv(name)


def write(tmp_path, text, name="config.yaml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_without_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = load_config(None)
    assert cfg.library_folders == [] and cfg.deck == ""
    assert cfg.db_path == tmp_path / "cards.db"
    assert cfg.cache_dir == tmp_path / "cache"
    assert cfg.output_dir == tmp_path / "output"
    assert cfg.admin_login is True and cfg.admin_password_file == tmp_path / "admin-password"
    settings = cfg.new_deck_settings()
    assert (settings.match, settings.year_fallback, settings.crop) == ("year", "nearest", "center")
    assert (settings.page, settings.duplex, settings.rows, settings.cols) == ("A4", "long-edge", 3, 2)
    assert cfg.db_backend == "sqlite" and cfg.db_port == 3306


def test_load_from_file(tmp_path):
    cfg = load_config(write(tmp_path,
        "library_folders: [/music, /photos]\ndb_path: /data/cards.db\n"
        "base_url: https://example.com/\npage: Letter\nduplex: short-edge\nrows: 4\ncols: 2\n"
        "margin_mm: 5\nspacing_mm: 2\nphoto_match: Random\nphoto_crop: smart\n"
        "admin_login: false\ndeck: Les tubes de la famille Dupont\n"))
    assert cfg.library_folders == [Path("/music"), Path("/photos")]
    assert (cfg.cache_dir, cfg.admin_password_file) == \
        (Path("/data/cache"), Path("/data/admin-password"))
    assert cfg.base_url == "https://example.com" and cfg.admin_login is False
    assert cfg.deck == "Les tubes de la famille Dupont"
    settings = cfg.new_deck_settings()
    assert (settings.page, settings.duplex, settings.rows, settings.match, settings.crop) == \
        ("Letter", "short-edge", 4, "random", "smart")


def test_settings_of_version_1_still_count(tmp_path):
    """A config of version 1 loads: its photo settings under their new names, the music
    and pictures folders for 'migrate', and the settings that went away are ignored."""
    cfg = load_config(write(tmp_path,
        "music_folders: [/music]\npictures_folder: /pics\npictures_by_year: false\n"
        "picture_any_year_fallback: true\npicture_crop: smart\npick_songs: true\n"
        "music_excludes: ['*Demo*']\npicture_excludes: ['Thumbs.db']\n"))
    assert (cfg.music_folders, cfg.pictures_folder) == ([Path("/music")], Path("/pics"))
    assert cfg.picture_excludes == ["Thumbs.db"]
    assert (cfg.photo_match, cfg.photo_year_fallback, cfg.photo_crop) == ("random", "any", "smart")
    cfg = load_config(write(tmp_path, "pictures_by_year: true\npicture_any_year_fallback: false\n"
                                      "photo_year_fallback: nearest\n"))
    assert (cfg.photo_match, cfg.photo_year_fallback) == ("year", "nearest")  # the new name wins


def test_relative_paths_count_from_the_config_folder(tmp_path, monkeypatch):
    folder = tmp_path / "site"
    folder.mkdir()
    monkeypatch.chdir(tmp_path)
    cfg = load_config(write(folder, "library_folders: [music, ~/photos]\n"
                                    "db_path: data/cards.db\noutput_dir: prints\n"))
    assert cfg.library_folders == [folder / "music", Path.home() / "photos"]
    assert cfg.db_path == folder / "data/cards.db"
    assert cfg.cache_dir == folder / "data/cache"
    assert cfg.output_dir == folder / "prints"
    assert load_config(write(folder, "cache_dir: /var/cache/cards\n")).cache_dir == \
        Path("/var/cache/cards")


def test_environment_overrides_the_file(tmp_path, monkeypatch):
    path = write(tmp_path, "base_url: http://from-file.example\npage: A4\n"
                           "library_folders: [/from/file]\n")
    monkeypatch.setenv("HITSTAR_EXTENDED_PAGE", "letter")
    monkeypatch.setenv("HITSTAR_EXTENDED_DB_PATH", "/srv/env.db")
    monkeypatch.setenv("HITSTAR_EXTENDED_LIBRARY_FOLDERS", "/media/disk:/var/opt/photos")
    monkeypatch.setenv("HITSTAR_EXTENDED_ADMIN_LOGIN", "no")
    monkeypatch.setenv("HITSTAR_EXTENDED_PICTURES_BY_YEAR", "no")
    monkeypatch.setenv("HITSTAR_EXTENDED_OUTPUT_DIR", "/var/opt/cards/output")
    cfg = load_config(path)
    assert cfg.page == "Letter"
    assert cfg.db_path == Path("/srv/env.db")
    assert cfg.library_folders == [Path("/media/disk"), Path("/var/opt/photos")]
    assert cfg.admin_login is False and cfg.photo_match == "random"
    assert cfg.output_dir == Path("/var/opt/cards/output")
    assert cfg.base_url == "http://from-file.example"


def test_unknown_settings_are_reported(tmp_path):
    with pytest.raises(ConfigError, match="card_width_cm"):
        load_config(write(tmp_path, "card_width_cm: 9\n"))


def test_missing_config_file_is_explained(tmp_path):
    with pytest.raises(ConfigError, match="config.example.yaml"):
        load_config(tmp_path / "missing.yaml")


@pytest.mark.parametrize("text", [
    "page: B5\n", "duplex: upside-down\n", "qr_error_correction: L\n", "card_w_cm: 0\n",
    "rows: 0\n", "margin_mm: -1\n", "corner_radius_mm: -1\n", "corner_radius_mm: 50\n",
    "jpg_dpi: 50\n", "output_format: png\n", "db_backend: postgres\n",
    "db_backend: mariadb\n", "db_backend: mariadb\ndb_user: cards\n",
    "rows: many\n", "admin_login: maybe\n", "pictures_by_year: sometimes\n",
    "photo_crop: faces\n", "photo_match: colour\n", "photo_year_fallback: later\n",
    "library_folders: 3\n",
    "base_url: cards.example.com\n", "base_url: ftp://cards.example.com\n",
    "base_url: https://cards.example.com/?x=1\n",
])
def test_invalid_settings_are_rejected(tmp_path, text):
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, text))


def test_one_library_folder_may_be_written_without_a_list(tmp_path):
    assert load_config(write(tmp_path, "library_folders: /one/folder\n")).library_folders == \
        [Path("/one/folder")]


def test_library_folders_must_be_full_paths():
    with pytest.raises(ConfigError, match="full path"):
        Config(library_folders=[Path("music")]).validate()


def test_library_folders_cannot_be_the_programs_own(tmp_path):
    text = f"db_path: {tmp_path}/data/cards.db\noutput_dir: {tmp_path}/output\n"
    for folder in (tmp_path / "output" / "Family", tmp_path / "data" / "cache"):
        with pytest.raises(ConfigError, match="hitstar-extended's own files"):
            load_config(write(tmp_path, f"{text}library_folders: [{folder}]\n"))
    assert load_config(write(tmp_path, f"{text}library_folders: [{tmp_path}]\n"))


def test_the_example_config_says_what_the_defaults_are():
    example, defaults = load_config(PROJECT / "config.example.yaml"), Config()
    assert example.library_folders == [Path.home() / "Music", Path.home() / "Pictures"]
    for name in ("photo_match", "photo_year_fallback", "photo_crop", "card_w_cm", "card_h_cm",
                 "page", "rows", "cols", "margin_mm", "spacing_mm", "corner_radius_mm",
                 "duplex", "qr_error_correction", "output_format", "jpg_dpi", "admin_login",
                 "db_backend", "deck"):
        assert getattr(example, name) == getattr(defaults, name), name


def test_mariadb_settings(tmp_path):
    cfg = load_config(write(tmp_path,
        "db_backend: MariaDB\ndb_host: db.internal\ndb_port: 3307\ndb_user: cards\n"
        "db_password: secret\ndb_name: hitstar_extended\ndb_socket: /run/mysqld/mysqld.sock\n"))
    assert (cfg.db_backend, cfg.db_host, cfg.db_port) == ("mariadb", "db.internal", 3307)
    assert (cfg.db_user, cfg.db_name) == ("cards", "hitstar_extended")
    assert cfg.db_socket == "/run/mysqld/mysqld.sock"


def test_grid_must_fit_on_the_page(tmp_path):
    with pytest.raises(ConfigError, match="need 285 x 195 mm"):
        load_config(write(tmp_path, "cols: 3\n"))  # 3 x 85 mm + spacing + margins > 210 mm
    cfg = load_config(write(tmp_path, "cols: 3\npage: grid\n"))
    assert cfg.new_deck_settings().page_size_mm == pytest.approx((285.0, 195.0))


def test_base_url_with_path_and_addresses_phones_cannot_open():
    cfg = Config(base_url="https://cards.home.arpa/party")
    cfg.validate()
    assert cfg.base_url_unusable is None
    assert Config(base_url="https://myexample.com").base_url_unusable is None
    for url in ("http://localhost:8000", "http://127.0.0.1:8000", "http://box.local"):
        assert Config(base_url=url).base_url_unusable == "phones can't open that address"
    for url in ("https://cards.example.com", "https://example.org/cards", "http://cards.test"):
        assert "example address" in Config(base_url=url).base_url_unusable
