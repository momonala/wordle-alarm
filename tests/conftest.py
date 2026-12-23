import pytest

from src import push
from src import today


@pytest.fixture(autouse=True)
def files_in_tmp_path(tmp_path, monkeypatch):
    monkeypatch.setattr(today, "TODAY_PATH", tmp_path / "cache" / "today.json")
    monkeypatch.setattr(push, "DEVICE_TOKEN_PATH", tmp_path / "data" / "push_device_token")
