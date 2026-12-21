from pathlib import Path

import pytest

from hitstar_extended.config import Config, ConfigError, load_config


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    import os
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
    assert (cfg.page, cfg.duplex, cfg.rows, cfg.cols) == ("A4", "long-edge", 3, 2)
    assert (cfg.card_w_cm, cfg.card_h_cm, cfg.corner_radius_mm) == (8.5, 5.5, 3.0)
    assert cfg.db_backend == "sqlite" and cfg.db_port == 3306
    assert cfg.picture_any_year_fallback is False and cfg.music_excludes == []
    assert cfg.pick_songs is False
    assert cfg.pictures_by_year is True
    assert cfg.db_path == tmp_path / "cards.db"
    assert cfg.cache_dir == tmp_path / "cache"
    assert cfg.output_dir == tmp_path / "output"
    assert cfg.deck == "default"


def test_the_default_deck_can_have_any_deck_name(tmp_path, monkeypatch):
    cfg = load_config(write(tmp_path, "deck: Les tubes de la famille Dupont\n"))
    assert cfg.deck == "Les tubes de la famille Dupont"
    monkeypatch.setenv("HITSTAR_EXTENDED_DECK", "Noël 2026")
    assert load_config(write(tmp_path, "deck: other\n")).deck == "Noël 2026"


def test_load_from_file(tmp_path):
    cfg = load_config(write(tmp_path,
        "music_folders: [/music, /more]\npictures_folder: /pics\ndb_path: /data/cards.db\n"
        "base_url: https://example.com/\npage: Letter\nduplex: short-edge\nrows: 4\ncols: 2\n"
        "margin_mm: 5\nspacing_mm: 2\n"
        "music_excludes: ['*Demo*']\npicture_excludes: ['bad*', 'Thumbs.db']\n"))
    assert cfg.music_folders == [Path("/music"), Path("/more")]
    assert cfg.pictures_folder == Path("/pics")
    assert cfg.cache_dir == Path("/data/cache")
    assert (cfg.page, cfg.duplex, cfg.rows, cfg.cols) == ("Letter", "short-edge", 4, 2)
    assert cfg.base_url == "https://example.com"
    assert cfg.music_excludes == ["*Demo*"]
    assert cfg.picture_excludes == ["bad*", "Thumbs.db"]


def test_relative_paths_count_from_the_config_folder(tmp_path, monkeypatch):
    folder = tmp_path / "site"
    folder.mkdir()
    monkeypatch.chdir(tmp_path)
    cfg = load_config(write(folder, "music_folders: [music]\npictures_folder: pics\n"
                                    "db_path: data/cards.db\noutput_dir: prints\n"))
    assert cfg.music_folders == [folder / "music"]
    assert cfg.pictures_folder == folder / "pics"
    assert cfg.db_path == folder / "data/cards.db"
    assert cfg.cache_dir == folder / "data/cache"
    assert cfg.output_dir == folder / "prints"
    cfg = load_config(write(folder, "cache_dir: /var/cache/cards\n"))
    assert cfg.cache_dir == Path("/var/cache/cards")
    assert cfg.output_dir == folder / "output"


def test_environment_overrides_the_file(tmp_path, monkeypatch):
    path = write(tmp_path, "base_url: http://from-file.example\npage: A4\n")
    monkeypatch.setenv("HITSTAR_EXTENDED_PAGE", "Letter")
    monkeypatch.setenv("HITSTAR_EXTENDED_DB_PATH", "/srv/env.db")
    monkeypatch.setenv("HITSTAR_EXTENDED_MUSIC_FOLDERS", "/a:/b")
    monkeypatch.setenv("HITSTAR_EXTENDED_PICTURE_EXCLUDES", "bad*, *.tmp")
    monkeypatch.setenv("HITSTAR_EXTENDED_PICTURE_ANY_YEAR_FALLBACK", "yes")
    monkeypatch.setenv("HITSTAR_EXTENDED_PICTURE_CROP", "Smart")
    monkeypatch.setenv("HITSTAR_EXTENDED_PICTURES_BY_YEAR", "no")
    monkeypatch.setenv("HITSTAR_EXTENDED_OUTPUT_DIR", "/var/opt/cards/output")
    cfg = load_config(path)
    assert cfg.page == "Letter"
    assert cfg.db_path == Path("/srv/env.db")
    assert cfg.music_folders == [Path("/a"), Path("/b")]
    assert cfg.picture_excludes == ["bad*", "*.tmp"]
    assert cfg.picture_any_year_fallback is True
    assert cfg.picture_crop == "smart"
    assert cfg.pictures_by_year is False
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
    "rows: many\n", "picture_any_year_fallback: maybe\n", "pictures_by_year: sometimes\n", "picture_crop: faces\n",
    "base_url: cards.example.com\n", "base_url: ftp://cards.example.com\n",
    "base_url: https://cards.example.com/?x=1\n",
])
def test_invalid_settings_are_rejected(tmp_path, text):
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, text))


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
    assert cfg.page_size_mm == pytest.approx((285.0, 195.0))


def test_base_url_with_path_and_addresses_phones_cannot_open():
    cfg = Config(base_url="https://cards.home.arpa/party")
    cfg.validate()
    assert cfg.base_url_unusable is None
    assert Config(base_url="https://myexample.com").base_url_unusable is None
    for url in ("http://localhost:8000", "http://127.0.0.1:8000", "http://box.local"):
        assert Config(base_url=url).base_url_unusable == "phones can't open that address"
    for url in ("https://cards.example.com", "https://example.org/cards", "http://cards.test"):
        assert "example address" in Config(base_url=url).base_url_unusable
