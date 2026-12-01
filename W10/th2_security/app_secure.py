# Thực hành 2: Flask API với 4 lớp bảo vệ + SQLite parameterized SQL
import argparse
from contextlib import closing
from functools import wraps
import os
import sqlite3
import time

from flask import Flask, g, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
import jwt

# (1) Secrets từ environment — thiếu sẽ báo lỗi ngay khi khởi động
JWT_SECRET = os.environ["JWT_SECRET"]
DB_URL = os.environ["DATABASE_URL"]
DB_PATH = DB_URL[10:] if DB_URL.startswith("sqlite:///") else DB_URL

app = Flask(__name__)

# (2) HTTPS & Security Headers
Talisman(
    app,
    force_https=True,
    strict_transport_security=True,
    content_security_policy={"default-src": "'none'"},
)
app.config["DEBUG"] = False


def init_db():
    """Khởi tạo bảng items trong SQLite để thay thế ID giả lập bằng DB thật."""
    if DB_PATH != ":memory:":
        parent = os.path.dirname(os.path.abspath(DB_PATH))
        if parent:
            os.makedirs(parent, exist_ok=True)
    with closing(sqlite3.connect(DB_PATH)) as conn:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    owner_sub TEXT NOT NULL
                )
                """
            )


# (3) Rate-limit: định danh theo user đã xác thực JWT hoặc địa chỉ IP
def client_key():
    auth_hdr = request.headers.get("Authorization", "")
    if auth_hdr.startswith("Bearer "):
        try:
            claims = jwt.decode(
                auth_hdr[7:],
                JWT_SECRET,
                algorithms=["HS256"],
                options={"require": ["sub", "exp"]},
            )
            return "u:" + str(claims["sub"])
        except (jwt.PyJWTError, KeyError):
            pass
    return "ip:" + get_remote_address()


limiter = Limiter(
    client_key,
    app=app,
    storage_uri=os.getenv("REDIS_URL", "memory://"),
    headers_enabled=True,
)


@app.errorhandler(429)
def handle_rate_limit(_err):
    return jsonify(err="too many requests"), 429


# (4) Decorator xác thực JWT bắt buộc
def jwt_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        auth_hdr = request.headers.get("Authorization", "")
        if not auth_hdr.startswith("Bearer "):
            return jsonify(err="missing token"), 401
        try:
            g.user = jwt.decode(
                auth_hdr[7:],
                JWT_SECRET,
                algorithms=["HS256"],
                options={"require": ["sub", "exp"]},
            )
        except jwt.PyJWTError:
            return jsonify(err="invalid token"), 401
        return f(*args, **kwargs)

    return wrapper


# Endpoint hoàn chỉnh: thứ tự decorator @limiter.limit -> @jwt_required -> handler
@app.post("/items")
@limiter.limit("10/minute")
@jwt_required
def create_item():
    body = request.get_json(silent=True)
    name = body.get("name") if isinstance(body, dict) else None
    if not isinstance(name, str) or not 1 <= len(name) <= 64:
        return {"err": "invalid name"}, 400

    # Lưu vào SQLite bằng truy vấn tham số hóa (chống SQL Injection)
    with closing(sqlite3.connect(DB_PATH)) as conn:
        with conn:
            cur = conn.execute(
                "INSERT INTO items (name, owner_sub) VALUES (?, ?)",
                (name, str(g.user["sub"])),
            )
            item_id = cur.lastrowid

    return {"id": item_id, "name": name}, 201


if DB_PATH != ":memory:":
    init_db()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Chạy server hoặc tạo JWT test cho TH2")
    parser.add_argument("--gen-token", metavar="SUB", help="Sinh JWT HS256 cho user SUB")
    parser.add_argument("--ttl", type=int, default=900, help="Thời hạn token (giây), âm để tạo token hết hạn")
    parser.add_argument("--port", type=int, default=5000, help="Cổng chạy Flask local")
    args = parser.parse_args()

    if args.gen_token:
        token = jwt.encode(
            {"sub": args.gen_token, "exp": int(time.time()) + args.ttl},
            JWT_SECRET,
            algorithm="HS256",
        )
        print(token)
    else:
        init_db()
        app.run(host="127.0.0.1", port=args.port, debug=False)
