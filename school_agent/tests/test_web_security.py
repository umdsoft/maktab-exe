"""
Web xavfsizlik testlari — auth, CSRF, rate limit, headers.
"""

import os
import tempfile
from pathlib import Path

import pytest

from web.app import create_app


@pytest.fixture
def secure_app():
    """Xavfsizlik yoqilgan app + tmp dir. Rate limiter har test uchun toza."""
    from web.security import get_rate_limiter
    # Rate limiter state'ni tozalash (singleton)
    get_rate_limiter()._buckets.clear()

    td = tempfile.mkdtemp()
    db = os.path.join(td, "test.db")
    app = create_app(db_path=db, enable_security=True)
    app.config["TESTING"] = True
    yield app
    try:
        app.config["REPO"].close()
    except Exception:
        pass


def test_login_required_redirects(secure_app):
    """Auth siz dashboard - login sahifaga redirect."""
    with secure_app.test_client() as c:
        r = c.get("/", follow_redirects=False)
        assert r.status_code in (302, 401)
        if r.status_code == 302:
            assert "/login" in r.location


def test_api_requires_auth_401(secure_app):
    """API endpoint auth siz - 401."""
    with secure_app.test_client() as c:
        r = c.get("/api/classrooms")
        assert r.status_code == 401


def test_login_with_wrong_password(secure_app):
    """Noto'g'ri parol - login sahifa qaytadi."""
    with secure_app.test_client() as c:
        r = c.post("/login", data={"password": "wrong"})
        # 200 (form qaytadi) yoki 302 (redirect to login)
        assert r.status_code in (200, 302)


def test_login_with_default_password(secure_app):
    """Default parol bilan kirish - muvaffaqiyatli."""
    with secure_app.test_client() as c:
        r = c.post("/login", data={"password": "admin123"}, follow_redirects=False)
        assert r.status_code == 302
        # Cookie o'rnatildi
        assert "Set-Cookie" in r.headers
        # Endi API ishlashi kerak
        r2 = c.get("/api/classrooms")
        assert r2.status_code == 200


def test_csrf_blocks_post_without_token(secure_app):
    """POST/PUT/DELETE CSRF token siz - 403."""
    with secure_app.test_client() as c:
        # Avval login
        c.post("/login", data={"password": "admin123"})
        # CSRF token siz POST
        r = c.post("/api/classrooms", json={"name": "test"})
        assert r.status_code == 403


def test_csrf_token_endpoint_returns_token(secure_app):
    """CSRF token endpoint authdan keyin ishlaydi."""
    with secure_app.test_client() as c:
        c.post("/login", data={"password": "admin123"})
        r = c.get("/api/csrf-token")
        assert r.status_code == 200
        data = r.get_json()
        assert "csrf_token" in data
        assert len(data["csrf_token"]) > 20


def test_security_headers_present(secure_app):
    """HTTP security headerlar har javobda."""
    with secure_app.test_client() as c:
        r = c.get("/login")
        assert r.headers.get("X-Content-Type-Options") == "nosniff"
        assert r.headers.get("X-Frame-Options") == "DENY"
        assert "Content-Security-Policy" in r.headers


def test_rate_limit_blocks_excessive_requests(secure_app):
    """Login endpoint rate limit (10/60s)."""
    with secure_app.test_client() as c:
        statuses = []
        # 11 ta urinish
        for _ in range(11):
            r = c.post("/login", data={"password": "wrong"})
            statuses.append(r.status_code)
        # Kamida bittasi 429 bo'lishi kerak
        assert 429 in statuses, f"Rate limit ishlamadi: {statuses}"


def test_test_mode_no_security(secure_app):
    """enable_security=False rejimida auth talab qilinmaydi."""
    td = tempfile.mkdtemp()
    db = os.path.join(td, "nosec.db")
    app = create_app(db_path=db, enable_security=False)
    with app.test_client() as c:
        r = c.get("/api/classrooms")
        assert r.status_code == 200  # Auth siz ishlaydi
    try:
        app.config["REPO"].close()
    except Exception:
        pass


def test_password_change(secure_app):
    """Parol o'zgartirish ishlashi."""
    auth = secure_app.config["AUTH"]
    auth.set_password("yangi_parol_123")
    assert not auth.verify_password("admin123")
    assert auth.verify_password("yangi_parol_123")


def test_password_too_short_rejected(secure_app):
    """6 belgidan kam parol rad qilinadi."""
    auth = secure_app.config["AUTH"]
    with pytest.raises(ValueError):
        auth.set_password("12345")


def test_open_redirect_protection(secure_app):
    """`?next=http://evil.com` ochiq redirect rad qilinishi."""
    with secure_app.test_client() as c:
        r = c.post(
            "/login?next=http://evil.com",
            data={"password": "admin123"},
            follow_redirects=False,
        )
        assert r.status_code == 302
        # Tashqi domen emas
        assert "evil.com" not in r.location
        assert r.location.startswith("/")
