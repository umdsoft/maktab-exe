"""
Pipeline integration test — soxta kameralar bilan to'liq oqim.

Real ONNX, real DB, real shared event loop. Faqat kamera RTSP soxta
(numpy random frame). Maqsad:
    1. asyncio shared loop ishlaydi
    2. backpressure semafor ishlaydi
    3. multi-camera fairness (drop ratio teng)
    4. graceful shutdown <5 sek
"""

import asyncio
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

# main.py tagini import qilamiz lekin start qilmaymiz (RTSP yo'q)


@pytest.fixture
def temp_data_dir():
    td = tempfile.mkdtemp()
    yield td


def test_async_loop_starts_and_stops():
    """Shared event loop ishga tushadi va graceful to'xtaydi."""
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def run():
        asyncio.set_event_loop(loop)
        ready.set()
        loop.run_forever()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert ready.wait(timeout=2.0)
    assert loop.is_running()

    # Submit work
    async def task():
        await asyncio.sleep(0.01)
        return "ok"

    fut = asyncio.run_coroutine_threadsafe(task(), loop)
    assert fut.result(timeout=2.0) == "ok"

    # Stop
    loop.call_soon_threadsafe(loop.stop)
    t.join(timeout=2.0)
    assert not t.is_alive()


def test_backpressure_semaphore_drops_excess():
    """In-flight semafor limitdan ortiq taskni drop qiladi."""
    from main import SchoolAgent

    # Mock SchoolAgent — faqat _submit_async ni testlaymiz
    agent = MagicMock(spec=SchoolAgent)
    agent.MAX_INFLIGHT_TASKS = 3
    agent._inflight_count = 0
    agent._inflight_lock = threading.Lock()
    agent._dropped_count = 0
    agent._submitted_count = 0
    agent._async_loop = asyncio.new_event_loop()
    agent.logger = MagicMock()

    # Real metod chaqirish
    submit = SchoolAgent._submit_async.__get__(agent, SchoolAgent)

    # 3 ta task — qabul qilinishi kerak
    async def slow_task():
        await asyncio.sleep(10)

    # Loop'ni alohida thread'da
    t = threading.Thread(
        target=lambda: (
            asyncio.set_event_loop(agent._async_loop),
            agent._async_loop.run_forever(),
        ),
        daemon=True,
    )
    t.start()
    time.sleep(0.1)

    ok_count = 0
    for _ in range(10):
        if submit(slow_task()):
            ok_count += 1

    # 3 ta qabul qilingan, 7 ta drop
    assert ok_count == 3
    assert agent._dropped_count == 7

    # Cleanup
    agent._async_loop.call_soon_threadsafe(agent._async_loop.stop)
    t.join(timeout=2.0)


def test_frame_bus_pipeline():
    """FrameBus publish → subscribe → JPEG encode pipeline ishlaydi."""
    from core.frame_bus import FrameBus
    import cv2

    bus = FrameBus()
    received_jpegs = []

    def consumer():
        for frame in bus.subscribe("test-cam", max_duration=2.0, frame_timeout=1.0):
            ok, buf = cv2.imencode(".jpg", frame)
            if ok:
                received_jpegs.append(buf.tobytes())
            if len(received_jpegs) >= 3:
                break

    t = threading.Thread(target=consumer, daemon=True)
    t.start()

    time.sleep(0.1)
    for i in range(5):
        frame = np.full((100, 100, 3), i * 50, dtype=np.uint8)
        bus.publish("test-cam", frame)
        time.sleep(0.05)

    t.join(timeout=3.0)
    assert len(received_jpegs) >= 3
    # Har JPEG kichik bo'lmagan
    for jpg in received_jpegs:
        assert len(jpg) > 100
        assert jpg.startswith(b"\xff\xd8")  # JPEG magic


def test_queue_to_disk_roundtrip(temp_data_dir):
    """Push → disk encrypt → peek → decrypt → original bytes."""
    from face_queue.local_queue import LocalQueue

    db = os.path.join(temp_data_dir, "pipeline.db")
    q = LocalQueue(db_path=db, store_on_disk=True)

    # 10 ta yuz
    fake_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"x" * 5000
    for i in range(10):
        q.push(f"face-{i}", fake_jpeg, {"camera_id": "cam-1", "i": i})

    items = q.peek(20)
    assert len(items) == 10

    # Har birini decrypt qilib tekshirish
    for item in items:
        decrypted = q.get_jpeg(item)
        assert decrypted == fake_jpeg

    # Disk fayllar shifrlangan
    jpeg_dir = Path(temp_data_dir) / "queue_jpegs"
    enc_files = list(jpeg_dir.rglob("*.enc"))
    assert len(enc_files) == 10
    for f in enc_files:
        data = f.read_bytes()
        assert not data.startswith(b"\xff\xd8")  # JPEG magic emas

    q.close()


def test_local_db_cache_double_checked_locking(temp_data_dir):
    """Cache lock optimallashuv — bir vaqtda 10 thread read."""
    from recognition.local_db import LocalDatabase

    db_path = os.path.join(temp_data_dir, "vec.db")
    db = LocalDatabase(db_path=db_path)

    # 10 ta vektor qo'shish
    for i in range(10):
        vec = np.random.rand(128).astype(np.float32)
        db.upsert(f"person-{i}", vec)

    # 10 ta thread parallel read qilsin — deadlock yoki race bo'lmasin
    errors = []

    def reader():
        try:
            for _ in range(20):
                ids, matrix = db.get_embedding_matrix()
                assert len(ids) == 10
                assert matrix.shape == (10, 128)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=reader, daemon=True) for _ in range(10)]
    start = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)
    elapsed = time.time() - start

    assert not errors, f"Race xatosi: {errors}"
    assert elapsed < 5.0, f"Lock contention juda sekin: {elapsed}s"

    db.close()


@pytest.mark.asyncio
async def test_onnx_executor_async_pattern():
    """ONNX detect_async + recognize_async asyncio pattern."""
    from detection.face_detector import FaceDetector

    detector = FaceDetector("assets/models/face_detection_yunet_2023mar.onnx")

    # 5 ta parallel detect (faces yo'q random frame, lekin executor ishlashi muhim)
    frame = np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)

    tasks = [detector.detect_async(frame) for _ in range(5)]
    results = await asyncio.gather(*tasks)

    # Hech bittasi crash bo'lmasligi kerak
    assert len(results) == 5
    for r in results:
        assert isinstance(r, list)  # FaceDetection list

    detector.close()
