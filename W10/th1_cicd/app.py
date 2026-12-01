import os
from flask import Flask, jsonify

app = Flask(__name__)


@app.get("/healthz")
def healthz():
    """Liveness probe: xác nhận tiến trình Flask đang sống."""
    return jsonify(
        status="ok",
        version=os.getenv("APP_VERSION", "dev"),
    ), 200


@app.get("/readyz")
def readyz():
    """Readiness probe: kiểm tra sẵn sàng nhận traffic để phục vụ deploy & rollback."""
    is_ready = os.getenv("APP_READY", "true").lower() == "true"
    if not is_ready:
        return jsonify(status="not_ready"), 503
    return jsonify(status="ready"), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
