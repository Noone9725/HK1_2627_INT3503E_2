import importlib
import os
import sys

import pytest

BT2_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BT2_DIR)

TEST_SECRET = "w10-bt2-uet-connect-jwt-secret-hs256-2026!!"
HTTPS_HDR = {"X-Forwarded-Proto": "https"}


@pytest.fixture()
def app_mod(tmp_path, monkeypatch):
    db_file = tmp_path / "uet_connect_test.db"
    monkeypatch.setenv("JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", str(db_file))
    monkeypatch.setenv("REDIS_URL", "memory://")

    import app as bt2_app
    bt2_app = importlib.reload(bt2_app)
    bt2_app.init_db(seed=True)
    return bt2_app


@pytest.fixture()
def client(app_mod):
    with app_mod.app.test_client() as c:
        yield c


def login_as(client, email, password="Password123!"):
    resp = client.post(
        "/auth/login",
        json={"email": email, "password": password},
        headers=HTTPS_HDR,
    )
    assert resp.status_code == 200
    return resp.get_json()


def test_layer1_talisman_https_and_no_store_headers(client):
    """Lớp bảo vệ 1: Ép HTTPS (302), gắn HSTS/CSP/nosniff và Cache-Control: no-store cho /auth/*."""
    r_http = client.post("/auth/login", json={"email": "an@vnu.edu.vn", "password": "Password123!"})
    assert r_http.status_code == 302
    assert r_http.headers["Location"].startswith("https://")

    r_https = client.post(
        "/auth/login",
        json={"email": "an@vnu.edu.vn", "password": "Password123!"},
        headers=HTTPS_HDR,
    )
    assert r_https.status_code == 200
    assert "max-age=" in r_https.headers.get("Strict-Transport-Security", "")
    assert r_https.headers.get("Content-Security-Policy") == "default-src 'none'"
    assert r_https.headers.get("X-Content-Type-Options") == "nosniff"
    assert "no-store" in r_https.headers.get("Cache-Control", "")


def test_layer2_auth_refresh_and_bola_crud(client):
    """Lớp bảo vệ 2: JWT Access/Refresh rotation + Chống BOLA trên CRUD /posts."""
    # Sai mật khẩu -> 401 thông báo chung
    r_bad = client.post(
        "/auth/login",
        json={"email": "an@vnu.edu.vn", "password": "WrongPassword99"},
        headers=HTTPS_HDR,
    )
    assert r_bad.status_code == 401
    assert r_bad.get_json()["error"] == "invalid_credentials"

    # Đăng nhập An (user 1) và Bình (user 2) + Admin
    tok_an = login_as(client, "an@vnu.edu.vn")
    tok_binh = login_as(client, "binh@vnu.edu.vn")
    tok_admin = login_as(client, "admin@vnu.edu.vn")

    hdr_an = {**HTTPS_HDR, "Authorization": f"Bearer {tok_an['access_token']}"}
    hdr_binh = {**HTTPS_HDR, "Authorization": f"Bearer {tok_binh['access_token']}"}
    hdr_admin = {**HTTPS_HDR, "Authorization": f"Bearer {tok_admin['access_token']}"}

    # Dùng nhầm Access Token cho /auth/refresh -> 401
    r_wrong_type = client.post("/auth/refresh", headers=hdr_an)
    assert r_wrong_type.status_code == 401

    # Dùng Refresh Token hợp lệ -> 200 cấp Access Token mới
    r_ref = client.post(
        "/auth/refresh",
        headers={**HTTPS_HDR, "Authorization": f"Bearer {tok_an['refresh_token']}"},
    )
    assert r_ref.status_code == 200
    assert "access_token" in r_ref.get_json()

    # An tạo bài viết riêng tư (Create)
    r_create = client.post(
        "/posts",
        json={"title": "Bí mật nghiên cứu", "content": "Nội dung nội bộ của An", "is_private": True},
        headers=hdr_an,
    )
    assert r_create.status_code == 201
    post_id = r_create.get_json()["id"]

    # Bình cố đọc / sửa / xóa bài riêng tư của An -> bị chặn BOLA 403
    assert client.get(f"/posts/{post_id}", headers=hdr_binh).status_code == 403
    assert client.put(
        f"/posts/{post_id}",
        json={"title": "Hack", "content": "Sửa trộm", "is_private": False},
        headers=hdr_binh,
    ).status_code == 403
    assert client.delete(f"/posts/{post_id}", headers=hdr_binh).status_code == 403

    # Chính chủ An đọc và cập nhật thành công (Read + Update)
    assert client.get(f"/posts/{post_id}", headers=hdr_an).status_code == 200
    r_upd = client.put(
        f"/posts/{post_id}",
        json={"title": "Đã cập nhật", "content": "Nội dung mới", "is_private": True},
        headers=hdr_an,
    )
    assert r_upd.status_code == 200
    assert r_upd.get_json()["title"] == "Đã cập nhật"

    # Admin đọc được bài riêng tư và xóa được (Delete)
    assert client.get(f"/posts/{post_id}", headers=hdr_admin).status_code == 200
    assert client.delete(f"/posts/{post_id}", headers=hdr_an).status_code == 200
    assert client.get(f"/posts/{post_id}", headers=hdr_an).status_code == 404


def test_layer3_input_validation_mass_assignment_and_sqli(client):
    """Lớp bảo vệ 3: Pydantic chặn sai định dạng, chặn Mass Assignment (extra fields) và chống SQLi."""
    # Email sai định dạng hoặc password quá ngắn -> 400
    r_bad_email = client.post(
        "/auth/login",
        json={"email": "not-an-email", "password": "Password123!"},
        headers=HTTPS_HDR,
    )
    assert r_bad_email.status_code == 400

    tok_an = login_as(client, "an@vnu.edu.vn")
    hdr_an = {**HTTPS_HDR, "Authorization": f"Bearer {tok_an['access_token']}"}

    # Truyền thêm trường nhạy cảm author_id / is_admin (Mass Assignment) -> 400
    r_mass = client.post(
        "/posts",
        json={"title": "Test", "content": "Test", "author_id": "999"},
        headers=hdr_an,
    )
    assert r_mass.status_code == 400
    assert r_mass.get_json()["error"] == "invalid_request"

    # Thử SQL Injection trong title/content -> lưu văn bản thuần an toàn, bảng posts không bị xóa
    sqli = "Tiêu đề'; DROP TABLE posts;--"
    r_sqli = client.post(
        "/posts",
        json={"title": sqli, "content": "Nội dung bình thường", "is_private": False},
        headers=hdr_an,
    )
    assert r_sqli.status_code == 201
    assert r_sqli.get_json()["title"] == sqli


def test_layer4_rate_limiting_login_by_ip(client):
    """Lớp bảo vệ 4: Giới hạn brute-force POST /auth/login tối đa 5 lần/phút trên mỗi IP."""
    for _ in range(5):
        r = client.post(
            "/auth/login",
            json={"email": "an@vnu.edu.vn", "password": "WrongPassword99"},
            headers=HTTPS_HDR,
        )
        assert r.status_code == 401

    # Lần thứ 6 liên tiếp từ cùng IP phải nhận 429 Too Many Requests
    r_limit = client.post(
        "/auth/login",
        json={"email": "an@vnu.edu.vn", "password": "WrongPassword99"},
        headers=HTTPS_HDR,
    )
    assert r_limit.status_code == 429
    assert r_limit.get_json()["error"] == "rate_limit_exceeded"
