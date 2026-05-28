"""
Photo storage — o'quvchi/o'qituvchi rasmlari uchun shifrlangan saqlash.

Fernet (AES-128-CBC + HMAC-SHA256, kalit DPAPI bilan himoyalangan)
orqali har bir rasm shifrlangan holda saqlanadi. Diskdagi
fayldan to'g'ridan-to'g'ri rasm chiqarib bo'lmaydi.

API:
    save_encrypted(path, plaintext_bytes) -> bool
    read_encrypted(path) -> Optional[bytes]
    decode_image(path) -> Optional[np.ndarray]  # cv2 uchun

Backward compatibility:
    Agar fayl JPEG magic bytes bilan boshlanasa (\xff\xd8\xff),
    u plaintext deb hisoblanadi va to'g'ridan-to'g'ri qaytariladi.
    Bu eski (shifrlanmagan) rasmlarni qo'llab-quvvatlash uchun.
"""

from pathlib import Path
from typing import Optional

import numpy as np

from utils.crypto import CryptoManager
from utils.logger import get_logger


logger = get_logger(__name__)


# JPEG/PNG magic bytes — plaintext rasmlarni aniqlash
_PLAIN_MAGICS = (
    b"\xff\xd8\xff",      # JPEG
    b"\x89PNG\r\n",       # PNG
    b"BM",                # BMP
)


def _is_plaintext_image(data: bytes) -> bool:
    """Magic bayt bo'yicha plaintext rasmni aniqlash."""
    return any(data.startswith(magic) for magic in _PLAIN_MAGICS)


class PhotoStorage:
    """Shifrlangan rasm saqlash menejeri."""

    def __init__(self) -> None:
        try:
            self._crypto = CryptoManager()
            self._enabled = True
        except Exception as e:
            logger.warning(f"Photo encryption o'chirilgan (Crypto xato): {e}")
            self._crypto = None
            self._enabled = False

    @property
    def encryption_enabled(self) -> bool:
        return self._enabled

    def save(self, path: Path, plaintext: bytes) -> bool:
        """
        Rasmni shifrlangan holda saqlash.

        Args:
            path: Fayl yo'li (kataloglar avtomatik yaratiladi)
            plaintext: Asl rasm bytes (JPEG/PNG)

        Returns:
            bool: Muvaffaqiyatli saqlandi
        """
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if self._enabled and self._crypto:
                data = self._crypto.encrypt(plaintext)
            else:
                data = plaintext  # Plaintext fallback (xavfsizroq emas)
            path.write_bytes(data)
            return True
        except Exception as e:
            logger.error(f"Rasm saqlash xatosi {path.name}: {e}")
            return False

    def read(self, path: Path) -> Optional[bytes]:
        """
        Rasmni o'qish (shifrlangan yoki plaintext).

        Backward compat: magic baytlar plaintext deb aniqlasa
        to'g'ridan-to'g'ri qaytaradi.

        Args:
            path: Fayl yo'li

        Returns:
            bytes yoki None
        """
        if not path.exists():
            return None
        try:
            data = path.read_bytes()
            # Eski plaintext rasm?
            if _is_plaintext_image(data):
                return data
            # Shifrlangan
            if self._crypto:
                return self._crypto.decrypt(data)
            logger.warning(f"Shifrlangan rasm, lekin Crypto o'chirilgan: {path.name}")
            return None
        except Exception as e:
            logger.error(f"Rasm o'qish xatosi {path.name}: {e}")
            return None

    def decode_cv2(self, path: Path) -> Optional[np.ndarray]:
        """
        Rasmni cv2 BGR ndarray sifatida o'qish (vektor yaratish uchun).

        Args:
            path: Fayl yo'li

        Returns:
            ndarray yoki None
        """
        data = self.read(path)
        if data is None:
            return None
        try:
            import cv2  # lazy
            arr = np.frombuffer(data, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            return img
        except Exception as e:
            logger.error(f"cv2 decode xatosi: {e}")
            return None


# Singleton — bir CryptoManager instansiyasi yetadi
_STORAGE: Optional[PhotoStorage] = None


def get_photo_storage() -> PhotoStorage:
    global _STORAGE
    if _STORAGE is None:
        _STORAGE = PhotoStorage()
    return _STORAGE
