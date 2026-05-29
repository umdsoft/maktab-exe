"""
Utils moduli - Yordamchi funksiyalar va bazaviy klasslar.

Bu modul dastur bo'ylab ishlatiladigan yordamchi
funksiyalar va klasslarni o'z ichiga oladi.

Komponentlar:
- logger: Rotatsiyali fayl logger
- crypto: AES shifrlash (config va baza uchun)
- decorators: Yordamchi dekoratorlar (DRY)
- file_manager: Fayl operatsiyalari (DRY)
- db_base: Database baza klassi (DRY)

Xavfsizlik:
- AES-256 (Fernet) shifrlash
- Windows DPAPI kalit himoyasi

SOLID tamoyillari:
- Single Responsibility: Har bir modul bitta vazifa
- Open/Closed: Dekoratorlar orqali kengaytirish
- Dependency Inversion: Abstrakt klasslar
"""

from .crypto import CryptoManager
from .db_base import BaseRepository, CRUDMixin, QueryResult
from .decorators import OperationResult, log_call, retry, safe_operation, validate_args
from .file_manager import FileInfo, FileManager, get_file_manager
from .logger import get_logger, setup_logger

__all__ = [
    # Logger
    "setup_logger",
    "get_logger",

    # Crypto
    "CryptoManager",

    # Decorators
    "safe_operation",
    "retry",
    "validate_args",
    "log_call",
    "OperationResult",

    # File Manager
    "FileManager",
    "get_file_manager",
    "FileInfo",

    # Database
    "BaseRepository",
    "QueryResult",
    "CRUDMixin",
]
