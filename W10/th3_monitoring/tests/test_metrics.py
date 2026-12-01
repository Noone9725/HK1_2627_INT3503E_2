import os
import sys

import pytest

TH3_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, TH3_DIR)

from app import app


@pytest.fixture()
def client():
    app.config.update({"TESTING": True})
    with app.test_client() as test_client:
        yield test_client


def test_orders_and_health_endpoints(client):
    """Kiểm tra POST /orders trả 201 và GET /health trả 200 ok theo Slide 18."""
    r_order = client.post("/orders")
    assert r_order.status_code == 201
    assert r_order.get_json() == {"id": 42}

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.get_data(as_text=True) == "ok"


def test_red_metrics_exposed_and_cardinality_bounded(client):
    """Kiểm tra /metrics xuất đủ bộ RED (Rate, Error, Duration histogram) và chặn bùng nổ nhãn."""
    client.post("/orders")
    client.get("/health")
    # Gửi 2 đường dẫn 404 ngẫu nhiên để kiểm tra chống high-cardinality
    client.get("/random-scan-111")
    client.get("/random-scan-222")

    resp = client.get("/metrics", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)

    # Bộ 3 metric histogram + counter chuẩn RED trên Slide 18
    assert "flask_http_request_duration_seconds_bucket" in body
    assert "flask_http_request_duration_seconds_sum" in body
    assert "flask_http_request_duration_seconds_count" in body
    assert 'flask_http_request_total{method="POST",status="201"}' in body
    assert 'le="0.1"' in body
    assert 'le="1.0"' in body

    # Không sinh nhãn path riêng cho từng URL 404 ngẫu nhiên
    assert "/random-scan-111" not in body
    assert 'path="unmatched"' in body


def test_metrics_endpoint_protected_from_external_ip(client, monkeypatch):
    """Kiểm tra bảo vệ /metrics: chặn IP ngoài nội bộ nếu không có METRICS_TOKEN hợp lệ."""
    monkeypatch.setenv("METRICS_TOKEN", "internal-scrape-secret")

    # IP ngoài không gửi token -> 403
    r_denied = client.get("/metrics", environ_base={"REMOTE_ADDR": "203.0.113.50"})
    assert r_denied.status_code == 403

    # IP ngoài nhưng gửi đúng Bearer token của Prometheus -> 200
    r_allowed = client.get(
        "/metrics",
        environ_base={"REMOTE_ADDR": "203.0.113.50"},
        headers={"Authorization": "Bearer internal-scrape-secret"},
    )
    assert r_allowed.status_code == 200


def test_prometheus_and_alert_config_files_exist():
    """Kiểm tra cấu hình prometheus.yml nạp rule_files và rules/alert.yml có ApiP95High."""
    prom_path = os.path.join(TH3_DIR, "prometheus.yml")
    alert_path = os.path.join(TH3_DIR, "rules", "alert.yml")
    assert os.path.isfile(prom_path)
    assert os.path.isfile(alert_path)

    with open(prom_path, encoding="utf-8") as f:
        prom_cfg = f.read()
    assert "rule_files:" in prom_cfg
    assert "rules/alert.yml" in prom_cfg
    assert "metrics_path: /metrics" in prom_cfg

    with open(alert_path, encoding="utf-8") as f:
        alert_cfg = f.read()
    assert "alert: ApiP95High" in alert_cfg
    assert "histogram_quantile(0.95" in alert_cfg
    assert "flask_http_request_duration_seconds_bucket[5m]" in alert_cfg
    assert "for: 5m" in alert_cfg
