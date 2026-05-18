"""
Utils modullari uchun testlar.

Bu fayl quyidagi modullarni test qiladi:
- decorators: safe_operation, retry, validate_args, log_call
- file_manager: FileManager operatsiyalari
- db_base: BaseRepository va QueryResult
- async_helper: run_async va boshqa async yordamchilar
"""

import pytest
import tempfile
import sqlite3
from pathlib import Path
from unittest.mock import Mock, patch
import asyncio

import numpy as np

from utils.decorators import (
    safe_operation,
    retry,
    validate_args,
    log_call,
    OperationResult
)
from utils.file_manager import FileManager, get_file_manager, FileInfo
from utils.db_base import BaseRepository, QueryResult
from utils.async_helper import (
    run_async,
    create_task_safe,
    run_with_timeout,
    gather_with_limit,
    AsyncEventBus,
    PeriodicTask,
    get_event_bus
)


# =====================================================
# OperationResult Tests
# =====================================================

class TestOperationResult:
    """OperationResult testlari."""

    def test_ok_result(self):
        """Muvaffaqiyatli natija."""
        result = OperationResult.ok(value="test_value")
        assert result.success is True
        assert result.value == "test_value"
        assert result.error is None

    def test_fail_result(self):
        """Muvaffaqiyatsiz natija."""
        result = OperationResult.fail(error="test_error")
        assert result.success is False
        assert result.error == "test_error"
        assert result.value is None

    def test_bool_conversion(self):
        """Bool konversiya."""
        ok_result = OperationResult.ok()
        fail_result = OperationResult.fail("error")

        assert bool(ok_result) is True
        assert bool(fail_result) is False

    def test_unwrap_success(self):
        """unwrap muvaffaqiyatli."""
        result = OperationResult.ok(value=42)
        assert result.unwrap() == 42

    def test_unwrap_failure(self):
        """unwrap xatolikda."""
        result = OperationResult.fail("error")
        with pytest.raises(RuntimeError):
            result.unwrap()

    def test_unwrap_or(self):
        """unwrap_or default bilan."""
        ok_result = OperationResult.ok(value=42)
        fail_result = OperationResult.fail("error")

        assert ok_result.unwrap_or(0) == 42
        assert fail_result.unwrap_or(0) == 0


# =====================================================
# safe_operation Decorator Tests
# =====================================================

class TestSafeOperation:
    """safe_operation decorator testlari."""

    def test_successful_operation(self):
        """Muvaffaqiyatli operatsiya."""
        @safe_operation(default_return=None)
        def success_func():
            return "success"

        result = success_func()
        assert result == "success"

    def test_exception_returns_default(self):
        """Exception default qaytaradi."""
        @safe_operation(default_return="default")
        def error_func():
            raise ValueError("Test error")

        result = error_func()
        assert result == "default"

    def test_reraise_exception(self):
        """Exception ni qayta raise qilish."""
        @safe_operation(reraise=True)
        def error_func():
            raise ValueError("Test error")

        with pytest.raises(ValueError):
            error_func()

    def test_specific_exceptions(self):
        """Muayyan exception turlarini ushlash."""
        @safe_operation(
            default_return="caught",
            exceptions=(ValueError,)
        )
        def error_func(raise_type=True):
            if raise_type:
                raise TypeError("Type error")
            raise ValueError("Value error")

        # TypeError ushlash kerak emas
        with pytest.raises(TypeError):
            error_func(raise_type=True)

        # ValueError ushlash kerak
        result = error_func(raise_type=False)
        assert result == "caught"


# =====================================================
# retry Decorator Tests
# =====================================================

class TestRetry:
    """retry decorator testlari."""

    def test_successful_first_try(self):
        """Birinchi urinishda muvaffaqiyat."""
        counter = {"count": 0}

        @retry(max_attempts=3)
        def success_func():
            counter["count"] += 1
            return "success"

        result = success_func()
        assert result == "success"
        assert counter["count"] == 1

    def test_retry_on_failure(self):
        """Xatoda qayta urinish."""
        counter = {"count": 0}

        @retry(max_attempts=3, delay=0.01)
        def fail_twice():
            counter["count"] += 1
            if counter["count"] < 3:
                raise ValueError("Temporary error")
            return "success"

        result = fail_twice()
        assert result == "success"
        assert counter["count"] == 3

    def test_max_retries_exceeded(self):
        """Maksimal urinish soni oshganda."""
        @retry(max_attempts=2, delay=0.01)
        def always_fail():
            raise ValueError("Always fails")

        with pytest.raises(ValueError):
            always_fail()


