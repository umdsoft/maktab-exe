"""
JPEG codec wrapper — TurboJPEG (libjpeg-turbo) bilan tezroq encode.

PyTurboJPEG paketi bo'lsa — 2-3× tez encode (libjpeg-turbo SIMD).
Bo'lmasa — OpenCV cv2.imencode (graceful fallback).

Foydalanish:
    from utils.jpeg_codec import encode_jpeg
    jpeg_bytes = encode_jpeg(bgr_frame, quality=70)

O'rnatish (ixtiyoriy):
    pip install PyTurboJPEG
    # Windows: libjpeg-turbo64-X.Y.Z.exe alohida o'rnatish kerak

Mavjudligi: `is_turbojpeg_available()` orqali tekshirilishi mumkin.
"""

from typing import Optional

import cv2
import numpy as np


# TurboJPEG fallback - try import
_TURBO: Optional[object] = None
_TURBO_LOAD_ATTEMPTED = False


def _try_load_turbo():
    """Lazy load TurboJPEG (faqat birinchi chaqiruvda)."""
    global _TURBO, _TURBO_LOAD_ATTEMPTED
    if _TURBO_LOAD_ATTEMPTED:
        return
    _TURBO_LOAD_ATTEMPTED = True
    try:
        from turbojpeg import TurboJPEG
        _TURBO = TurboJPEG()
    except Exception:
        # Library yo'q — silent fallback
        _TURBO = None


def is_turbojpeg_available() -> bool:
    """TurboJPEG mavjudligini tekshirish."""
    _try_load_turbo()
    return _TURBO is not None


def encode_jpeg(frame: np.ndarray, quality: int = 70) -> bytes | None:
    """
    BGR frame'ni JPEG bytes'ga aylantirish.

    TurboJPEG bo'lsa: 2-3× tez (libjpeg-turbo SIMD).
    OpenCV fallback: standart libjpeg.

    Args:
        frame: BGR numpy array (uint8)
        quality: JPEG sifati 1-100

    Returns:
        JPEG bytes yoki None (xato)
    """
    if frame is None or frame.size == 0:
        return None

    _try_load_turbo()
    if _TURBO is not None:
        try:
            return _TURBO.encode(frame, quality=quality)
        except Exception:
            # TurboJPEG fail bo'lsa, opencv fallback
            pass

    # OpenCV fallback
    try:
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            return None
        return buf.tobytes()
    except Exception:
        return None


def decode_jpeg(jpeg_bytes: bytes) -> np.ndarray | None:
    """
    JPEG bytes'ni BGR frame'ga aylantirish.

    Args:
        jpeg_bytes: JPEG ma'lumot

    Returns:
        BGR numpy array yoki None
    """
    if not jpeg_bytes:
        return None

    _try_load_turbo()
    if _TURBO is not None:
        try:
            return _TURBO.decode(jpeg_bytes)
        except Exception:
            pass

    # OpenCV fallback
    try:
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except Exception:
        return None
