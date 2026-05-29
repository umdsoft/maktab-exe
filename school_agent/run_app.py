#!/usr/bin/env python
"""
Maktab Agenti - Web sozlamalar oynasi (pywebview + Flask).

Flask lokal serverni alohida thread'da ishga tushiradi va
pywebview native oynada ko'rsatadi. Brauzer talab qilinmaydi,
bitta .exe ichida ishlaydi.

Ishga tushirish:
    py run_app.py

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import os
import socket
import sys
import threading
from pathlib import Path

# Loyiha yo'lini qo'shish
sys.path.insert(0, str(Path(__file__).parent))

# OpenCV thread'larini boshlang'ich bosqichda cheklash (S1.W13)
# main.py module-level qiladi, lekin run_app.py main.py'ni import qilmaydi.
# Web MJPEG endpoint ham OpenCV ishlatadi — GIL contention oldini olish.
import cv2  # noqa: E402

cv2.setNumThreads(1)
cv2.setUseOptimized(True)

import webview  # noqa: E402

from utils.logger import get_logger, setup_logger  # noqa: E402
from web.app import create_app  # noqa: E402

# Logger setup — S1.W12 (oldin chaqirilmas edi: JSON log + token redact ishlamasdi)
# AGENT_LOG_JSON=1 env bilan production JSON format
_json_format = os.environ.get("AGENT_LOG_JSON", "").lower() in ("1", "true", "yes")
setup_logger(debug=False, json_format=_json_format)

logger = get_logger(__name__)

WINDOW_TITLE = "Maktab Agenti — Sozlamalar"
WINDOW_WIDTH = 1100
WINDOW_HEIGHT = 760


def _find_free_port() -> int:
    """Bo'sh TCP portni topish."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run_flask(app, port: int) -> None:
    """Flask serverni ishga tushirish (thread ichida)."""
    # use_reloader=False - thread ichida reloader ishlamaydi
    # threaded=True - bir vaqtda bir nechta so'rov (WAL SQLite xavfsiz)
    app.run(
        host="127.0.0.1",
        port=port,
        debug=False,
        use_reloader=False,
        threaded=True,
    )


def main() -> None:
    """Ilovani ishga tushirish."""
    port = _find_free_port()
    app = create_app()

    # Flask'ni daemon thread'da ishga tushirish
    flask_thread = threading.Thread(
        target=_run_flask,
        args=(app, port),
        daemon=True,
        name="FlaskServer",
    )
    flask_thread.start()
    logger.info("Flask server ishga tushdi: http://127.0.0.1:%d", port)

    # pywebview native oyna
    webview.create_window(
        WINDOW_TITLE,
        f"http://127.0.0.1:{port}",
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=(900, 600),
        text_select=True,
    )

    # Bloklaydi - oyna yopilguncha
    webview.start()
    logger.info("Oyna yopildi, ilova to'xtatildi")


if __name__ == "__main__":
    main()
