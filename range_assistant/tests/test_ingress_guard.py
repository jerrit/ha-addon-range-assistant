"""Only Home Assistant's ingress proxy may talk to the add-on."""

from pathlib import Path

from fastapi.testclient import TestClient

from app import ingress_guard
from app.main import create_app


def _client(tmp_path, monkeypatch, peer):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MQTT_ENABLED", "false")
    monkeypatch.setenv("RECALL_WATCH", "false")
    return TestClient(ingress_guard.wrap(create_app()), client=(peer, 50000))


def test_other_containers_are_refused(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, "172.30.33.11") as http:
        for path in ("/", "/api/health", "/api/firearms", "/static/js/app.js"):
            response = http.get(path)
            assert response.status_code == 403, path
            assert "Home Assistant sidebar" in response.text


def test_forwarded_for_cannot_fake_the_proxy(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, "172.30.33.11") as http:
        response = http.get("/api/firearms", headers={"X-Forwarded-For": ingress_guard.INGRESS_PROXY})
        assert response.status_code == 403


def test_ingress_proxy_is_served_and_its_headers_apply(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, ingress_guard.INGRESS_PROXY) as http:
        assert http.get("/api/firearms").status_code == 200
        response = http.post(
            "/api/pin/unlock",
            json={"pin": ""},
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.168.0.10"},
        )
        assert response.status_code == 200


def test_enabled_flag(monkeypatch):
    monkeypatch.delenv("INGRESS_ONLY", raising=False)
    assert not ingress_guard.enabled()
    monkeypatch.setenv("INGRESS_ONLY", "1")
    assert ingress_guard.enabled()
    monkeypatch.setenv("INGRESS_ONLY", "0")
    assert not ingress_guard.enabled()


def test_run_sh_turns_the_guard_on():
    run = (Path(__file__).resolve().parents[1] / "run.sh").read_text()
    assert 'INGRESS_ONLY="${INGRESS_ONLY:-1}"' in run
    assert "--no-proxy-headers" in run
    assert "forwarded-allow-ips='*'" not in run
