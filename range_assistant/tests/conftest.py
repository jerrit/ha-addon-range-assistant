import pytest


@pytest.fixture
def client(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("MQTT_ENABLED", "false")
    monkeypatch.setenv("RECALL_WATCH", "false")
    monkeypatch.delenv("OPTIONS_PATH", raising=False)
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client, data
