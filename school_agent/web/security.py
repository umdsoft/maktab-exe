"""
Web xavfsizlik moduli — auth, CSRF, rate limit, security headers.

Hech bir tashqi dependency emas (Flask-Login/CSRF/Limiter) —
loyiha dependency'larini kichik saqlash uchun in-memory ishlanma.

Komponentlar:
    - SessionAuth: bcrypt parol + session cookie
    - CSRFProtection: token har state-changing endpointda
    - RateLimiter: sliding window in-memory
    - apply_security_headers: HTTP javob headerlari

Production xususiyatlari:
    - Bir vaqtning o'zida bir necha foydalanuvchi
    - Session cookie: httponly, samesite=Strict
    - Login URL bekor qilib bo'lmaydi (whitelist)
    - Rate limit IP + endpoint bo'yicha
"""

import secrets
import time
import threading
import hashlib
import os
from collections import defaultdict, deque
from typing import Callable, Dict, Optional, Set, Tuple
from functools import wraps

from flask import (
    Flask, Response, request, session, redirect, url_for, abort, render_template
)

from utils.crypto import CryptoManager
from utils.logger import get_logger


logger = get_logger(__name__)


# ============================================================
# SESSION AUTH (bcrypt o'rniga CryptoManager PBKDF2 600k)
# ============================================================

class SessionAuth:
    """
    Session asosidagi auth — birinchi ishga tushishda admin parol o'rnatiladi.

    Parol PBKDF2-HMAC-SHA256 + 600k iteratsiya bilan saqlanadi
    (CryptoManager allaqachon ishlatiladi).

    Storage:
        data/auth.dat — base64 hex (salt || hash), DPAPI fernet bilan shifrlangan
    """

    AUTH_FILE = "auth.dat"
    ENV_PASSWORD = "AGENT_ADMIN_PASSWORD"
    DEFAULT_PASSWORD = "admin123"  # Faqat dastlabki sozlash uchun (zudlik bilan o'zgartirish kerak)

    def __init__(self, data_dir: str):
        self._data_dir = data_dir
        self._auth_path = os.path.join(data_dir, self.AUTH_FILE)
        self._crypto = CryptoManager()
        self._lock = threading.Lock()
        # Default parol uchun ogohlantirish bayrog'i
        self._default_warning_shown = False
        self._ensure_initial_password()

    def _ensure_initial_password(self) -> None:
        """Birinchi marta — env yoki DEFAULT bilan parol hash yaratish."""
        if os.path.exists(self._auth_path):
            return
        env_pw = os.environ.get(self.ENV_PASSWORD)
        initial = env_pw if env_pw else self.DEFAULT_PASSWORD
        if not env_pw:
            logger.warning(
                f"Default admin parol o'rnatilmoqda. "
                f"ZUDLIK BILAN sozlamalar UI orqali o'zgartiring!"
            )
        self.set_password(initial)

    def set_password(self, new_password: str) -> None:
        """Yangi parol o'rnatish (hash + salt)."""
        if len(new_password) < 6:
            raise ValueError("Parol kamida 6 belgi bo'lishi kerak")
        hash_bytes, salt = self._crypto.hash_password(new_password)
        # Format: salt(16 bayt) || hash(32 bayt) = 48 bayt
        raw = salt + hash_bytes
        # Disk'ga Fernet bilan shifrlangan holda
        encrypted = self._crypto.encrypt(raw)
        os.makedirs(self._data_dir, exist_ok=True)
        with self._lock:
            with open(self._auth_path, "wb") as f:
                f.write(encrypted)

    def verify_password(self, password: str) -> bool:
        """Parolni tekshirish."""
        if not os.path.exists(self._auth_path):
            return False
        try:
            with self._lock, open(self._auth_path, "rb") as f:
                encrypted = f.read()
            raw = self._crypto.decrypt(encrypted)
            salt = raw[:16]
            stored_hash = raw[16:]
            return self._crypto.verify_password(password, stored_hash, salt)
        except Exception as e:
            logger.error(f"Parol tekshirish xatosi: {e}")
            return False

    def is_default_password(self) -> bool:
        """Default parol hali o'rnatilganmi (UI ogohlantirishi uchun)."""
        return self.verify_password(self.DEFAULT_PASSWORD)


# ============================================================
# CSRF PROTECTION
# ============================================================

