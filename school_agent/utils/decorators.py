"""
Yordamchi dekoratorlar - xatolik boshqarish va logging.

Bu modul barcha modullar uchun umumiy dekoratorlarni taqdim etadi:
- safe_operation: Xavfsiz operatsiya wrapperi
- retry: Qayta urinish bilan wrapper
- validate_args: Argument validatsiya
- log_call: Metod chaqiruvini logging

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 2.0.0
"""

import functools
import time
import asyncio
from typing import TypeVar, Callable, Any, Optional, Union, Type, Tuple
from utils.logger import get_logger

T = TypeVar('T')


def safe_operation(
    default_return: Any = None,
    exceptions: Tuple[Type[Exception], ...] = (Exception,),
    log_error: bool = True,
    reraise: bool = False
) -> Callable:
    """
    Xavfsiz operatsiya dekoratori.

    Funksiyani try-except bilan o'rab, xatolikni logging qiladi.

    Args:
        default_return: Xatolikda qaytariladigan qiymat
        exceptions: Ushlanadigan exception turlari
        log_error: Xatolikni log qilish
        reraise: Xatolikni qayta ko'tarish

    Example:
        @safe_operation(default_return=False)
        def risky_operation():
            # may raise exception
            return True
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        logger = get_logger(func.__module__)

        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> T:
            try:
                return func(*args, **kwargs)
            except exceptions as e:
                if log_error:
                    logger.error(f"{func.__name__} xatosi: {e}")
                if reraise:
                    raise
                return default_return

        @functools.wraps(func)
        async def async_wrapper(*args, **kwargs) -> T:
            try:
                return await func(*args, **kwargs)
            except exceptions as e:
                if log_error:
                    logger.error(f"{func.__name__} xatosi: {e}")
                if reraise:
                    raise
                return default_return

        if asyncio.iscoroutinefunction(func):
            return async_wrapper
        return wrapper

    return decorator


def retry(
    max_attempts: int = 3,
    delay: float = 1.0,
    backoff: float = 2.0,
    exceptions: Tuple[Type[Exception], ...] = (Exception,)
) -> Callable:
    """
    Qayta urinish dekoratori.

    Muvaffaqiyatsiz bo'lsa eksponensial kutish bilan qayta urinadi.

    Args:
        max_attempts: Maksimal urinishlar soni
        delay: Boshlang'ich kutish vaqti (sekundlarda)
        backoff: Kutish vaqti multiplikatori
        exceptions: Qayta urinish uchun exception turlari

    Example:
        @retry(max_attempts=3, delay=1.0)
        async def flaky_api_call():
            # may fail temporarily
            pass
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        logger = get_logger(func.__module__)

        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> T:
            current_delay = delay
            last_exception = None

            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt < max_attempts:
                        logger.warning(
                            f"{func.__name__}: urinish {attempt}/{max_attempts} "
                            f"muvaffaqiyatsiz, {current_delay:.1f}s kutilmoqda..."
                        )
                        time.sleep(current_delay)
                        current_delay *= backoff

            logger.error(f"{func.__name__}: barcha {max_attempts} urinish muvaffaqiyatsiz")
            raise last_exception

        @functools.wraps(func)
        async def async_wrapper(*args, **kwargs) -> T:
            current_delay = delay
            last_exception = None

            for attempt in range(1, max_attempts + 1):
                try:
                    return await func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt < max_attempts:
                        logger.warning(
                            f"{func.__name__}: urinish {attempt}/{max_attempts} "
                            f"muvaffaqiyatsiz, {current_delay:.1f}s kutilmoqda..."
                        )
                        await asyncio.sleep(current_delay)
                        current_delay *= backoff

            logger.error(f"{func.__name__}: barcha {max_attempts} urinish muvaffaqiyatsiz")
            raise last_exception

        if asyncio.iscoroutinefunction(func):
            return async_wrapper
        return wrapper

    return decorator


def validate_args(**validators: Callable[[Any], bool]) -> Callable:
    """
    Argument validatsiya dekoratori.

    Args:
        **validators: argument_nomi=validator_func juftliklari

    Example:
        @validate_args(
            path=lambda p: p and Path(p).exists(),
            size=lambda s: s > 0
        )
        def process_file(path: str, size: int):
            pass
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> T:
            # Get function signature
            import inspect
            sig = inspect.signature(func)
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()

            # Validate each argument
            for arg_name, validator in validators.items():
                if arg_name in bound.arguments:
                    value = bound.arguments[arg_name]
                    if not validator(value):
                        raise ValueError(
                            f"Argument '{arg_name}' validatsiyadan o'tmadi: {value}"
                        )

            return func(*args, **kwargs)

        return wrapper

    return decorator


def log_call(level: str = "debug") -> Callable:
    """
    Metod chaqiruvini logging qiluvchi dekorator.

    Args:
        level: Log darajasi (debug, info, warning)

    Example:
        @log_call(level="info")
        def important_operation():
            pass
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        logger = get_logger(func.__module__)
        log_method = getattr(logger, level, logger.debug)

        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> T:
            log_method(f"-> {func.__name__}() chaqirildi")
            result = func(*args, **kwargs)
            log_method(f"<- {func.__name__}() tugadi")
            return result

        @functools.wraps(func)
        async def async_wrapper(*args, **kwargs) -> T:
            log_method(f"-> {func.__name__}() chaqirildi")
            result = await func(*args, **kwargs)
            log_method(f"<- {func.__name__}() tugadi")
            return result

        if asyncio.iscoroutinefunction(func):
            return async_wrapper
        return wrapper

    return decorator


class OperationResult:
    """
    Operatsiya natijasi - xatolikni aniq ifodalash uchun.

    Attributes:
        success: Muvaffaqiyatli
        value: Natija qiymati
        error: Xatolik xabari

    Example:
        result = OperationResult.ok(data)
        result = OperationResult.fail("Xatolik yuz berdi")

        if result:
            print(result.value)
        else:
            print(result.error)
    """

    def __init__(
        self,
        success: bool,
        value: Any = None,
        error: Optional[str] = None
    ):
        self.success = success
        self.value = value
        self.error = error

    def __bool__(self) -> bool:
        return self.success

    @classmethod
    def ok(cls, value: Any = None) -> 'OperationResult':
        """Muvaffaqiyatli natija yaratish."""
        return cls(success=True, value=value)

    @classmethod
    def fail(cls, error: str) -> 'OperationResult':
        """Muvaffaqiyatsiz natija yaratish."""
        return cls(success=False, error=error)

    def unwrap(self) -> Any:
        """Qiymatni olish yoki xatolik ko'tarish."""
        if self.success:
            return self.value
        raise RuntimeError(self.error)

    def unwrap_or(self, default: Any) -> Any:
        """Qiymatni olish yoki default qaytarish."""
        return self.value if self.success else default