# =====================================================
# validate_args Decorator Tests
# =====================================================

class TestValidateArgs:
    """validate_args decorator testlari."""

    def test_valid_args(self):
        """To'g'ri argumentlar."""
        @validate_args(name=lambda x: isinstance(x, str) and len(x) > 0)
        def greet(name: str):
            return f"Hello {name}"

        result = greet("John")
        assert result == "Hello John"

    def test_invalid_arg(self):
        """Noto'g'ri argument."""
        @validate_args(name=lambda x: isinstance(x, str) and len(x) > 0)
        def greet(name: str):
            return f"Hello {name}"

        with pytest.raises(ValueError):
            greet("")  # Bo'sh string


# =====================================================
# QueryResult Tests
# =====================================================

class TestQueryResult:
    """QueryResult testlari."""

    def test_ok_result(self):
        """Muvaffaqiyatli so'rov natijasi."""
        result = QueryResult.ok(rows=[("a", "b")], row_count=1, last_id=1)
        assert result.success is True
        assert result.row_count == 1
        assert result.last_id == 1

    def test_fail_result(self):
        """Muvaffaqiyatsiz so'rov natijasi."""
        result = QueryResult.fail("Database error")
        assert result.success is False
        assert result.error == "Database error"


# =====================================================
# FileManager Tests
# =====================================================

class TestFileManager:
    """FileManager testlari."""

    def test_singleton(self):
        """Singleton pattern."""
        fm1 = get_file_manager()
        fm2 = get_file_manager()
        assert fm1 is fm2

    def test_ensure_parent_dir(self):
        """Papka yaratish."""
        fm = FileManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            test_path = Path(tmpdir) / "sub" / "dir" / "file.txt"
            result = fm.ensure_parent_dir(test_path)
            assert result is True  # bool qaytaradi
            assert test_path.parent.exists()

    def test_read_write_bytes(self):
        """Bytes o'qish/yozish."""
        fm = FileManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            test_path = Path(tmpdir) / "test.bin"
            test_data = b"Hello, World!"

            # Yozish
            write_result = fm.write_bytes(test_path, test_data)
            assert write_result.success is True

            # O'qish
            read_result = fm.read_bytes(test_path)
            assert read_result.success is True
            assert read_result.value == test_data

    def test_read_write_json(self):
        """JSON o'qish/yozish."""
        fm = FileManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            test_path = Path(tmpdir) / "test.json"
            test_data = {"name": "Test", "value": 123}

            # Yozish
            write_result = fm.write_json(test_path, test_data)
            assert write_result.success is True

            # O'qish
            read_result = fm.read_json(test_path)
            assert read_result.success is True
            assert read_result.value == test_data

    def test_read_nonexistent_file(self):
        """Mavjud bo'lmagan faylni o'qish."""
        fm = FileManager()
        result = fm.read_bytes("/nonexistent/path/file.bin")
        assert result.success is False

    def test_file_info(self):
        """Fayl ma'lumotlari."""
        fm = FileManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            test_path = Path(tmpdir) / "test.txt"
            test_path.write_text("test content")

            info = fm.get_info(test_path)
            assert isinstance(info, FileInfo)
            assert info.exists is True
            assert info.size_bytes > 0
            assert info.is_file is True


# =====================================================
# BaseRepository Tests
# =====================================================

class ConcreteRepository(BaseRepository):
    """Test uchun konkret repository."""

    def _create_tables(self):
        self.execute("""
            CREATE TABLE IF NOT EXISTS test_table (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                value INTEGER
            )
        """)


