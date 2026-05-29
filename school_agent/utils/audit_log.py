"""
Audit log — xavfsizlik hodisalari uchun alohida log fayli.

Standart agent.log dan ajratilgan — audit hodisalar uzoq saqlanadi
(retention 90 kun) va rotation kichikroq (har fayl 5 MB).

Yoziladigan hodisalar:
    - Login muvaffaqiyat / muvaffaqiyatsiz
    - Account lockout
    - Parol o'zgartirish
    - Admin amallar (config o'zgartirish, kamera qo'shish, o'chirish)
    - Photo upload/delete
    - Update install

Format:
    YYYY-MM-DD HH:MM:SS | EVENT_TYPE | actor=IP | details=...

Audit log SHIFRLANMAGAN (forensic uchun o'qish kerak), faqat
ACL bilan himoyalangan.
"""

import logging
import os
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

# Audit log fayl yo'li
_AUDIT_DIR = Path(__file__).parent.parent / "logs"
_AUDIT_FILE = _AUDIT_DIR / "audit.log"
_MAX_BYTES = 5 * 1024 * 1024  # 5 MB
_BACKUP_COUNT = 18  # ~ 90 kun (5 MB × 18)

_audit_logger: logging.Logger | None = None
_init_lock = threading.Lock()


def _get_audit_logger() -> logging.Logger:
    """Singleton audit logger."""
    global _audit_logger
    if _audit_logger is not None:
        return _audit_logger
    with _init_lock:
        if _audit_logger is not None:
            return _audit_logger

        _AUDIT_DIR.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger("audit")
        logger.propagate = False  # Root logger'ga uzatilmasin
        logger.setLevel(logging.INFO)

        # Rotatsiyali fayl handler
        handler = RotatingFileHandler(
            filename=str(_AUDIT_FILE),
            maxBytes=_MAX_BYTES,
            backupCount=_BACKUP_COUNT,
            encoding="utf-8",
        )
        fmt = logging.Formatter(
            "%(asctime)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(fmt)
        logger.addHandler(handler)

        # Faylga faqat egasi yoza oladigan ACL (Unix; Windows DPAPI alohida)
        try:
            os.chmod(_AUDIT_FILE, 0o600)
        except Exception:
            pass

        _audit_logger = logger
        return logger


def audit(event_type: str, actor: str = "system", **details: Any) -> None:
    """
    Audit hodisani yozish.

    Args:
        event_type: Hodisa turi (LOGIN_OK, LOGIN_FAIL, PASSWORD_CHANGE, ...)
        actor: Kim qildi (IP, user_id, "system")
        **details: Qo'shimcha kontekst (camera_id, student_id, ...)

    Example:
        audit("LOGIN_FAIL", actor="192.168.1.10", reason="wrong_password")
        audit("STUDENT_DELETE", actor="admin", student_id=42)
    """
    logger = _get_audit_logger()
    parts = [event_type, f"actor={actor}"]
    for k, v in details.items():
        # Bo'sh joy va | belgilarni qochib o'tish (log format buzilmasin)
        v_str = str(v).replace("|", "\\|").replace("\n", "\\n")
        parts.append(f"{k}={v_str}")
    logger.info(" | ".join(parts))


# Standart hodisa turlari (constants — typo'lar oldini olish)
class Events:
    LOGIN_OK = "LOGIN_OK"
    LOGIN_FAIL = "LOGIN_FAIL"
    LOGIN_LOCKOUT = "LOGIN_LOCKOUT"
    LOGOUT = "LOGOUT"
    PASSWORD_CHANGE = "PASSWORD_CHANGE"
    CSRF_REJECT = "CSRF_REJECT"
    RATE_LIMIT = "RATE_LIMIT"
    # Admin amallar
    CLASSROOM_CREATE = "CLASSROOM_CREATE"
    CLASSROOM_DELETE = "CLASSROOM_DELETE"
    CAMERA_CREATE = "CAMERA_CREATE"
    CAMERA_DELETE = "CAMERA_DELETE"
    STUDENT_CREATE = "STUDENT_CREATE"
    STUDENT_UPDATE = "STUDENT_UPDATE"
    STUDENT_DELETE = "STUDENT_DELETE"
    STUDENT_PHOTO_UPLOAD = "STUDENT_PHOTO_UPLOAD"
    STUDENT_ERASURE = "STUDENT_ERASURE"  # GDPR right-to-erasure
    TEACHER_CREATE = "TEACHER_CREATE"
    TEACHER_DELETE = "TEACHER_DELETE"
    SETTINGS_UPDATE = "SETTINGS_UPDATE"
    CONFIG_CHANGE = "CONFIG_CHANGE"  # D.C24: har config field o'zgarishi
    # Tizim
    UPDATE_INSTALL = "UPDATE_INSTALL"
    UPDATE_REJECT = "UPDATE_REJECT"
    AGENT_START = "AGENT_START"
    AGENT_STOP = "AGENT_STOP"