class CSRFProtection:
    """
    Per-session CSRF token.

    State-changing endpointlarda (POST/PUT/DELETE) X-CSRF-Token header
    yoki form maydoni `csrf_token` talab qilinadi.
    """

    TOKEN_KEY = "_csrf_token"
    HEADER_NAME = "X-CSRF-Token"

    @classmethod
    def get_token(cls) -> str:
        """Joriy session uchun token (yo'q bo'lsa yaratiladi)."""
        token = session.get(cls.TOKEN_KEY)
        if not token:
            token = secrets.token_urlsafe(32)
            session[cls.TOKEN_KEY] = token
        return token

    @classmethod
    def validate(cls) -> bool:
        """So'rovdagi tokenni tekshirish."""
        expected = session.get(cls.TOKEN_KEY)
        if not expected:
            return False
        provided = (
            request.headers.get(cls.HEADER_NAME)
            or (request.form.get("csrf_token") if request.form else None)
            or (
                request.get_json(silent=True, force=False) or {}
            ).get("csrf_token")
            if request.is_json
            else None
        )
        # Fallback: header yoki form
        if provided is None:
            provided = (
                request.headers.get(cls.HEADER_NAME)
                or (request.form.get("csrf_token") if request.form else None)
            )
        if not provided:
            return False
        return secrets.compare_digest(str(provided), str(expected))


# ============================================================
# RATE LIMITER (sliding window, in-memory)
# ============================================================

class RateLimiter:
    """
    In-memory rate limiter — endpoint+IP bo'yicha sliding window.

    Hech qaysi tashqi dep talab qilmaydi (Redis emas).
    Restart'da metrlar yo'qoladi (lekin DoS himoyasi shu daqiqada kifoya).
    """

    def __init__(self):
        # key: (ip, endpoint) -> deque[timestamp]
        self._buckets: Dict[Tuple[str, str], deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, ip: str, endpoint: str, max_requests: int, window_sec: int) -> bool:
        """
        Rate limit'ni tekshirish.

        Returns:
            True — ruxsat berildi, False — limit oshib ketdi
        """
        now = time.time()
        cutoff = now - window_sec
        key = (ip, endpoint)
        with self._lock:
            bucket = self._buckets[key]
            # Eski yozuvlarni tozalash
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                return False
            bucket.append(now)
            return True

    def cleanup(self) -> None:
        """Eski (1 soatdan eski) bucketlarni tozalash (kelajakda davriy task)."""
        now = time.time()
        with self._lock:
            empty_keys = [
                k for k, v in self._buckets.items()
                if not v or (now - v[-1]) > 3600
            ]
            for k in empty_keys:
                del self._buckets[k]


# Singleton instance
_RATE_LIMITER = RateLimiter()


def get_rate_limiter() -> RateLimiter:
    return _RATE_LIMITER


# ============================================================
# DECORATORS va MIDDLEWARE
# ============================================================

def login_required(fn: Callable) -> Callable:
    """Endpoint uchun auth talab qilish."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("_auth_ok"):
            # API endpointlari uchun 401, sahifa uchun redirect
            if request.path.startswith("/api/"):
                abort(401)
            return redirect(url_for("login_page", next=request.path))
        return fn(*args, **kwargs)
    return wrapper


def csrf_required(fn: Callable) -> Callable:
    """State-changing endpoint uchun CSRF token."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if not CSRFProtection.validate():
                logger.warning(f"CSRF rad: {request.path} {request.remote_addr}")
                abort(403)
        return fn(*args, **kwargs)
    return wrapper


def rate_limit(max_requests: int = 60, window_sec: int = 60) -> Callable:
    """
    Dekorator: endpoint uchun rate limit.

    Args:
        max_requests: window davomida maksimal so'rov
        window_sec: window davomiyligi (sek)
    """
    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            ip = request.remote_addr or "unknown"
            endpoint = request.endpoint or request.path
            if not _RATE_LIMITER.check(ip, endpoint, max_requests, window_sec):
                logger.warning(f"Rate limit: {ip} {endpoint}")
                return Response("Too Many Requests", status=429)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def apply_security_headers(response: Response) -> Response:
    """
    HTTP javob headerlariga xavfsizlik qo'shish.

    Flask after_request hook sifatida ishlatish.
    """
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    # CSP — Tailwind CDN va Lucide ishlatiladi
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        "media-src 'self' blob:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'"
    )
    # MJPEG endpoint uchun nosniff zarar yetkazadi — exclusion
    if "multipart/x-mixed-replace" in response.headers.get("Content-Type", ""):
        response.headers.pop("X-Content-Type-Options", None)
    return response


