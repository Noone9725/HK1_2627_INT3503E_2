# Bài tập 1: Flask Tasks API phục vụ đóng gói Docker & CI/CD theo Git SHA
import os
from flask import Flask, jsonify, request

app = Flask(__name__)

# Bộ nhớ tạm cho danh sách công việc minh họa
_TASKS = [
    {"id": 1, "title": "Thiết lập multi-stage Dockerfile", "done": True},
]


@app.get("/healthz")
def healthz():
    """Liveness probe kèm thông tin phiên bản Git SHA của bản build."""
    return jsonify(
        status="ok",
        git_sha=os.getenv("GIT_SHA", "dev"),
    ), 200


@app.get("/readyz")
def readyz():
    """Readiness probe phục vụ kiểm tra sau khi khởi chạy container."""
    return jsonify(status="ready"), 200


@app.get("/api/tasks")
def list_tasks():
    return jsonify(items=_TASKS, total=len(_TASKS)), 200


@app.post("/api/tasks")
def create_task():
    body = request.get_json(silent=True)
    title = body.get("title", "").strip() if isinstance(body, dict) and isinstance(body.get("title"), str) else ""
    if not 1 <= len(title) <= 120:
        return jsonify(err="invalid title"), 400

    new_task = {
        "id": len(_TASKS) + 1,
        "title": title,
        "done": False,
    }
    _TASKS.append(new_task)
    return jsonify(new_task), 201


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "8000")), debug=False)
