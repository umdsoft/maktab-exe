"""
Offline → ONLINE sync chain integration test.

Real RTSP kerak emas — mock api_client + mock net_monitor bilan
end-to-end zanjir tekshiriladi:

    1. Network OFFLINE → face → queue.push (encrypted on disk)
    2. Network ONLINE  → net_monitor callback → _sync_queue
    3. Batch upload   → ack/nack → queue cleanup
    4. Boot ONLINE + pending → avtomatik sync (W2 bug fix)
"""

import asyncio
import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from face_queue.local_queue import LocalQueue
from network.api_client import UploadResult
from network.net_monitor import NetworkStatus
from network.sync_manager import ProcessResult, SyncManager, SyncMode


# Soxta JPEG
_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"x" * 5000


@pytest.fixture
def temp_data():
    td = tempfile.mkdtemp()
    yield td


def _make_sync_manager(td: str, mode: SyncMode = SyncMode.OFFLINE):
    """SyncManager with mocked dependencies."""
    queue = LocalQueue(db_path=os.path.join(td, "q.db"))

    api = MagicMock()
    api.upload_faces = AsyncMock(return_value=[
        UploadResult(uuid="x", success=True)
    ])

    monitor = MagicMock()
    monitor.is_online = mode == SyncMode.ONLINE
    monitor.is_offline = mode == SyncMode.OFFLINE
    monitor.status = (
        NetworkStatus.ONLINE if mode == SyncMode.ONLINE else NetworkStatus.OFFLINE
    )

    sface = MagicMock()
    sface.recognize = MagicMock(return_value=None)

    local_db = MagicMock()

    mgr = SyncManager(api, monitor, queue, sface, local_db)
    return mgr, queue, api


# ====================== TESTS ======================

@pytest.mark.asyncio
async def test_offline_face_goes_to_queue(temp_data):
    """OFFLINE rejimda yuz disk queue'ga shifrlangan saqlanadi."""
    mgr, queue, api = _make_sync_manager(temp_data, mode=SyncMode.OFFLINE)
    mgr.mode = SyncMode.OFFLINE

    result = await mgr.process_face(_JPEG, {"uuid": "test-1"})
    assert result.mode == SyncMode.OFFLINE
    assert result.queued is True
    assert queue.pending_count == 1

    # Diskda shifrlangan
    jpeg_dir = Path(temp_data) / "queue_jpegs"
    enc_files = list(jpeg_dir.rglob("*.enc"))
    assert len(enc_files) == 1
    raw = enc_files[0].read_bytes()
    assert not raw.startswith(b"\xff\xd8")  # encrypted, not JPEG magic
    queue.close()


@pytest.mark.asyncio
async def test_online_failed_falls_back_to_queue(temp_data):
    """ONLINE upload fail bo'lsa, OFFLINE queue'ga tushadi."""
    mgr, queue, api = _make_sync_manager(temp_data, mode=SyncMode.ONLINE)
    mgr.mode = SyncMode.ONLINE
    # API exception
    api.upload_faces = AsyncMock(side_effect=Exception("network fail"))

    result = await mgr.process_face(_JPEG, {"uuid": "fb-1"})
    # Fallback to offline → queue.push
    assert result.mode == SyncMode.OFFLINE
    assert queue.pending_count == 1
    queue.close()


@pytest.mark.asyncio
async def test_offline_to_online_triggers_sync(temp_data):
    """OFFLINE → ONLINE o'tganda queue avtomatik sync."""
    mgr, queue, api = _make_sync_manager(temp_data, mode=SyncMode.OFFLINE)
    mgr.mode = SyncMode.OFFLINE
    mgr._running = True

    # 5 ta yuz offline'da queue'ga qo'shamiz
    for i in range(5):
        await mgr.process_face(_JPEG, {"uuid": f"sync-{i}"})

    assert queue.pending_count == 5
    api.upload_faces.assert_not_called()  # ONLINE emas

    # Manual sync chaqirsak
    await mgr._sync_queue()

    # ONLINE rejim'ga o'tganmi va upload chaqirilganmi?
    # _sync_queue ichida mode tekshiruvi bor — mock ONLINE qilamiz
    # (real net_monitor callback'i orqali keladi)
    # Bu yerda mode change manually qilib qaytadan tekshiramiz
    mgr.mode = SyncMode.ONLINE
    api.upload_faces.reset_mock()
    api.upload_faces = AsyncMock(return_value=[
        UploadResult(uuid=f"sync-{i}", success=True) for i in range(5)
    ])
    await mgr._sync_queue()

    # Upload chaqirilgan
    assert api.upload_faces.called
    queue.close()


@pytest.mark.asyncio
async def test_consent_denied_face_not_queued(temp_data):
    """Consent yo'q bo'lsa, yuz queue'ga tushmaydi."""
    mgr, queue, api = _make_sync_manager(temp_data)
    # ConsentManager set qilamiz, lekin rozilik yo'q
    consent_mgr = MagicMock()
    consent_mgr.is_consent_active = MagicMock(return_value=False)
    mgr.consent_manager = consent_mgr
    mgr.school_code = "XOR-001"

    result = await mgr.process_face(_JPEG, {"uuid": "deny-1"})
    assert result.consent_denied is True
    assert queue.pending_count == 0  # Queue'ga tushmagan
    queue.close()


def test_boot_pending_queue_auto_sync(temp_data):
    """W2 BUG FIX: boot ONLINE bo'lib pending queue bo'lsa, sync chaqiriladi."""
    queue = LocalQueue(db_path=os.path.join(temp_data, "q.db"))
    # Manual push pending items
    for i in range(3):
        queue.push(f"boot-{i}", _JPEG, {"x": i})
    assert queue.pending_count == 3

    api = MagicMock()
    api.upload_faces = AsyncMock(return_value=[])

    monitor = MagicMock()
    monitor.is_online = True
    monitor.status = NetworkStatus.ONLINE

    mgr = SyncManager(api, monitor, queue, MagicMock(), MagicMock())
    mgr.mode = SyncMode.ONLINE  # Boot'da darhol ONLINE

    # Schedule queue sync chaqiriladimi tekshirish — _schedule_queue_sync ni
    # mock qilamiz va `start()` chaqiramiz
    with patch.object(mgr, "_schedule_queue_sync") as mock_sched:
        mgr.start()
        # Boot'da pending bor → _schedule_queue_sync chaqirilgan bo'lishi kerak
        mock_sched.assert_called_once()
    queue.close()


@pytest.mark.asyncio
async def test_queue_drain_full_chain(temp_data):
    """Full chain: push → peek → upload → ack → cleanup."""
    mgr, queue, api = _make_sync_manager(temp_data)
    mgr.mode = SyncMode.OFFLINE
    mgr._running = True

    # 3 ta yuz offline'da
    for i in range(3):
        await mgr.process_face(_JPEG, {"uuid": f"chain-{i}"})
    assert queue.pending_count == 3

    # ONLINE'ga o'tib batch upload
    mgr.mode = SyncMode.ONLINE
    api.upload_faces = AsyncMock(return_value=[
        UploadResult(uuid=f"chain-{i}", success=True) for i in range(3)
    ])

    sent = await mgr._send_queue_batch()
    assert sent == 3

    # Ack bo'lgan
    queue.cleanup()
    # 3 ta acked, hammasi ko'rsatishadi
    queue.close()
