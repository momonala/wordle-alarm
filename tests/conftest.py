import pytest

from src import settings
from src import today


@pytest.fixture(autouse=True)
def files_in_tmp_path(tmp_path, monkeypatch):
    monkeypatch.setattr(today, "TODAY_PATH", tmp_path / "cache" / "today.json")
    monkeypatch.setattr(settings, "SETTINGS_PATH", tmp_path / "data" / "settings.json")
