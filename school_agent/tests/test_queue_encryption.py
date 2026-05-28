"""
Queue JPEG encryption (Sessiya 4) testlari.
"""

import os
import tempfile
from pathlib import Path

import pytest

from face_queue.local_queue import LocalQueue, QueueItemStatus


@pytest.fixture
def queue_disk():
    """Disk rejimi (yangi)."""
    td = tempfile.mkdtemp()
    db = os.path.join(td, "queue.db")
    q = LocalQueue(db_path=db, store_on_disk=True)
    yield q, td
    try:
        q.close()
    except Exception:
        pass


@pytest.fixture
def queue_blob():
    """BLOB rejimi (eski, backward compat)."""
    td = tempfile.mkdtemp()
    db = os.path.join(td, "queue.db")
    q = LocalQueue(db_path=db, store_on_disk=False)
    yield q, td
    try:
        q.close()
    except Exception:
        pass


SAMPLE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"fake jpeg payload" * 100


def test_disk_mode_creates_jpeg_dir(queue_disk):
    q, td = queue_disk
    assert q.store_on_disk is True
    jpeg_dir = Path(td) / "queue_jpegs"
    assert jpeg_dir.exists()


def test_disk_mode_writes_jpeg_to_disk(queue_disk):
    q, td = queue_disk
    item_id = q.push("uuid-1", SAMPLE_JPEG, {"camera_id": "cam-1"})
    assert item_id > 0

    # Diskda fayl yaratilgan
    items = q.peek(10)
    assert len(items) == 1
    assert items[0].jpeg_path is not None
    assert Path(items[0].jpeg_path).exists()
    # BLOB bo'sh
    assert items[0].jpeg_data is None


def test_disk_jpeg_is_encrypted(queue_disk):
    """Diskdagi fayl plaintext JPEG emas — shifrlangan."""
    q, td = queue_disk
    q.push("uuid-enc", SAMPLE_JPEG, {})
    items = q.peek(10)
    path = Path(items[0].jpeg_path)
    raw = path.read_bytes()
    # JPEG magic bytes (\xff\xd8\xff) bo'lmaydi
    assert not raw.startswith(b"\xff\xd8\xff"), "Diskdagi fayl plaintext JPEG!"
    # Fernet token o'ziga xos prefix ga ega ("gAAAA")
    assert raw[:5] == b"gAAAA" or len(raw) > len(SAMPLE_JPEG)


def test_get_jpeg_decrypts_correctly(queue_disk):
    q, _ = queue_disk
    q.push("uuid-rt", SAMPLE_JPEG, {"a": 1})
    items = q.peek(10)
    decrypted = q.get_jpeg(items[0])
    assert decrypted == SAMPLE_JPEG


def test_blob_mode_backward_compat(queue_blob):
    q, _ = queue_blob
    assert q.store_on_disk is False
    q.push("uuid-blob", SAMPLE_JPEG, {})
    items = q.peek(10)
    assert items[0].jpeg_data == SAMPLE_JPEG
    assert items[0].jpeg_path is None
    # get_jpeg ham ishlashi kerak
    assert q.get_jpeg(items[0]) == SAMPLE_JPEG


def test_delete_item_removes_jpeg_file(queue_disk):
    q, _ = queue_disk
    q.push("uuid-del", SAMPLE_JPEG, {})
    items = q.peek(10)
    jpeg_path = Path(items[0].jpeg_path)
    assert jpeg_path.exists()

    q.delete_item(items[0].id)
    # Fayl ham o'chirilgan
    assert not jpeg_path.exists()


def test_get_jpeg_handles_missing_file(queue_disk):
    """Disk faylsiz yo'q bo'lsa — None, exception emas."""
    q, _ = queue_disk
    q.push("uuid-gone", SAMPLE_JPEG, {})
    items = q.peek(10)
    # Faylni qo'lda o'chiramiz
    Path(items[0].jpeg_path).unlink()
    # get_jpeg None qaytarishi kerak
    assert q.get_jpeg(items[0]) is None


def test_push_failure_cleans_disk_jpeg(queue_disk):
    """UUID dublirovkasi bo'lsa, disk JPEG fayl qoldirilmaydi."""
    q, td = queue_disk
    q.push("uuid-dup", SAMPLE_JPEG, {})
    # Diskdagi fayllar soni
    jpeg_dir = Path(td) / "queue_jpegs"
    count_before = sum(1 for _ in jpeg_dir.rglob("*.enc"))

    # Dublirovka
    result = q.push("uuid-dup", SAMPLE_JPEG, {})
    assert result == -1

    # Yangi fayl qo'shilmagan (cleanup ishlagan)
    count_after = sum(1 for _ in jpeg_dir.rglob("*.enc"))
    assert count_after == count_before, "Dublirovka JPEG fayl qoldirdi"
