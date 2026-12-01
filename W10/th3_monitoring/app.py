# Thực hành 3: Lộ RED metrics từ Flask bằng prometheus_flask_exporter
from functools import wraps
import os

from flask import Flask, jsonify, request
from prometheus_flask_exporter import PrometheusMetrics

app = Flask(__name__)

# Chọn bucket độ trễ (đơn vị giây) phù hợp cho HTTP API để tính p50/p95/p99 chính xác
LATENCY_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


def path(req):
    """Gom nhóm theo route pattern thay vì URL thô để chống nhãn có cardinality cao."""
    return req.url_rule.rule if req.url_rule else "unmatched"


def protect_metrics(view_func):
    """Bảo vệ /metrics: chỉ cho phép scrape nội bộ (loopback) hoặc có METRICS_TOKEN."""
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if request.remote_addr in ("127.0.0.1", "::1"):
            return view_func(*args, **kwargs)
        token = os.getenv("METRICS_TOKEN", "")
        if token and request.headers.get("Authorization", "") == f"Bearer {token}":
            return view_func(*args, **kwargs)
        return jsonify(err="forbidden"), 403

    return wrapper


metrics = PrometheusMetrics(
    app,
    group_by=path,
    buckets=LATENCY_BUCKETS,
    metrics_decorator=protect_metrics,
)


@app.route("/orders", methods=["POST"])
def create_order():
    return jsonify({"id": 42}), 201


@app.route("/health")
def health():
    return "ok"


if __name__ == "__main__":
    # Mặc định chạy ở cổng 8000 khớp với cấu hình scrape trong prometheus.yml
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "8000")), debug=False)
