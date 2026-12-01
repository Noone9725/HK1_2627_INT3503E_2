import os
import sys

import pytest

BT1_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REPO_ROOT = os.path.abspath(os.path.join(BT1_DIR, "..", ".."))
sys.path.insert(0, BT1_DIR)

from app import app


@pytest.fixture()
def client():
    app.config.update({"TESTING": True})
    with app.test_client() as test_client:
        yield test_client


def test_healthz_and_readyz(client, monkeypatch):
    """Kiểm tra liveness /healthz (kèm git_sha) và readiness /readyz."""
    monkeypatch.setenv("GIT_SHA", "abc1234sha")
    r_health = client.get("/healthz")
    assert r_health.status_code == 200
    assert r_health.get_json() == {"status": "ok", "git_sha": "abc1234sha"}

    r_ready = client.get("/readyz")
    assert r_ready.status_code == 200
    assert r_ready.get_json()["status"] == "ready"


def test_tasks_api_crud_basic(client):
    """Kiểm tra tạo và liệt kê task trên Flask API."""
    r_bad = client.post("/api/tasks", json={"title": ""})
    assert r_bad.status_code == 400

    r_create = client.post("/api/tasks", json={"title": "Deploy bằng Git SHA"})
    assert r_create.status_code == 201
    created = r_create.get_json()
    assert created["title"] == "Deploy bằng Git SHA"
    assert created["done"] is False

    r_list = client.get("/api/tasks")
    assert r_list.status_code == 200
    items = r_list.get_json()["items"]
    assert any(t["id"] == created["id"] for t in items)


def test_dockerfile_and_github_workflow_sha_tag():
    """Đảm bảo Dockerfile multi-stage non-root và workflow .github/workflows/*.yml tag bằng git SHA."""
    dockerfile_path = os.path.join(BT1_DIR, "Dockerfile")
    workflow_path = os.path.join(REPO_ROOT, ".github", "workflows", "w10-bt1-ci.yml")

    assert os.path.isfile(dockerfile_path), "Thiếu Dockerfile trong W10/bt1_cicd"
    assert os.path.isfile(workflow_path), "Thiếu workflow tại .github/workflows/w10-bt1-ci.yml"

    with open(dockerfile_path, encoding="utf-8") as f:
        df = f.read()
    assert "FROM python:3.12-slim AS build" in df
    assert "USER 65532:65532" in df
    assert "gunicorn" in df

    with open(workflow_path, encoding="utf-8") as f:
        wf = f.read()
    # Phải hạ chữ thường tên repo cho ghcr.io và gắn tag bằng git SHA
    assert "GITHUB_SHA" in wf or "github.sha" in wf
    assert "ghcr.io/" in wf
    assert "packages: write" in wf
