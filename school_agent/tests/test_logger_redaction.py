"""
SensitiveDataFilter — log redaction testlari.

Eng muhimi: sir `record.args` ichida bo'lsa ham redact qilinishi
(masalan `logger.info("Kamera %s", rtsp_url)`).
"""

import logging

from utils.logger import SensitiveDataFilter


def _render(msg, *args):
    """Filterdan o'tkazib, yakuniy (redact qilingan) xabarni qaytaradi."""
    record = logging.LogRecord(
        name="t", level=logging.INFO, pathname=__file__, lineno=1,
        msg=msg, args=args, exc_info=None,
    )
    SensitiveDataFilter().filter(record)
    return record.getMessage()


def test_redacts_rtsp_password_in_msg():
    out = _render("Ulanish: rtsp://admin:secretpass@10.0.0.5:554/stream")
    assert "secretpass" not in out
    assert "rtsp://***:***@" in out


def test_redacts_rtsp_password_in_args():
    # Sir %s argument ichida — eski filter buni o'tkazib yuborardi
    out = _render("Kamera %s ishga tushdi", "rtsp://user:p4ssw0rd@cam/1")
    assert "p4ssw0rd" not in out
    assert "rtsp://***:***@" in out


def test_redacts_client_secret_json():
    out = _render('{"client_id": "x", "client_secret": "supersecret123"}')
    # Asosiy maqsad: sir qiymati log'da qolmasin (qaysi marker bilan
    # almashtirilishi muhim emas — `secret=***` yoki `<REDACTED>`).
    assert "supersecret123" not in out
    assert "***" in out or "REDACTED" in out


def test_redacts_jwt_token_in_args():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.abc123def456"
    out = _render("Token: %s", jwt)
    assert "abc123def456" not in out
    assert "<JWT_REDACTED>" in out


def test_plain_message_unchanged():
    out = _render("Oddiy xabar %d ta kamera", 5)
    assert out == "Oddiy xabar 5 ta kamera"


def test_args_cleared_after_filter():
    record = logging.LogRecord(
        name="t", level=logging.INFO, pathname=__file__, lineno=1,
        msg="x=%s", args=("rtsp://u:p@h/1",), exc_info=None,
    )
    SensitiveDataFilter().filter(record)
    # Render qilingach args tozalanadi — qayta format bo'lmaydi
    assert record.args is None
    assert "p@h" not in record.getMessage()
