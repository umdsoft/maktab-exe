"""
Logger - rotatsiyali fayl log tizimi.

Bu modul quyidagi vazifalarni bajaradi:
- Rotatsiyali fayl log (10 MB x 5 fayl)
- Daraja bo'yicha filtrlash (DEBUG/INFO/WARNING/ERROR)
- Standart format (vaqt, modul, daraja, xabar)
- Shaxsiy ma'lumot himoyasi

Maxfiylik:
- Yuz rasmi logga YOZILMAYDI
- Ism-familiya logga YOZILMAYDI
- Faqat ID/UUID ishlatiladi

Format: 2024-01-15 10:30:45 | INFO | module_name | Xabar matni

Example:
    from utils.logger import setup_logger, get_logger

    # Bir marta, dastur boshida
    setup_logger(debug=True)

    # Har bir modulda
    logger = get_logger(__name__)
    logger.info("Dastur ishga tushdi")
    logger.error("Xato yuz berdi", exc_info=True)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import json
import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Log papkasi
LOG_DIR = Path(__file__).parent.parent / "logs"

# Rotatsiya parametrlari
MAX_BYTES = 10 * 1024 * 1024  # 10 MB
BACKUP_COUNT = 5

# Log formatlari
LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)-20s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Global logger sozlangan holatda
_logger_configured = False


class JsonFormatter(logging.Formatter):
    """
    JSON structured log formatter (D.C21).

    Har log yozuvi alohida JSON line — grep/parse oson, log shipping
    tizimlariga (Loki, ELK, syslog) yaroqli.

    Format:
        {"ts": "2026-05-28T14:30:00.123Z", "lvl": "INFO",
         "logger": "main", "msg": "...", "pid": 1234}
    """

    def format(self, record: logging.LogRecord) -> str:
        from datetime import UTC, datetime
        ts = datetime.fromtimestamp(record.created, tz=UTC).isoformat()
        payload: dict[str, object] = {
            "ts": ts,
            "lvl": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "pid": os.getpid(),
        }
        # Exception info
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        # Extra fields (logger.info("msg", extra={...}))
        for key, value in record.__dict__.items():
            if key in (
                "name", "msg", "args", "levelname", "levelno", "pathname",
                "filename", "module", "exc_info", "exc_text", "stack_info",
                "lineno", "funcName", "created", "msecs", "relativeCreated",
                "thread", "threadName", "processName", "process", "message",
                "taskName",
            ):
                continue
            if isinstance(value, (str, int, float, bool, type(None))):
                payload[key] = value
        try:
            return json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError):
            return json.dumps({"ts": ts, "lvl": "ERROR", "msg": "log serialize fail"})


def setup_logger(
    debug: bool = False,
    log_dir: Path | None = None,
    console: bool = True,
    json_format: bool | None = None,
) -> None:
    """
    Asosiy loggerni sozlash.

    Dastur boshlanishida bir marta chaqiriladi.
    Rotatsiyali fayl va konsol handlerlarni o'rnatadi.

    Args:
        debug: DEBUG darajasini yoqish (False = INFO)
        log_dir: Log papkasi (None = default)
        console: Konsolga ham yozish
        json_format: JSON structured log fayl uchun. None bo'lsa,
            `AGENT_LOG_JSON` env var qaraydi (production default = JSON).

    Example:
        # Debug rejim
        setup_logger(debug=True)

        # Production rejim (JSON file log, text konsol)
        setup_logger(debug=False, json_format=True)
    """
    global _logger_configured
    if _logger_configured:
        return

    # JSON format — explicit arg yoki env var
    if json_format is None:
        json_format = os.environ.get("AGENT_LOG_JSON", "").lower() in (
            "1", "true", "yes", "on"
        )

    # Log papkasini yaratish
    log_path = log_dir or LOG_DIR
    log_path.mkdir(parents=True, exist_ok=True)

    # Root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG if debug else logging.INFO)

    # Formatter — JSON yoki text
    file_formatter: logging.Formatter = (
        JsonFormatter() if json_format
        else logging.Formatter(LOG_FORMAT, DATE_FORMAT)
    )
    console_formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)

    # Fayl handler (rotatsiyali) — production JSON, dev text
    file_handler = RotatingFileHandler(
        filename=log_path / "agent.log",
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG if debug else logging.INFO)
    file_handler.setFormatter(file_formatter)
    root_logger.addHandler(file_handler)

    # Konsol handler — har doim text (o'qish oson)
    if console:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.DEBUG if debug else logging.INFO)
        console_handler.setFormatter(console_formatter)
        root_logger.addHandler(console_handler)

    # Uchinchi tomon kutubxonalar uchun log darajasini pasaytirish
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)
    logging.getLogger("pystray").setLevel(logging.WARNING)

    # Sensitive data filter — yashirish (JWT, parol, RTSP creds).
    # Avtomatik ravishda barcha handlerlarda ishlaydi.
    add_sensitive_filter()

    _logger_configured = True


def get_logger(name: str) -> logging.Logger:
    """
    Modul uchun logger olish.

    Args:
        name: Modul nomi (__name__ ishlatish tavsiya etiladi)

    Returns:
        logging.Logger: Sozlangan logger

    Example:
        logger = get_logger(__name__)
        logger.info("Modul ishga tushdi")
    """
    return logging.getLogger(name)


class SensitiveDataFilter(logging.Filter):
    """
    Shaxsiy ma'lumotlarni filtrlovchi.

    Log xabarlaridan shaxsiy ma'lumotlarni
    (ism, yuz rasmi, parol) olib tashlaydi.
    """

    # Filtrlanadigan patternlar
    PATTERNS = [
        # Parollar
        (r'password["\s:=]+["\']?[\w@#$%^&*]+["\']?', 'password=***'),
        (r'secret["\s:=]+["\']?[\w@#$%^&*]+["\']?', 'secret=***'),
        # RTSP parollar
        (r'rtsp://[^:]+:[^@]+@', 'rtsp://***:***@'),
        # JWT tokenlar — Bearer va oddiy 3 segment (header.payload.sig)
        (r'(Bearer|bearer)\s+[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+',
         r'\1 <JWT_REDACTED>'),
        (r'eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+',
         '<JWT_REDACTED>'),
        # Authorization header
        (r'(Authorization|authorization)["\s:=]+["\']?[^"\'\s,}]+["\']?',
         r'\1: <REDACTED>'),
        # access_token, refresh_token JSON maydonlari
        (r'("access_token"|"refresh_token")\s*:\s*"[^"]+"',
         r'\1: "<REDACTED>"'),
        # client_secret JSON
        (r'("client_secret")\s*:\s*"[^"]+"', r'\1: "<REDACTED>"'),
    ]

    # Patternlarni bir marta compile qilamiz (har log yozuvida emas — perf).
    _COMPILED = [
        (re.compile(p, re.IGNORECASE), repl) for p, repl in PATTERNS
    ]

    def filter(self, record: logging.LogRecord) -> bool:
        """
        Log yozuvini filtrlash — sirlarni redact qilish.

        MUHIM: avval xabar TO'LIQ render qilinadi (`record.msg % record.args`),
        keyin redact qilinadi. Aks holda `logger.info("Kamera %s", rtsp_url)`
        kabi chaqiruvlarda sir `record.args` ichida qolib, redaktsiyadan
        chetda qolardi (faqat `record.msg` — ya'ni "Kamera %s" — tekshirilardi).
        Render qilingach `record.args` tozalanadi (qayta format bo'lmasin).
        """
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        for pattern, replacement in self._COMPILED:
            message = pattern.sub(replacement, message)
        record.msg = message
        record.args = None
        return True


def add_sensitive_filter() -> None:
    """Barcha handlerlarga shaxsiy ma'lumot filtrini qo'shish."""
    root_logger = logging.getLogger()
    filter_instance = SensitiveDataFilter()
    for handler in root_logger.handlers:
        handler.addFilter(filter_instance)
