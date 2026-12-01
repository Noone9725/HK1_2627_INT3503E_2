import importlib
import os
import sqlite3
import sys
import time

import jwt
import pytest

# Đưa thư mục th2_security vào sys.path
TH2_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, TH2_DIR)

TEST_SECRET = "w10-th2-super-secret-jwt-hs256-key-2026!!"


def make_token(sub="user_1", exp_offset=300, secret=TEST_SECRET, include_exp=True, include_sub=True):
    payload = {}
    if include_sub:
        payload["sub"] = sub
    if include_exp:
        payload["exp"] = int(time.time()) + exp_offset
    return jwt.encode(payload, secret, algorithm="HS256")


@pytest.fixture()
def app_module(tmp_path, monkeypatch):
    db_file = tmp_path / "test_items.db"
    monkeypatch.setenv("JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", str(db_file))
    monkeypatch.setenv("REDIS_URL", "memory://")

    import app_secure
    app_secure = importlib.reload(app_secure)
    app_secure.init_db()
    return app_secure


@pytest.fixture()
def client(app_module):
    # Lưu ý: KHÔNG bật TESTING=True trên Flask để Talisman giữ nguyên hành vi production (DEBUG=False)
    with app_module.app.test_client() as test_client:
        yield test_client


def test_missing_env_raises_key_error(monkeypatch):
    """Lớp 1 (Secrets): Thiếu biến môi trường bắt buộc phải dừng ngay khi nạp module."""
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setenv("DATABASE_URL", ":memory:")
    with pytest.raises(KeyError):
        if "app_secure" in sys.modules:
            importlib.reload(sys.modules["app_secure"])
        else:
            import app_secure  # noqa: F401


def test_http_redirects_to_https_and_sets_security_headers(client):
    """Lớp 2 (Talisman): HTTP thường bị ép sang HTTPS (302); HTTPS có đủ HSTS, CSP, nosniff."""
    # Gọi qua HTTP thường -> 302 Redirect sang https://
    r_http = client.post("/items", json={"name": "book"})
    assert r_http.status_code == 302
    assert r_http.headers["Location"].startswith("https://")

    # Gọi kèm X-Forwarded-Proto: https -> có đầy đủ security headers
    r_https = client.post(
        "/items",
        json={"name": "book"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert "max-age=" in r_https.headers.get("Strict-Transport-Security", "")
    assert r_https.headers.get("Content-Security-Policy") == "default-src 'none'"
    assert r_https.headers.get("X-Content-Type-Options") == "nosniff"


def test_jwt_authentication_cases(client):
    """Lớp 4 (JWT): Từ chối thiếu token, sai chữ ký, hết hạn exp, hoặc thiếu claim bắt buộc."""
    https_hdr = {"X-Forwarded-Proto": "https"}

    # 1. Thiếu token -> 401
    r1 = client.post("/items", json={"name": "book"}, headers=https_hdr)
    assert r1.status_code == 401
    assert r1.get_json()["err"] == "missing token"

    # 2. Sai chữ ký -> 401
    bad_sig = make_token(secret="wrong-secret-key-at-least-32-bytes-long!!")
    r2 = client.post(
        "/items",
        json={"name": "book"},
        headers={**https_hdr, "Authorization": f"Bearer {bad_sig}"},
    )
    assert r2.status_code == 401
    assert r2.get_json()["err"] == "invalid token"

    # 3. Token hết hạn -> 401
    expired = make_token(exp_offset=-60)
    r3 = client.post(
        "/items",
        json={"name": "book"},
        headers={**https_hdr, "Authorization": f"Bearer {expired}"},
    )
    assert r3.status_code == 401
    assert r3.get_json()["err"] == "invalid token"

    # 4. Thiếu claim sub -> 401
    no_sub = make_token(include_sub=False)
    r4 = client.post(
        "/items",
        json={"name": "book"},
        headers={**https_hdr, "Authorization": f"Bearer {no_sub}"},
    )
    assert r4.status_code == 401


def test_input_validation_and_real_sqlite_db(client, app_module):
    """Kiểm tra validate name (1..64 ký tự) và lưu vào SQLite thật bằng parameterized SQL."""
    token = make_token(sub="student_01")
    headers = {"X-Forwarded-Proto": "https", "Authorization": f"Bearer {token}"}

    # Tên rỗng hoặc quá 64 ký tự -> 400
    assert client.post("/items", json={"name": ""}, headers=headers).status_code == 400
    assert client.post("/items", json={"name": "x" * 65}, headers=headers).status_code == 400
    assert client.post("/items", json={"name": 12345}, headers=headers).status_code == 400

    # Tạo bản ghi hợp lệ + thử chuỗi có ký tự SQLi -> lưu an toàn, ID tăng dần thật từ DB
    sqli_name = "book'; DROP TABLE items;--"
    r1 = client.post("/items", json={"name": "clean book"}, headers=headers)
    r2 = client.post("/items", json={"name": sqli_name}, headers=headers)
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.get_json()["id"] == 1
    assert r2.get_json()["id"] == 2
    assert r2.get_json()["name"] == sqli_name

    # Đối chiếu trực tiếp trong file SQLite
    with sqlite3.connect(app_module.DB_PATH) as conn:
        rows = conn.execute("SELECT id, name, owner_sub FROM items ORDER BY id").fetchall()
    assert len(rows) == 2
    assert rows[1] == (2, sqli_name, "student_01")


def test_rate_limit_10_per_minute_per_user(client):
    """Lớp 3 (Rate-limit): Vượt 10 req/phút trên cùng user -> 429; user khác vẫn gọi được 201."""
    tok_alice = make_token(sub="alice")
    tok_bob = make_token(sub="bob")
    hdr_alice = {"X-Forwarded-Proto": "https", "Authorization": f"Bearer {tok_alice}"}
    hdr_bob = {"X-Forwarded-Proto": "https", "Authorization": f"Bearer {tok_bob}"}

    for _ in range(10):
        resp = client.post("/items", json={"name": "notebook"}, headers=hdr_alice)
        assert resp.status_code == 201

    # Request thứ 11 của alice bị chặn 429
    r_429 = client.post("/items", json={"name": "notebook"}, headers=hdr_alice)
    assert r_429.status_code == 429

    # Trong khi đó bob có key u:bob riêng nên vẫn tạo được 201
    r_bob = client.post("/items", json={"name": "pen"}, headers=hdr_bob)
    assert r_bob.status_code == 201
