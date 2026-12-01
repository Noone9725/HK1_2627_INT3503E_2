import os
import sys

# Đảm bảo import được app.py từ thư mục gốc của bài thực hành 1
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
from app import app


@pytest.fixture()
def client():
    app.config.update({"TESTING": True})
    with app.test_client() as test_client:
        yield test_client


def test_healthz_returns_200(client):
    """Kiểm tra liveness endpoint GET /healthz trả 200 OK theo yêu cầu TH 4.1."""
    resp = client.get("/healthz")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "ok"


def test_readyz_returns_200_when_ready(client, monkeypatch):
    """Kiểm tra readiness endpoint GET /readyz phục vụ deploy script & rollback."""
    monkeypatch.setenv("APP_READY", "true")
    resp = client.get("/readyz")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ready"


def test_readyz_returns_503_when_not_ready(client, monkeypatch):
    """Kiểm tra GET /readyz trả 503 khi phụ thuộc thiết yếu chưa sẵn sàng."""
    monkeypatch.setenv("APP_READY", "false")
    resp = client.get("/readyz")
    assert resp.status_code == 503
    assert resp.get_json()["status"] == "not_ready"
