# Bài tập 3: Flask Orders API xuất RED metrics cho Prometheus & Grafana
from functools import wraps
import os
import random
import time

from flask import Flask, jsonify, request
from prometheus_flask_exporter import PrometheusMetrics

app = Flask(__name__)

LATENCY_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
_ORDERS = []


def path(req):
    """Gom nhóm nhãn theo route rule để chống high-cardinality."""
    return req.url_rule.rule if req.url_rule else "unmatched"


def protect_metrics(view_func):
    """Chỉ cho phép scrape /metrics từ mạng nội bộ loopback hoặc có METRICS_TOKEN."""
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if request.remote_addr in ("127.0.0.1", "::1"):
            return view_func(*args, **kwargs)
        token = os.getenv("METRICS_TOKEN", "")
        if token and request.headers.get("Authorization", "") == f"Bearer {token}":
            return view_func(*args, **kwargs)
        return jsonify(error="forbidden"), 403

    return wrapper


metrics = PrometheusMetrics(
    app,
    group_by=path,
    buckets=LATENCY_BUCKETS,
    metrics_decorator=protect_metrics,
)


@app.post("/api/orders")
def create_order():
    body = request.get_json(silent=True) or {}
    delay_ms = body.get("delay_ms")
    if isinstance(delay_ms, (int, float)) and 0 <= delay_ms <= 3000:
        time.sleep(delay_ms / 1000.0)
    else:
        time.sleep(random.uniform(0.015, 0.12))

    if request.args.get("fail") == "1":
        return jsonify(error="simulated_upstream_db_timeout"), 500

    order = {
        "id": len(_ORDERS) + 1,
        "item": str(body.get("item", "book"))[:64],
    }
    _ORDERS.append(order)
    return jsonify(order), 201


@app.get("/api/orders")
def list_orders():
    time.sleep(random.uniform(0.005, 0.035))
    return jsonify(items=_ORDERS[-20:], total=len(_ORDERS)), 200


@app.get("/health")
def health():
    return "ok", 200


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "8000")), debug=False, threaded=True)
