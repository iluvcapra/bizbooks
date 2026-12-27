"""App-level INI configuration (app.core.config).

The autouse conftest fixture points XDG_CONFIG_HOME at a per-test
directory, so these tests never touch the user's real config file.
"""

from __future__ import annotations

from pathlib import Path

from app.core.config import config_path, last_document, set_last_document


def test_last_document_absent_without_config():
    assert last_document() is None


def test_set_and_read_round_trip(tmp_path):
    set_last_document(tmp_path / "ledger.books")
    assert last_document() == str((tmp_path / "ledger.books").resolve())


def test_set_overwrites_previous(tmp_path):
    set_last_document(tmp_path / "a.books")
    set_last_document(tmp_path / "b.books")
    assert last_document() == str((tmp_path / "b.books").resolve())


def test_config_file_is_ini(tmp_path):
    """The saved config is a plain INI file."""
    path = str((tmp_path / "ledger.books").resolve())
    set_last_document(path)

    text = config_path().read_text(encoding="utf-8")
    assert "[Main]" in text
    assert f"last_document = {path}" in text


def test_relative_path_is_stored_resolved(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    set_last_document("ledger.books")
    assert last_document() == str((tmp_path / "ledger.books").resolve())


def test_malformed_config_is_ignored():
    """A config file that is not valid INI reads as no config at all."""
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text("not an ini file at all\n", encoding="utf-8")
    assert last_document() is None


def test_config_path_honors_xdg_config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "custom"))
    assert config_path() == tmp_path / "custom" / "BizBooks" / "config.ini"


def test_config_path_falls_back_to_home(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert config_path() == Path.home() / ".config" / "BizBooks" / "config.ini"