class TestBaseRepository:
    """BaseRepository testlari."""

    @pytest.fixture
    def repo(self):
        """Test repository."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        repo = ConcreteRepository(db_path)
        yield repo
        repo.close()
        try:
            Path(db_path).unlink(missing_ok=True)
        except PermissionError:
            pass  # Windows-da fayl qulflangan bo'lishi mumkin

    def test_insert_and_fetch(self, repo):
        """Insert va fetch."""
        result = repo.insert("test_table", {"name": "Test", "value": 42})
        assert result.success is True
        assert result.last_id is not None

        row = repo.fetch_one("SELECT * FROM test_table WHERE id = ?", (result.last_id,))
        assert row is not None
        assert row["name"] == "Test"
        assert row["value"] == 42

    def test_update(self, repo):
        """Update operatsiyasi."""
        repo.insert("test_table", {"name": "Original", "value": 1})

        result = repo.update(
            "test_table",
            {"name": "Updated"},
            "name = ?",
            ("Original",)
        )
        assert result.success is True

        row = repo.fetch_one("SELECT * FROM test_table WHERE value = 1")
        assert row["name"] == "Updated"

    def test_delete(self, repo):
        """Delete operatsiyasi."""
        repo.insert("test_table", {"name": "ToDelete", "value": 99})

        result = repo.delete("test_table", "name = ?", ("ToDelete",))
        assert result.success is True

        row = repo.fetch_one("SELECT * FROM test_table WHERE name = ?", ("ToDelete",))
        assert row is None

    def test_count(self, repo):
        """Count operatsiyasi."""
        repo.insert("test_table", {"name": "A", "value": 1})
        repo.insert("test_table", {"name": "B", "value": 2})
        repo.insert("test_table", {"name": "C", "value": 3})

        count = repo.count("test_table")
        assert count == 3

        count_filtered = repo.count("test_table", "value > ?", (1,))
        assert count_filtered == 2

    def test_exists(self, repo):
        """Exists operatsiyasi."""
        repo.insert("test_table", {"name": "Exists", "value": 100})

        assert repo.exists("test_table", "name = ?", ("Exists",)) is True
        assert repo.exists("test_table", "name = ?", ("NotExists",)) is False


# =====================================================
# Async Helper Tests
# =====================================================

class TestAsyncHelper:
    """Async helper testlari."""

    def test_run_async(self):
        """run_async funksiyasi."""
        async def async_func():
            await asyncio.sleep(0.01)
            return "async_result"

        result = run_async(async_func())
        assert result == "async_result"

    def test_run_with_timeout_success(self):
        """Timeout ichida muvaffaqiyat."""
        async def quick_func():
            await asyncio.sleep(0.01)
            return "quick"

        result = run_async(run_with_timeout(quick_func(), timeout=1.0))
        assert result == "quick"

    def test_run_with_timeout_exceeded(self):
        """Timeout oshganda default qaytaradi."""
        async def slow_func():
            await asyncio.sleep(10)
            return "slow"

        result = run_async(run_with_timeout(slow_func(), timeout=0.01, default="timeout"))
        assert result == "timeout"

    def test_async_event_bus(self):
        """AsyncEventBus."""
        results = []

        async def handler(data):
            results.append(data)

        async def test_events():
            bus = AsyncEventBus()
            bus.subscribe("test_event", handler)

            await bus.publish("test_event", {"value": 1})
            await bus.publish("test_event", {"value": 2})

            return results

        result = run_async(test_events())
        assert len(result) == 2
        assert result[0]["value"] == 1
        assert result[1]["value"] == 2

    def test_gather_with_limit(self):
        """gather_with_limit."""
        async def task(n):
            await asyncio.sleep(0.01)
            return n * 2

        async def run_tasks():
            coros = [task(i) for i in range(5)]
            return await gather_with_limit(coros, limit=2)

        results = run_async(run_tasks())
        assert len(results) == 5
        assert results == [0, 2, 4, 6, 8]


# =====================================================
# Integration Tests
# =====================================================

class TestIntegration:
    """Integration testlari."""

    def test_decorator_with_repo(self):
        """Decorator + BaseRepository integratsiyasi."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name

        repo = ConcreteRepository(db_path)

        @safe_operation(default_return=None)
        def safe_insert(name, value):
            result = repo.insert("test_table", {"name": name, "value": value})
            return result.last_id

        # Muvaffaqiyatli insert
        id1 = safe_insert("Test1", 1)
        assert id1 is not None

        repo.close()
        try:
            Path(db_path).unlink(missing_ok=True)
        except PermissionError:
            pass

    def test_file_manager_json(self):
        """FileManager JSON operatsiyalari."""
        fm = FileManager()

        with tempfile.TemporaryDirectory() as tmpdir:
            test_path = Path(tmpdir) / "config.json"
            config = {
                "name": "Test Config",
                "version": 1,
                "items": [1, 2, 3]
            }

            # Yozish
            result = fm.write_json(test_path, config)
            assert result.success is True

            # O'qish va tekshirish
            result = fm.read_json(test_path)
            assert result.success is True
            assert result.value == config
