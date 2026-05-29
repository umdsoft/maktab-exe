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

import os
import secrets
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from functools import wraps

from flask import Flask, Response, abort, redirect, request, session, url_for

from utils.audit_log import Events, audit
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

    Account lockout:
        5 marta ketma-ket noto'g'ri urinish → 5 daqiqaga blokirovka
        (IP rate limit BILAN BIRGA — defense in depth).
    """

    AUTH_FILE = "auth.dat"
    ENV_PASSWORD = "AGENT_ADMIN_PASSWORD"
    DEFAULT_PASSWORD = "admin123"  # Faqat dastlabki sozlash uchun (zudlik bilan o'zgartirish kerak)
    MAX_FAILED_ATTEMPTS = 5
    LOCKOUT_DURATION_SEC = 300  # 5 daqiqa

    def __init__(self, data_dir: str):
        self._data_dir = data_dir
        self._auth_path = os.path.join(data_dir, self.AUTH_FILE)
        self._crypto = CryptoManager()
        self._lock = threading.Lock()
        # Account lockout state (account-level, IP siz)
        self._failed_attempts = 0
        self._lockout_until: float = 0.0
        self._ensure_initial_password()

    def is_locked_out(self) -> bool:
        """Account bloklangan holatdami?"""
        with self._lock:
            return time.time() < self._lockout_until

    def lockout_remaining_sec(self) -> int:
        """Bloklangan vaqt qoldig'i (sek)."""
        with self._lock:
            remaining = self._lockout_until - time.time()
            return max(0, int(remaining))

    def _record_failure(self) -> None:
        """Noto'g'ri urinishni qayd qilish, kerak bo'lsa lockout."""
        with self._lock:
            self._failed_attempts += 1
            if self._failed_attempts >= self.MAX_FAILED_ATTEMPTS:
                self._lockout_until = time.time() + self.LOCKOUT_DURATION_SEC
                logger.warning(
                    f"Account bloklandi: {self._failed_attempts} ta xato urinish, "
                    f"{self.LOCKOUT_DURATION_SEC} sek davomida"
                )

    def _record_success(self) -> None:
        """Muvaffaqiyatli urinish — sanog'ich va lockout reset."""
        with self._lock:
            self._failed_attempts = 0
            self._lockout_until = 0.0

    def _ensure_initial_password(self) -> None:
        """Birinchi marta — env yoki DEFAULT bilan parol hash yaratish."""
        if os.path.exists(self._auth_path):
            return
        env_pw = os.environ.get(self.ENV_PASSWORD)
        initial = env_pw if env_pw else self.DEFAULT_PASSWORD
        if not env_pw:
            logger.warning(
                "Default admin parol o'rnatilmoqda. "
                "ZUDLIK BILAN sozlamalar UI orqali o'zgartiring!"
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
        with self._lock, open(self._auth_path, "wb") as f:
            f.write(encrypted)

    def _check_password(self, password: str) -> bool:
        """
        Parolni saqlangan hash bilan solishtirish — lockout/counter
        SIDE-EFFECT'larisiz (faqat sof taqqoslash).

        Bu `verify_password` (lockout state'ni boshqaradi) va
        `is_default_password` (status tekshiruvi, state'ga tegmaydi)
        uchun umumiy yadro.
        """
        if not os.path.exists(self._auth_path):
            return False
        with open(self._auth_path, "rb") as f:
            encrypted = f.read()
        raw = self._crypto.decrypt(encrypted)
        salt = raw[:16]
        stored_hash = raw[16:]
        return self._crypto.verify_password(password, stored_hash, salt)

    def verify_password(self, password: str) -> bool:
        """
        Parolni tekshirish (lockout bilan).

        Account bloklangan bo'lsa, har qanday parol uchun False.
        Muvaffaqiyat/muvaffaqiyatsizlik lockout counter'ga yoziladi.
        """
        # Lockout tekshiruvi
        if self.is_locked_out():
            return False

        try:
            is_valid = self._check_password(password)
        except Exception as e:
            logger.error(f"Parol tekshirish xatosi: {e}")
            self._record_failure()
            return False

        if is_valid:
            self._record_success()
        else:
            self._record_failure()
        return is_valid

    def is_default_password(self) -> bool:
        """
        Default parol hali o'rnatilganmi (UI ogohlantirishi uchun).

        MUHIM: bu status tekshiruvi — lockout counter'ga TEGMAYDI.
        (Oldin `verify_password` chaqirardi: default bo'lmagan hisobda
        har chaqiruv `_record_failure()` ni oshirib, qonuniy adminni
        bloklab qo'yardi — masalan `GET /change-password` har yuklanishda.)
        """
        try:
            return self._check_password(self.DEFAULT_PASSWORD)
        except Exception:
            return False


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
        """
        So'rovdagi tokenni tekshirish.

        Token manbai (priority bo'yicha):
            1. X-CSRF-Token header (eng ishonchli)
            2. JSON body['csrf_token'] (agar Content-Type JSON)
            3. Form maydoni 'csrf_token'

        Constant-time comparison ishlatilgan.
        """
        expected = session.get(cls.TOKEN_KEY)
        if not expected:
            return False

        # 1. Header — birinchi navbatda
        provided = request.headers.get(cls.HEADER_NAME)

        # 2. JSON body (faqat agar Content-Type JSON va header yo'q)
        if not provided and request.is_json:
            body = request.get_json(silent=True) or {}
            provided = body.get("csrf_token")

        # 3. Form maydoni (form-encoded)
        if not provided and request.form:
            provided = request.form.get("csrf_token")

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

    Davriy cleanup: install_security() background thread'da har 1 soat
    chaqiradi (memory leak oldini olish).
    """

    def __init__(self):
        # key: (ip, endpoint) -> deque[timestamp]
        self._buckets: dict[tuple[str, str], deque] = defaultdict(deque)
        self._lock = threading.Lock()
        # Davriy cleanup thread
        self._cleanup_thread: threading.Thread | None = None
        self._cleanup_stop = threading.Event()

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
        """Eski (1 soatdan eski) bucketlarni tozalash."""
        now = time.time()
        with self._lock:
            empty_keys = [
                k for k, v in self._buckets.items()
                if not v or (now - v[-1]) > 3600
            ]
            for k in empty_keys:
                del self._buckets[k]

    def start_periodic_cleanup(self, interval_sec: int = 3600) -> None:
        """Davriy cleanup thread'ni boshlash (C.C15)."""
        if self._cleanup_thread and self._cleanup_thread.is_alive():
            return

        def _loop():
            while not self._cleanup_stop.wait(timeout=interval_sec):
                try:
                    self.cleanup()
                except Exception:
                    pass

        self._cleanup_stop.clear()
        self._cleanup_thread = threading.Thread(
            target=_loop, name="ratelimit-cleanup", daemon=True
        )
        self._cleanup_thread.start()

    def stop_periodic_cleanup(self) -> None:
        """Cleanup thread'ni to'xtatish."""
        self._cleanup_stop.set()
        if self._cleanup_thread:
            self._cleanup_thread.join(timeout=2.0)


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
    # CSP — Tailwind/Lucide LOKAL static/ fayllardan yuklanadi (CDN emas,
    # offline EXE). Shuning uchun script/style-src 'self' yetarli.
    # 'unsafe-inline' base.html'dagi inline init script'lar uchun kerak
    # (tailwind.config, lucide.createIcons()). Kelajak hardening: nonce
    # asosidagi CSP (inline script'larni nonce yoki tashqi faylga ko'chirish).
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

    # Rate limiter davriy cleanup (C.C15) — memory leak oldini olish
    _RATE_LIMITER.start_periodic_cleanup(interval_sec=3600)

    # Login/logout endpointlari
    @app.route("/login", methods=["GET", "POST"])
    @rate_limit(max_requests=10, window_sec=60)
    def login_page():
        error = None
        # Account lockout tekshiruvi
        if auth.is_locked_out():
            remaining = auth.lockout_remaining_sec()
            error = (
                f"Hisob {remaining // 60} daq {remaining % 60} sek "
                f"davomida bloklangan (juda ko'p xato urinish)"
            )
            return _render_login(error)

        if request.method == "POST":
            password = request.form.get("password", "")
            if auth.verify_password(password):
                session["_auth_ok"] = True
                session.permanent = True
                # CSRF token yaratish
                CSRFProtection.get_token()
                audit(
                    Events.LOGIN_OK,
                    actor=request.remote_addr or "unknown",
                    default_password=str(password == auth.DEFAULT_PASSWORD),
                )
                # Default parol bilan kirgan bo'lsa — parol o'zg. sahifasiga
                if password == auth.DEFAULT_PASSWORD:
                    logger.warning(
                        f"Default parol bilan kirildi ({request.remote_addr}) "
                        f"— change-password sahifasiga yo'naltirildi"
                    )
                    return redirect(url_for("change_password_page"))
                next_url = request.args.get("next", "/")
                # Open redirect himoyasi
                if not next_url.startswith("/") or next_url.startswith("//"):
                    next_url = "/"
                return redirect(next_url)
            error = "Parol noto'g'ri"
            logger.warning(f"Login muvaffaqiyatsiz: {request.remote_addr}")
            audit(Events.LOGIN_FAIL, actor=request.remote_addr or "unknown")
            if auth.is_locked_out():
                audit(
                    Events.LOGIN_LOCKOUT,
                    actor=request.remote_addr or "unknown",
                    duration_sec=auth.LOCKOUT_DURATION_SEC,
                )
        # Login sahifasi inline (template'siz, kichik)
        return _render_login(error)

    @app.route("/logout", methods=["POST", "GET"])
    def logout_page():
        audit(Events.LOGOUT, actor=request.remote_addr or "unknown")
        session.clear()
        return redirect(url_for("login_page"))

    # Auth-ni har sahifa uchun talab qilish (login va static dan tashqari)
    # change_password_page auth talab qiladi (EXEMPT emas) — chunki user
    # login qilganidan keyin parolni o'zgartiradi.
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

    # Parol o'zgartirish endpointi (JSON API)
    @app.route("/api/change-password", methods=["POST"])
    @rate_limit(max_requests=5, window_sec=60)
    def api_change_password():
        body = request.get_json(silent=True) or {}
        current = body.get("current_password", "")
        new_pw = body.get("new_password", "")
        confirm = body.get("confirm_password", "")

        if not auth.verify_password(current):
            logger.warning(f"Parol o'zg.: noto'g'ri current pw ({request.remote_addr})")
            return {"success": False, "error": "Joriy parol noto'g'ri"}, 400
        if new_pw != confirm:
            return {"success": False, "error": "Yangi parollar mos kelmaydi"}, 400
        if len(new_pw) < 8:
            return {"success": False, "error": "Yangi parol kamida 8 belgi bo'lishi kerak"}, 400
        if new_pw == auth.DEFAULT_PASSWORD:
            return {"success": False, "error": "Default parol ishlatib bo'lmaydi"}, 400
        try:
            auth.set_password(new_pw)
        except ValueError as e:
            return {"success": False, "error": str(e)}, 400
        logger.info(f"Admin parol o'zgartirildi ({request.remote_addr})")
        audit(Events.PASSWORD_CHANGE, actor=request.remote_addr or "unknown")
        return {"success": True}

    # Parol o'zgartirish sahifasi (inline HTML)
    @app.route("/change-password")
    def change_password_page():
        is_default = auth.is_default_password()
        return _render_change_password(is_default)

    return auth


def _render_change_password(is_default: bool) -> str:
    """Parol o'zgartirish sahifasi (inline HTML)."""
    warning = ""
    if is_default:
        warning = (
            '<div style="background:#fef3c7;border-left:4px solid #f59e0b;'
            'padding:0.75rem 1rem;border-radius:0.3rem;margin-bottom:1rem;'
            'color:#78350f;font-size:0.9rem;">'
            "⚠️ Siz hali default parolni ishlatyapsiz (<code>admin123</code>). "
            "Iltimos, zudlik bilan kuchli parolga o'zgartiring!"
            "</div>"
        )
    return f"""<!doctype html>
<html lang="uz">
<head>
    <meta charset="utf-8">
    <title>Parol o'zgartirish · Maktab Agenti</title>
    <style>
        body {{ font-family: system-ui, -apple-system, sans-serif;
               background: #0f172a; color: #e2e8f0;
               display: flex; min-height: 100vh; align-items: center;
               justify-content: center; margin: 0; }}
        .card {{ background: #1e293b; padding: 2.5rem; border-radius: 0.5rem;
                min-width: 380px; box-shadow: 0 10px 25px rgba(0,0,0,.3); }}
        h1 {{ margin: 0 0 1.5rem 0; font-size: 1.4rem; }}
        label {{ display:block; font-size:0.85rem; color:#94a3b8;
                margin-bottom:0.3rem; }}
        input {{ width: 100%; padding: 0.6rem; border-radius: 0.3rem;
                border: 1px solid #475569; background: #0f172a; color: #e2e8f0;
                box-sizing: border-box; margin-bottom: 1rem; }}
        button {{ width: 100%; padding: 0.6rem; background: #3b82f6;
                 color: white; border: 0; border-radius: 0.3rem;
                 font-weight: 600; cursor: pointer; }}
        button:hover {{ background: #2563eb; }}
        .msg {{ margin-top: 1rem; padding: 0.75rem; border-radius: 0.3rem;
               font-size: 0.85rem; display: none; }}
        .msg.error {{ background:#7f1d1d; color:#fecaca; display: block; }}
        .msg.ok {{ background:#14532d; color:#bbf7d0; display: block; }}
        .row {{ margin-top: 1rem; text-align: center; }}
        .row a {{ color: #93c5fd; text-decoration: none; font-size:0.9rem; }}
    </style>
</head>
<body>
    <form class="card" id="pwForm" onsubmit="return submitPw(event)">
        <h1>Admin parolni o'zgartirish</h1>
        {warning}
        <label>Joriy parol</label>
        <input type="password" id="current_password" required autofocus>
        <label>Yangi parol (kamida 8 belgi)</label>
        <input type="password" id="new_password" required minlength="8">
        <label>Yangi parolni qaytaring</label>
        <input type="password" id="confirm_password" required minlength="8">
        <div id="msg" class="msg"></div>
        <button type="submit">Saqlash</button>
        <div class="row">
            <a href="/">⬅ Bosh sahifa</a>
        </div>
    </form>
    <script>
    async function submitPw(e) {{
        e.preventDefault();
        const msg = document.getElementById('msg');
        msg.className = 'msg';
        // CSRF token olish
        const tokResp = await fetch('/api/csrf-token');
        const tokData = await tokResp.json();
        const r = await fetch('/api/change-password', {{
            method: 'POST',
            headers: {{
                'Content-Type': 'application/json',
                'X-CSRF-Token': tokData.csrf_token,
            }},
            body: JSON.stringify({{
                current_password: document.getElementById('current_password').value,
                new_password: document.getElementById('new_password').value,
                confirm_password: document.getElementById('confirm_password').value,
            }}),
        }});
        const data = await r.json();
        if (data.success) {{
            msg.className = 'msg ok';
            msg.textContent = "✅ Parol muvaffaqiyatli o'zgartirildi. Qaytadan kiring.";
            setTimeout(() => {{ window.location.href = '/logout'; }}, 1500);
        }} else {{
            msg.className = 'msg error';
            msg.textContent = data.error || "Xato yuz berdi";
        }}
        return false;
    }}
    </script>
</body>
</html>"""


def _render_login(error: str | None) -> str:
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
