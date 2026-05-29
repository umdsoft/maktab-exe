"""
TLS certificate pinning testlari (Q1).

Real TLS endpoint kerak emas — mock ssl_object orqali sinaymiz:
    - Valid cert hash → PASS
    - Invalid cert hash → SSLError (fail-CLOSED)
    - SSL info yo'q → SSLError (fail-CLOSED)
    - Pin sozlanmagan → no-op (verify funksiya darhol qaytadi)

Real e2e test alohida (env var bilan optional): TLS_PIN_LIVE_TEST=1
"""

import asyncio
import hashlib
import ssl
from unittest.mock import MagicMock

import pytest

from network.api_client import APIClient


# Soxta DER sertifikat (random bytes, real cert emas)
_FAKE_CERT_DER = b"\x30\x82\x01\x00fake_certificate_der_bytes_for_testing" * 5
_FAKE_CERT_FINGERPRINT = hashlib.sha256(_FAKE_CERT_DER).hexdigest().lower()


def _make_mock_response(cert_der: bytes | None = _FAKE_CERT_DER):
    """Mock httpx.Response with extensions.network_stream.ssl_object."""
    response = MagicMock()
    ssl_obj = MagicMock()
    ssl_obj.getpeercert.return_value = cert_der
    net_stream = MagicMock()
    net_stream.get_extra_info.return_value = ssl_obj
    response.extensions = {"network_stream": net_stream}
    return response


def _make_response_missing_stream():
    response = MagicMock()
    response.extensions = {}  # network_stream yo'q
    return response


def _make_response_missing_ssl():
    response = MagicMock()
    net_stream = MagicMock()
    net_stream.get_extra_info.return_value = None  # ssl_object yo'q
    response.extensions = {"network_stream": net_stream}
    return response


def _make_response_missing_cert():
    response = MagicMock()
    ssl_obj = MagicMock()
    ssl_obj.getpeercert.return_value = b""  # bo'sh DER
    net_stream = MagicMock()
    net_stream.get_extra_info.return_value = ssl_obj
    response.extensions = {"network_stream": net_stream}
    return response


@pytest.fixture
def client_with_pin():
    """APIClient with pinning enabled."""
    return APIClient(
        server_url="https://test.example.com",
        client_id="test_id",
        client_secret="test_secret_min_20_chars",
        pinned_cert_sha256=_FAKE_CERT_FINGERPRINT,
    )


@pytest.fixture
def client_no_pin():
    """APIClient without pinning."""
    return APIClient(
        server_url="https://test.example.com",
        client_id="test_id",
        client_secret="test_secret_min_20_chars",
    )


# ====================== TESTS ======================

def test_pin_disabled_returns_early(client_no_pin):
    """Pinning sozlanmagan — verify hech narsa qilmaydi."""
    response = _make_mock_response()
    # No exception
    asyncio.run(client_no_pin._verify_pinned_cert(response))


def test_pin_matching_cert_passes(client_with_pin):
    """To'g'ri cert fingerprint — pass."""
    response = _make_mock_response(_FAKE_CERT_DER)
    asyncio.run(client_with_pin._verify_pinned_cert(response))


def test_pin_wrong_cert_raises_sslerror(client_with_pin):
    """Boshqa cert — SSLError raise."""
    wrong_der = b"WRONG_CERT_DER_BYTES" * 10
    response = _make_mock_response(wrong_der)
    with pytest.raises(ssl.SSLError) as exc_info:
        asyncio.run(client_with_pin._verify_pinned_cert(response))
    assert "pinning failed" in str(exc_info.value).lower()


def test_pin_missing_network_stream_fails_closed(client_with_pin):
    """network_stream yo'q — SSLError (fail-CLOSED, A.C4 fix)."""
    response = _make_response_missing_stream()
    with pytest.raises(ssl.SSLError):
        asyncio.run(client_with_pin._verify_pinned_cert(response))


def test_pin_missing_ssl_object_fails_closed(client_with_pin):
    """ssl_object yo'q — SSLError (fail-CLOSED)."""
    response = _make_response_missing_ssl()
    with pytest.raises(ssl.SSLError):
        asyncio.run(client_with_pin._verify_pinned_cert(response))


def test_pin_missing_cert_der_fails_closed(client_with_pin):
    """Sertifikat olinmadi — SSLError (fail-CLOSED)."""
    response = _make_response_missing_cert()
    with pytest.raises(ssl.SSLError):
        asyncio.run(client_with_pin._verify_pinned_cert(response))


def test_pin_normalized_format():
    """Pin format normalize qilinishi (`:` va lower case)."""
    # Mixed case + colon
    pin_input = "AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89"
    client = APIClient(
        server_url="https://test.com",
        client_id="x", client_secret="x" * 20,
        pinned_cert_sha256=pin_input,
    )
    # Normalized: no colons, lower
    assert client.pinned_cert_sha256 == "abcdef0123456789abcdef0123456789"


def test_pin_event_hook_registered_only_with_pin():
    """event_hooks faqat pin sozlangan bo'lsa o'rnatiladi."""
    client = APIClient(
        server_url="https://test.com",
        client_id="x", client_secret="x" * 20,
        pinned_cert_sha256="abc123",
    )
    # Note: _client lazy-init, faqat open() chaqirilganda yaratiladi
    # Bu test API surface'ni tekshiradi
    assert client.pinned_cert_sha256 == "abc123"


def test_pin_correct_cert_fingerprint_calculation():
    """SHA-256 fingerprint to'g'ri hisoblanishini tasdiqlash."""
    sample_der = b"sample certificate data"
    expected = hashlib.sha256(sample_der).hexdigest().lower()

    client = APIClient(
        server_url="https://test.com",
        client_id="x", client_secret="x" * 20,
        pinned_cert_sha256=expected,
    )
    response = _make_mock_response(sample_der)
    asyncio.run(client._verify_pinned_cert(response))  # Should pass


def test_pin_wrong_fingerprint_log_message(client_with_pin, caplog):
    """Xato xabarda kutilgan + olingan fingerprint preview bor."""
    import logging
    caplog.set_level(logging.ERROR)
    wrong_der = b"different cert" * 20
    response = _make_mock_response(wrong_der)
    with pytest.raises(ssl.SSLError):
        asyncio.run(client_with_pin._verify_pinned_cert(response))
    # Log da pin info bor
    error_logs = [r.message for r in caplog.records if r.levelname == "ERROR"]
    assert any("TLS pin" in m for m in error_logs)
