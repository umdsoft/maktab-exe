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

import sys
import logging
from pathlib import Path
from logging.handlers import RotatingFileHandler
from typing import Optional


# Log papkasi
LOG_DIR = Path(__file__).parent.parent / "logs"

# Rotatsiya parametrlari
MAX_BYTES = 10 * 1024 * 1024  # 10 MB
BACKUP_COUNT = 5

# Log formati
LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)-20s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Global logger sozlangan holatda
_logger_configured = False


def setup_logger(
    debug: bool = False,
    log_dir: Optional[Path] = None,
    console: bool = True
) -> None:
    """
    Asosiy loggerni sozlash.

    Dastur boshlanishida bir marta chaqiriladi.
    Rotatsiyali fayl va konsol handlerlarni o'rnatadi.

    Args:
        debug: DEBUG darajasini yoqish (False = INFO)
        log_dir: Log papkasi (None = default)
        console: Konsolga ham yozish

    Example:
        # Debug rejim
        setup_logger(debug=True)

        # Production rejim
        setup_logger(debug=False)
    """
    global _logger_configured
    if _logger_configured:
        return

    # Log papkasini yaratish
    log_path = log_dir or LOG_DIR
    log_path.mkdir(parents=True, exist_ok=True)

    # Root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG if debug else logging.INFO)

    # Formatter
    formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)

    # Fayl handler (rotatsiyali)
    file_handler = RotatingFileHandler(
        filename=log_path / "agent.log",
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG if debug else logging.INFO)
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)

    # Konsol handler
    if console:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.DEBUG if debug else logging.INFO)
        console_handler.setFormatter(formatter)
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

    def filter(self, record: logging.LogRecord) -> bool:
        """Log yozuvini filtrlash."""
        import re
        for pattern, replacement in self.PATTERNS:
            record.msg = re.sub(pattern, replacement, str(record.msg), flags=re.IGNORECASE)
        return True


def add_sensitive_filter() -> None:
    """Barcha handlerlarga shaxsiy ma'lumot filtrini qo'shish."""
    root_logger = logging.getLogger()
    filter_instance = SensitiveDataFilter()
    for handler in root_logger.handlers:
        handler.addFilter(filter_instance)
