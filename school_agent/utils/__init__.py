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
- async_helper: Async yordamchilar

Xavfsizlik:
- AES-256 (Fernet) shifrlash
- Windows DPAPI kalit himoyasi

SOLID tamoyillari:
- Single Responsibility: Har bir modul bitta vazifa
- Open/Closed: Dekoratorlar orqali kengaytirish
- Dependency Inversion: Abstrakt klasslar
"""

from .logger import setup_logger, get_logger
from .crypto import CryptoManager
from .decorators import (
    safe_operation,
    retry,
    validate_args,
    log_call,
    OperationResult
)
from .file_manager import FileManager, get_file_manager, FileInfo
from .resource import resource_path
from .auth import get_admin_password, verify_admin_password
from .db_base import BaseRepository, QueryResult, CRUDMixin
from .async_helper import (
    run_async,
    create_task_safe,
    run_with_timeout,
    gather_with_limit,
    AsyncEventBus,
    PeriodicTask,
    get_event_bus
)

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

    # Resource (dev / EXE yo'l)
    "resource_path",

    # Auth (markazlashtirilgan admin parol)
    "get_admin_password",
    "verify_admin_password",

    # Database
    "BaseRepository",
    "QueryResult",
    "CRUDMixin",

    # Async
    "run_async",
    "create_task_safe",
    "run_with_timeout",
    "gather_with_limit",
    "AsyncEventBus",
    "PeriodicTask",
    "get_event_bus",
]
