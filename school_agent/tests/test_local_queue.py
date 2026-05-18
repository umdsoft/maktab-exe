"""
LocalQueue unit testlari.

Test qilinadigan funksiyalar:
- push(): Navbatga qo'shish
- peek(): Navbatdan o'qish
- ack(): Tasdiqlash
- nack(): Rad etish
- cleanup(): Tozalash
"""

import pytest
from pathlib import Path
from datetime import datetime, timedelta
import tempfile

from face_queue.local_queue import LocalQueue, QueueItem, QueueItemStatus


class TestLocalQueue:
    """LocalQueue test klassi."""

    @pytest.fixture
    def temp_db(self):
        """Vaqtinchalik test database."""
        with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
            yield f.name
        # WAL rejimida .db-wal va .db-shm yordamchi fayllar ham bo'ladi
        for suffix in ('', '-wal', '-shm'):
            try:
                Path(f.name + suffix).unlink(missing_ok=True)
            except PermissionError:
                pass  # Windows fayl qulfi - kritik emas

    @pytest.fixture
    def queue(self, temp_db):
        """Test uchun LocalQueue instansiyasi (test oxirida yopiladi)."""
        q = LocalQueue(db_path=temp_db, retention_days=7, max_disk_gb=1.0)
        yield q
        q.close()

    def test_push_returns_id(self, queue):
        """push() ID qaytarishi kerak."""
        pass

    def test_push_creates_pending_item(self, queue):
        """push() PENDING holatda element yaratishi kerak."""
        pass

    def test_peek_returns_fifo_order(self, queue):
        """peek() FIFO tartibda qaytarishi kerak."""
        pass

    def test_peek_does_not_remove_items(self, queue):
        """peek() elementlarni o'chirmasligi kerak."""
        pass

    def test_mark_sent_changes_status(self, queue):
        """mark_sent() holatni SENT ga o'zgartirishi kerak."""
        pass

    def test_ack_changes_status(self, queue):
        """ack() holatni ACKED ga o'zgartirishi kerak."""
        pass

    def test_nack_returns_to_pending(self, queue):
        """nack() PENDING ga qaytarishi kerak."""
        pass

    def test_cleanup_removes_old_acked(self, queue):
        """cleanup() eski ACKED elementlarni o'chirishi kerak."""
        pass

    def test_cleanup_respects_retention_days(self, queue):
        """cleanup() retention_days ga rioya qilishi kerak."""
        pass

    def test_pending_count_accurate(self, queue):
        """pending_count to'g'ri hisoblashi kerak."""
        pass

    def test_queue_persistence(self, temp_db):
        """Navbat qayta ochilganda ma'lumotlar saqlanishi kerak."""
        pass

    def test_at_least_once_delivery(self, queue):
        """at-least-once kafolati bo'lishi kerak."""
        pass