def install_security(app: Flask, data_dir: str) -> SessionAuth:
    """
    Flask app'ga to'liq xavfsizlik o'rnatish.

    Args:
        app: Flask ilovasi
        data_dir: Session va auth fayllar uchun

    Returns:
        SessionAuth: O'rnatilgan auth (parol o'zgartirish uchun)
    """
    # Session secret key — har dastur ishga tushishida o'zgaradi (xavfsiz)
    # Production'da DPAPI shifrlangan disk fayl ham mumkin
    secret_key_path = os.path.join(data_dir, "session.key")
    if os.path.exists(secret_key_path):
        with open(secret_key_path, "rb") as f:
            app.secret_key = f.read()
    else:
        app.secret_key = secrets.token_bytes(32)
        os.makedirs(data_dir, exist_ok=True)
        with open(secret_key_path, "wb") as f:
            f.write(app.secret_key)
        try:
            os.chmod(secret_key_path, 0o600)
        except Exception:
            pass

    # Cookie xususiyatlari
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=False,  # localhost — HTTPS yo'q
        PERMANENT_SESSION_LIFETIME=3600,  # 1 soat
    )

    auth = SessionAuth(data_dir)
    app.config["AUTH"] = auth

    # Login/logout endpointlari
    @app.route("/login", methods=["GET", "POST"])
    @rate_limit(max_requests=10, window_sec=60)
    def login_page():
        error = None
        if request.method == "POST":
            password = request.form.get("password", "")
            if auth.verify_password(password):
                session["_auth_ok"] = True
                session.permanent = True
                # CSRF token yaratish
                CSRFProtection.get_token()
                next_url = request.args.get("next", "/")
                # Open redirect himoyasi
                if not next_url.startswith("/") or next_url.startswith("//"):
                    next_url = "/"
                return redirect(next_url)
            error = "Parol noto'g'ri"
            logger.warning(f"Login muvaffaqiyatsiz: {request.remote_addr}")
        # Login sahifasi inline (template'siz, kichik)
        return _render_login(error)

    @app.route("/logout", methods=["POST", "GET"])
    def logout_page():
        session.clear()
        return redirect(url_for("login_page"))

    # Auth-ni har sahifa uchun talab qilish (login va static dan tashqari)
    EXEMPT = {"login_page", "logout_page", "static"}

    @app.before_request
    def _enforce_auth():
        endpoint = request.endpoint or ""
        # Static, login, logout — ochiq
        if any(endpoint == e or endpoint.endswith("." + e) for e in EXEMPT):
            return None
        # Auth tekshiruvi
        if not session.get("_auth_ok"):
            if request.path.startswith("/api/"):
                abort(401)
            return redirect(url_for("login_page", next=request.path))
        # CSRF — state-changing methodlar
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            # GET safe — token API'larida tekshirilmaydi (ushbu daqiqada hozir
            # CSRF token har request'da yangilanmaydi, faqat tekshiriladi).
            if not CSRFProtection.validate():
                logger.warning(f"CSRF rad: {endpoint} {request.remote_addr}")
                abort(403)

    @app.after_request
    def _add_security_headers(response):
        return apply_security_headers(response)

    # CSRF token endpoint — JS dan o'qish uchun
    @app.route("/api/csrf-token")
    def api_csrf_token():
        return {"csrf_token": CSRFProtection.get_token()}

    return auth


def _render_login(error: Optional[str]) -> str:
    """Login sahifasi (inline HTML)."""
    error_html = (
        f'<p style="color: #ef4444; margin: 0.5rem 0;">{error}</p>'
        if error else ""
    )
    return f"""<!doctype html>
<html lang="uz">
<head>
    <meta charset="utf-8">
    <title>Maktab Agenti — Kirish</title>
    <style>
        body {{
            font-family: system-ui, -apple-system, sans-serif;
            background: #0f172a;
            color: #e2e8f0;
            display: flex;
            min-height: 100vh;
            align-items: center;
            justify-content: center;
            margin: 0;
        }}
        .card {{
            background: #1e293b;
            padding: 2.5rem;
            border-radius: 0.5rem;
            min-width: 320px;
            box-shadow: 0 10px 25px rgba(0,0,0,.3);
        }}
        h1 {{ margin: 0 0 1.5rem 0; font-size: 1.4rem; }}
        input {{
            width: 100%;
            padding: 0.6rem;
            border-radius: 0.3rem;
            border: 1px solid #475569;
            background: #0f172a;
            color: #e2e8f0;
            box-sizing: border-box;
            margin-bottom: 1rem;
        }}
        button {{
            width: 100%;
            padding: 0.6rem;
            background: #3b82f6;
            color: white;
            border: 0;
            border-radius: 0.3rem;
            font-weight: 600;
            cursor: pointer;
        }}
        button:hover {{ background: #2563eb; }}
    </style>
</head>
<body>
    <form class="card" method="post">
        <h1>Maktab Agenti — Kirish</h1>
        <input type="password" name="password" placeholder="Admin parol" autofocus required>
        {error_html}
        <button type="submit">Kirish</button>
    </form>
</body>
</html>"""
