# Bài tập 2: Hiện thực hóa UET-Connect API (Tuần 6) gồm Auth + CRUD /posts với 4 lớp bảo vệ
from contextlib import closing
from datetime import datetime, timezone
from functools import wraps
import json
import os
import sqlite3
import time
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from flask import Flask, g, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
import jwt
from pydantic import BaseModel, ConfigDict, EmailStr, Field, ValidationError, field_validator

# ==============================================================================
# LỚP 1A: Secrets quản lý qua biến môi trường (12-Factor)
# ==============================================================================
JWT_SECRET = os.environ["JWT_SECRET"]
DB_URL = os.environ["DATABASE_URL"]
DB_PATH = DB_URL[10:] if DB_URL.startswith("sqlite:///") else DB_URL

ISSUER = "uet-connect-auth"
AUDIENCE = "uet-connect-api"
ACCESS_TTL = 900
REFRESH_TTL = 2592000

ph = PasswordHasher()
DUMMY_HASH = ph.hash("dummy-constant-time-mitigation-password")

app = Flask(__name__)
app.config["DEBUG"] = False
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024  # Giới hạn body tối đa 64KB

# ==============================================================================
# LỚP 2: HTTPS & Security Headers (Flask-Talisman + Cache-Control: no-store)
# ==============================================================================
Talisman(
    app,
    force_https=True,
    strict_transport_security=True,
    content_security_policy={"default-src": "'none'"},
)


@app.after_request
def apply_sensitive_cache_headers(resp):
    if request.path.startswith("/auth/"):
        resp.cache_control.no_store = True
    return resp


# ==============================================================================
# LỚP 3: Rate Limiting (Flask-Limiter — phân tách theo User JWT hoặc IP)
# ==============================================================================
def decode_jwt_token(raw_token: str) -> dict:
    return jwt.decode(
        raw_token,
        JWT_SECRET,
        algorithms=["HS256"],
        issuer=ISSUER,
        audience=AUDIENCE,
        options={"require": ["sub", "exp", "iat", "jti", "iss", "aud", "token_use"]},
    )


def client_key() -> str:
    auth_hdr = request.headers.get("Authorization", "")
    if auth_hdr.startswith("Bearer "):
        try:
            claims = decode_jwt_token(auth_hdr[7:])
            if claims.get("token_use") == "access":
                return f"u:{claims['sub']}"
        except jwt.PyJWTError:
            pass
    return f"ip:{get_remote_address()}"


limiter = Limiter(
    client_key,
    app=app,
    storage_uri=os.getenv("REDIS_URL", "memory://"),
    default_limits=["200/hour", "60/minute"],
    headers_enabled=True,
)


@app.errorhandler(429)
def handle_rate_limit(_err):
    return jsonify(
        error="rate_limit_exceeded",
        message="Quá nhiều yêu cầu trong thời gian ngắn. Vui lòng thử lại sau.",
    ), 429


# ==============================================================================
# LỚP 4: Input Validation chặt bằng Pydantic (extra="forbid" chống Mass Assignment)
# ==============================================================================
class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)


class PostWriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=150)
    content: str = Field(min_length=1, max_length=5000)
    is_private: bool = False

    @field_validator("title", "content")
    @classmethod
    def strip_and_non_empty(cls, val: str) -> str:
        cleaned = val.strip()
        if not cleaned:
            raise ValueError("Trường văn bản không được chỉ chứa khoảng trắng")
        return cleaned


def parse_body(schema_cls):
    raw = request.get_json(silent=True)
    if not isinstance(raw, dict):
        return None, (jsonify(error="invalid_request", message="Body phải là JSON object hợp lệ."), 400)
    try:
        return schema_cls.model_validate(raw), None
    except ValidationError as exc:
        first_msg = exc.errors()[0].get("msg", "Dữ liệu đầu vào không hợp lệ.")
        return None, (jsonify(error="invalid_request", message=first_msg), 400)


