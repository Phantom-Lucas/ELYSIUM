import importlib.util
from pathlib import Path

import pytest


def helper():
    path = Path(__file__).resolve().parents[2] / "scripts/configure_steam.py"
    spec = importlib.util.spec_from_file_location("steam_configuration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_single_site_configuration_preserves_secrets(tmp_path, monkeypatch):
    config = helper()
    monkeypatch.setattr(config, "ROOT", tmp_path)
    path = tmp_path / ".env"
    values = config.prepare_profile(path)
    assert values["APP_MODE"] == "unified" and values["POSTGRES_DB"] == "elysium"
    assert values["COMPOSE_PROJECT_NAME"] == "elysium" and values["WEB_PORT"] == "8080"
    assert values["PUBLIC_BASE_URL"] == "http://localhost:8080"
    assert len(values["SESSION_SECRET"]) >= 32 and values["STEAM_WEB_API_KEY"] == ""
    values["STEAM_WEB_API_KEY"] = "local-test-key-not-a-real-secret"
    config.write_profile(path, values)
    again = config.prepare_profile(path)
    assert again == values


def test_consolidation_keeps_old_database_and_rejects_outside_workspace(tmp_path, monkeypatch):
    config = helper()
    monkeypatch.setattr(config, "ROOT", tmp_path)
    path = tmp_path / ".env"
    source = "APP_MODE=demo\nPOSTGRES_DB=elysium_demo\n"
    path.write_text(source)
    values = config.prepare_profile(path)
    assert values["APP_MODE"] == "unified" and values["POSTGRES_DB"] == "elysium_demo"
    assert path.read_text() == source
    with pytest.raises(ValueError):
        config.prepare_profile(tmp_path.parent / ".env.outside")
