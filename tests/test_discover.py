"""Export discovery: Google Drive for Desktop mirror, Downloads, and the env override."""

import json
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from fbarchive import discover as d
from fbarchive.cli import main


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    monkeypatch.delenv(d.EXPORT_ENV, raising=False)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "home"


def mkdirs(*paths: Path) -> None:
    for p in paths:
        p.mkdir(parents=True)


@pytest.fixture
def drive(home: Path) -> Path:
    return home / "Library" / "CloudStorage" / "GoogleDrive-someone@example.com" / "My Drive"


def test_finds_meta_folder_in_google_drive(home, drive):
    mkdirs(drive / "meta-2026-Sep-09" / "facebook-someone-2026-09-10")
    assert d.candidates(home) == [drive / "meta-2026-Sep-09"]


def test_finds_drive_under_localized_my_drive(home):
    drive = home / "Library" / "CloudStorage" / "GoogleDrive-someone@example.com" / "Mon Drive"
    mkdirs(drive / "meta-2026-Sep-09" / "facebook-someone-2026-09-10")
    assert d.candidates(home) == [drive / "meta-2026-Sep-09"]


def test_skips_instagram_only_meta_folder(home, drive):
    mkdirs(drive / "meta-2026-Sep-09" / "instagram-someone-2026-09-10")
    assert d.candidates(home) == []


def test_finds_unzipped_export_in_downloads(home):
    mkdirs(home / "Downloads" / "facebook-someone-2026-09-10")
    assert d.candidates(home) == [home / "Downloads" / "facebook-someone-2026-09-10"]


def test_env_override_wins(home, drive, tmp_path, monkeypatch):
    mkdirs(drive / "meta-2026-Sep-09" / "facebook-someone-2026-09-10", tmp_path / "elsewhere")
    monkeypatch.setenv(d.EXPORT_ENV, str(tmp_path / "elsewhere"))
    assert d.discover(home) == [tmp_path / "elsewhere"]


def test_unfilled_extension_setting_is_unset(home, monkeypatch):
    mkdirs(home / "Downloads" / "facebook-someone")
    monkeypatch.setenv(d.EXPORT_ENV, "${user_config.export_dir}")
    assert d.discover(home) == [home / "Downloads" / "facebook-someone"]


def test_missing_env_folder_is_an_error(home, tmp_path, monkeypatch):
    monkeypatch.setenv(d.EXPORT_ENV, str(tmp_path / "missing"))
    with pytest.raises(click.ClickException, match="extension's settings"):
        d.discover(home)


def test_zip_only_says_to_unzip(home):
    mkdirs(home / "Downloads")
    (home / "Downloads" / "facebook-someone.zip").write_bytes(b"")
    with pytest.raises(click.ClickException, match="unzip"):
        d.discover(home)


def test_nothing_found_names_google_drive_for_desktop(home):
    with pytest.raises(click.ClickException, match="Google Drive for Desktop"):
        d.discover(home)


def test_import_without_path_uses_env(export, tmp_path, monkeypatch):
    monkeypatch.setenv(d.EXPORT_ENV, str(export))
    db = tmp_path / "auto.db"
    out = CliRunner().invoke(main, ["--db", str(db), "import", "--json"]).output
    # The fixture is a folder holding one `facebook-*` export.
    assert Path(json.loads(out)["exports"][0]["export"]).parent == export.resolve()


def test_read_without_index_names_import(tmp_path):
    result = CliRunner().invoke(main, ["--db", str(tmp_path / "none.db"), "search", "x"])
    assert "fbarchive import" in result.output