# ==============================================================================
# Database SQLite (Parameterized Queries chống SQL Injection)
# ==============================================================================
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(seed: bool = True):
    if DB_PATH != ":memory:":
        parent = os.path.dirname(os.path.abspath(DB_PATH))
        if parent:
            os.makedirs(parent, exist_ok=True)

    with closing(get_conn()) as conn:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    roles_json TEXT NOT NULL,
                    scopes_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    author_id TEXT NOT NULL,
                    is_private INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS revoked_tokens (
                    jti TEXT PRIMARY KEY,
                    revoked_at INTEGER NOT NULL
                );
                """
            )
            if seed:
                count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                if count == 0:
                    default_pw = ph.hash("Password123!")
                    demo_users = [
                        ("1", "an@vnu.edu.vn", default_pw, json.dumps(["user"]), json.dumps(["posts:read", "posts:write"])),
                        ("2", "binh@vnu.edu.vn", default_pw, json.dumps(["user"]), json.dumps(["posts:read", "posts:write"])),
                        ("99", "admin@vnu.edu.vn", default_pw, json.dumps(["admin"]), json.dumps(["posts:read", "posts:write"])),
                    ]
                    conn.executemany(
                        "INSERT INTO users (id, email, password_hash, roles_json, scopes_json) VALUES (?, ?, ?, ?, ?)",
                        demo_users,
                    )


def is_jti_revoked(jti: str) -> bool:
    with closing(get_conn()) as conn:
        row = conn.execute("SELECT 1 FROM revoked_tokens WHERE jti = ?", (jti,)).fetchone()
        return row is not None


def issue_token(user_id: str, roles: list, scopes: list, token_use: str, ttl: int) -> str:
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": str(user_id),
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + ttl,
        "token_use": token_use,
        "roles": roles,
        "scopes": scopes,
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def to_post_dto(row: sqlite3.Row) -> dict:
    """Lọc dữ liệu qua DTO theo đúng schema PostDTO của Tuần 6."""
    return {
        "id": row["id"],
        "title": row["title"],
        "content": row["content"],
        "author_id": row["author_id"],
        "is_private": bool(row["is_private"]),
        "created_at": row["created_at"],
    }


# ==============================================================================
# LỚP 1B: Decorator xác thực JWT Access Token & kiểm tra Scope
# ==============================================================================
def require_access(required_scope: str):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            auth_hdr = request.headers.get("Authorization", "")
            if not auth_hdr.startswith("Bearer "):
                return jsonify(error="unauthorized", message="Thiếu Access Token hợp lệ."), 401
            try:
                claims = decode_jwt_token(auth_hdr[7:])
            except jwt.PyJWTError:
                return jsonify(error="unauthorized", message="Token xác thực không hợp lệ hoặc đã hết hạn."), 401

            if claims.get("token_use") != "access" or is_jti_revoked(claims["jti"]):
                return jsonify(error="unauthorized", message="Loại token không hợp lệ hoặc đã bị thu hồi."), 401

            if required_scope not in claims.get("scopes", []):
                return jsonify(error="insufficient_scope", message=f"Yêu cầu quyền truy cập: {required_scope}"), 403

            g.user = claims
            return f(*args, **kwargs)

        return wrapper

    return decorator


def can_manage_post(post_row: sqlite3.Row, claims: dict) -> bool:
    return post_row["author_id"] == str(claims["sub"]) or "admin" in claims.get("roles", [])


# ==============================================================================
# Endpoints Auth (POST /auth/login, POST /auth/refresh)
# ==============================================================================
@app.post("/auth/login")
@limiter.limit("5/minute;20/hour", key_func=get_remote_address)
def login():
    data, err_resp = parse_body(LoginRequest)
    if err_resp:
        return err_resp

    with closing(get_conn()) as conn:
        user = conn.execute(
            "SELECT id, password_hash, roles_json, scopes_json FROM users WHERE email = ?",
            (data.email.lower(),),
        ).fetchone()

    target_hash = user["password_hash"] if user else DUMMY_HASH
    try:
        ph.verify(target_hash, data.password)
        verified = user is not None
    except VerifyMismatchError:
        verified = False

    if not verified:
        return jsonify(error="invalid_credentials", message="Thông tin đăng nhập không hợp lệ."), 401

    roles = json.loads(user["roles_json"])
    scopes = json.loads(user["scopes_json"])
    return jsonify(
        access_token=issue_token(user["id"], roles, scopes, "access", ACCESS_TTL),
        refresh_token=issue_token(user["id"], roles, scopes, "refresh", REFRESH_TTL),
        token_type="Bearer",
        expires_in=ACCESS_TTL,
    ), 200


@app.post("/auth/refresh")
@limiter.limit("10/minute", key_func=get_remote_address)
def refresh():
    auth_hdr = request.headers.get("Authorization", "")
    if not auth_hdr.startswith("Bearer "):
        return jsonify(error="invalid_or_revoked_token", message="Thiếu Refresh Token."), 401

    try:
        claims = decode_jwt_token(auth_hdr[7:])
    except jwt.PyJWTError:
        return jsonify(error="invalid_or_revoked_token", message="Refresh token không hợp lệ hoặc đã hết hạn."), 401

    if claims.get("token_use") != "refresh" or is_jti_revoked(claims["jti"]):
        return jsonify(error="invalid_or_revoked_token", message="Refresh token không hợp lệ hoặc đã bị thu hồi."), 401

    with closing(get_conn()) as conn:
        with conn:
            user = conn.execute(
                "SELECT id, roles_json, scopes_json FROM users WHERE id = ?",
                (str(claims["sub"]),),
            ).fetchone()
            if not user:
                return jsonify(error="invalid_or_revoked_token", message="Tài khoản không tồn tại."), 401
            # Thu hồi jti của refresh token vừa sử dụng
            conn.execute(
                "INSERT INTO revoked_tokens (jti, revoked_at) VALUES (?, ?)",
                (claims["jti"], int(time.time())),
            )

    roles = json.loads(user["roles_json"])
    scopes = json.loads(user["scopes_json"])
    return jsonify(
        access_token=issue_token(user["id"], roles, scopes, "access", ACCESS_TTL),
        token_type="Bearer",
        expires_in=ACCESS_TTL,
    ), 200


# ==============================================================================
# Endpoints CRUD /posts (có kiểm soát BOLA & Ownership)
# ==============================================================================
@app.get("/posts")
@limiter.limit("30/minute")
@require_access("posts:read")
def list_posts():
    is_admin = "admin" in g.user.get("roles", [])
    with closing(get_conn()) as conn:
        if is_admin:
            rows = conn.execute("SELECT * FROM posts ORDER BY id DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM posts WHERE is_private = 0 OR author_id = ? ORDER BY id DESC",
                (str(g.user["sub"]),),
            ).fetchall()
    return jsonify(items=[to_post_dto(r) for r in rows]), 200


@app.post("/posts")
@limiter.limit("10/minute")
@require_access("posts:write")
def create_post():
    data, err_resp = parse_body(PostWriteRequest)
    if err_resp:
        return err_resp

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with closing(get_conn()) as conn:
        with conn:
            cur = conn.execute(
                "INSERT INTO posts (title, content, author_id, is_private, created_at) VALUES (?, ?, ?, ?, ?)",
                (data.title, data.content, str(g.user["sub"]), int(data.is_private), now_iso),
            )
            row = conn.execute("SELECT * FROM posts WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify(to_post_dto(row)), 201


@app.get("/posts/<int:post_id>")
@limiter.limit("30/minute")
@require_access("posts:read")
def get_post(post_id: int):
    with closing(get_conn()) as conn:
        row = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
    if row is None:
        return jsonify(error="not_found", message="Bài viết không tồn tại."), 404
    if row["is_private"] and not can_manage_post(row, g.user):
        return jsonify(error="forbidden", message="Bạn không có quyền xem bài viết riêng tư của người dùng khác."), 403
    return jsonify(to_post_dto(row)), 200


@app.put("/posts/<int:post_id>")
@limiter.limit("10/minute")
@require_access("posts:write")
def update_post(post_id: int):
    data, err_resp = parse_body(PostWriteRequest)
    if err_resp:
        return err_resp

    with closing(get_conn()) as conn:
        with conn:
            row = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
            if row is None:
                return jsonify(error="not_found", message="Bài viết không tồn tại."), 404
            if not can_manage_post(row, g.user):
                return jsonify(error="forbidden", message="Bạn không có quyền chỉnh sửa bài viết của người khác."), 403
            conn.execute(
                "UPDATE posts SET title = ?, content = ?, is_private = ? WHERE id = ?",
                (data.title, data.content, int(data.is_private), post_id),
            )
            updated = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
    return jsonify(to_post_dto(updated)), 200


@app.delete("/posts/<int:post_id>")
@limiter.limit("10/minute")
@require_access("posts:write")
def delete_post(post_id: int):
    with closing(get_conn()) as conn:
        with conn:
            row = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
            if row is None:
                return jsonify(error="not_found", message="Bài viết không tồn tại."), 404
            if not can_manage_post(row, g.user):
                return jsonify(error="forbidden", message="Bạn không có quyền xóa bài viết của người khác."), 403
            conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    return jsonify(deleted=True, id=post_id), 200


if DB_PATH != ":memory:":
    init_db(seed=True)


if __name__ == "__main__":
    init_db(seed=True)
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5060")), debug=False)
