import json
import os
import sys

import pytest

BT3_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BT3_DIR)

from app import app


@pytest.fixture()
def client():
    app.config.update({"TESTING": False})
    with app.test_client() as c:
        yield c


def test_endpoints_and_simulated_500_for_red(client):
    """Kiểm tra tạo đơn 201, giả lập lỗi 500 và xuất đầy đủ RED metrics tại /metrics."""
    r_ok = client.post("/api/orders", json={"item": "book", "delay_ms": 5})
    assert r_ok.status_code == 201

    r_err = client.post("/api/orders?fail=1", json={"item": "broken"})
    assert r_err.status_code == 500

    r_list = client.get("/api/orders")
    assert r_list.status_code == 200

    r_metrics = client.get("/metrics", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert r_metrics.status_code == 200
    text = r_metrics.get_data(as_text=True)

    assert "flask_http_request_duration_seconds_bucket" in text
    assert 'flask_http_request_total{method="POST",status="201"}' in text
    assert 'flask_http_request_total{method="POST",status="500"}' in text


def test_prometheus_and_grafana_4_red_panels_and_alert():
    """Đảm bảo cấu hình Prometheus, 1 alert rule và Grafana dashboard đủ 4 panel RED."""
    prom_yml = os.path.join(BT3_DIR, "prometheus", "prometheus.yml")
    alert_yml = os.path.join(BT3_DIR, "prometheus", "rules", "alert.yml")
    dash_json = os.path.join(BT3_DIR, "grafana", "dashboards", "flask_red_dashboard.json")

    assert os.path.isfile(prom_yml)
    assert os.path.isfile(alert_yml)
    assert os.path.isfile(dash_json)

    with open(alert_yml, encoding="utf-8") as f:
        alert_content = f.read()
    assert "alert: ApiP95High" in alert_content

    with open(dash_json, encoding="utf-8") as f:
        dash = json.load(f)

    panels = dash.get("panels", [])
    assert len(panels) == 4, f"Dashboard phải có đúng 4 panel RED, hiện có {len(panels)}"
    exprs = " ".join(
        t.get("expr", "")
        for p in panels
        for t in p.get("targets", [])
    )
    assert "flask_http_request_total" in exprs
    assert "histogram_quantile(0.95" in exprs
