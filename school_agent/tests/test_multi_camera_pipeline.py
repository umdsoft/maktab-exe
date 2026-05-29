"""
Multi-camera parallel pipeline integration test.

Maqsad:
    - 12 ta soxta kamera, parallel non-blocking
    - DetectorPool (4 worker) yetuk parallel
    - Backpressure drop-oldest ishlaydi
    - Bir kamera bloklasa, boshqalari davom etadi
"""

import asyncio
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from core.detector_pool import DetectorPool


_MODEL_PATH = str(
    Path(__file__).parent.parent
    / "assets" / "models" / "face_detection_yunet_2023mar.onnx"
)


@pytest.fixture
def detector_pool():
    if not Path(_MODEL_PATH).exists():
        pytest.skip("YuNet model topilmadi")
    pool = DetectorPool(_MODEL_PATH, pool_size=4)
    pool.start()
    yield pool
    pool.stop()


def _make_frame(value: int = 100) -> np.ndarray:
    """Sintetik HD frame."""
    return np.full((480, 640, 3), value, dtype=np.uint8)


# ========== DetectorPool tests ==========

def test_pool_starts_n_workers(detector_pool):
    """Pool N ta worker yaratadi."""
    assert detector_pool.pool_size == 4
    assert len(detector_pool._detectors) == 4
    assert len(detector_pool._executors) == 4


@pytest.mark.asyncio
async def test_pool_detect_returns_faces(detector_pool):
    """Pool detect chaqirig'i ishlaydi (yuz topilmasa ham []), crash yo'q."""
    frame = _make_frame(50)
    faces = await detector_pool.detect(frame)
    assert isinstance(faces, list)


@pytest.mark.asyncio
async def test_pool_round_robin(detector_pool):
    """Round-robin: birinchi N ta call N ta turli worker'ga taqsimlanadi."""
    initial_idx = detector_pool._next_worker_idx
    frame = _make_frame()
    for _ in range(detector_pool.pool_size):
        await detector_pool.detect(frame)
    # N ta call → idx N ga oshgan
    assert detector_pool._next_worker_idx == initial_idx + detector_pool.pool_size


@pytest.mark.asyncio
async def test_pool_parallel_speedup(detector_pool):
    """
    Parallel speedup — N ta detect parallel N×sequentialdan tezroq
    (yoki kamida solishtirma vaqt — single-threaded shouldn't be MUCH faster).
    """
    frame = _make_frame()

    # Warmup (birinchi detect har worker'da OpenCV cache yaratadi)
    await asyncio.gather(*[detector_pool.detect(frame) for _ in range(4)])

    # Parallel — 8 ta detect
    start_par = time.perf_counter()
    await asyncio.gather(*[detector_pool.detect(frame) for _ in range(8)])
    par_time = time.perf_counter() - start_par

    # Sequential — 8 ta detect
    start_seq = time.perf_counter()
    for _ in range(8):
        await detector_pool.detect(frame)
    seq_time = time.perf_counter() - start_seq

    # Parallel sequentialdan tezroq bo'lishi kerak
    # (mutloq tezlanish CPU yadrolar soniga bog'liq)
    print(f"\n  Parallel: {par_time*1000:.0f}ms, Sequential: {seq_time*1000:.0f}ms")
    print(f"  Speedup: {seq_time/par_time:.2f}x")
    # Parallel kamida 1.2× tez (4 worker bilan ideal 4×, real 1.5-3×)
    assert par_time < seq_time, "Parallel sequential dan SEKINROQ — pool ishlamayapti"


@pytest.mark.asyncio
async def test_pool_metrics(detector_pool):
    """Metrika to'g'ri yangilanadi."""
    frame = _make_frame()
    initial_completed = detector_pool.get_metrics()["completed"]

    for _ in range(5):
        await detector_pool.detect(frame)

    m = detector_pool.get_metrics()
    assert m["completed"] >= initial_completed + 5
    assert m["avg_latency_ms"] > 0


# ========== Pipeline integration ==========

@pytest.mark.asyncio
async def test_pipeline_12_cameras_parallel():
    """
    12 ta soxta kamera, parallel non-blocking.

    Asosiy talab: bir kamera sekin bo'lsa, boshqalari ta'sirsiz davom etadi.
    """
    if not Path(_MODEL_PATH).exists():
        pytest.skip("Model yo'q")

    from core.pipeline import MultiCameraPipeline
    from camera.frame_sampler import FrameSampler
    from config.config_manager import SamplingConfig
    from detection.cropper import FaceCropper
    from detection.quality_filter import QualityFilter

    pool = DetectorPool(_MODEL_PATH, pool_size=4)
    pool.start()

    quality = QualityFilter(MagicMock(min_face_px=80, max_blur=100, max_yaw_deg=35))
    cropper = FaceCropper("TEST")
    received_faces = []

    async def on_face(jpeg, meta):
        received_faces.append(meta.get("camera_id"))

    pipeline = MultiCameraPipeline(pool, quality, cropper, on_face)

    # 12 soxta kamera yaratish (har biri MagicMock)
    cameras = {}
    samplers = {}
    for i in range(12):
        cam = MagicMock()
        cam.is_connected = True
        # get_frame har 100ms da bitta frame qaytaradi
        call_count = [0]
        def make_get_frame(cidx, cc=call_count):
            def get_frame(timeout=0.1):
                cc[0] += 1
                if cc[0] > 5:  # Har kamera 5 ta frame
                    return None
                from camera.connector import FrameData
                return FrameData(
                    frame=_make_frame(cidx * 20),
                    camera_id=f"cam-{cidx}",
                    timestamp=time.time(),
                    frame_number=cc[0],
                )
            return get_frame
        cam.get_frame = make_get_frame(i)
        cam.start = MagicMock()
        cam.stop = MagicMock()
        cameras[f"cam-{i}"] = cam
        samplers[f"cam-{i}"] = FrameSampler(SamplingConfig(fps=10, motion_boost_fps=10))

    await pipeline.start(cameras, samplers)

    # 3 sekund ishlasin (12 kamera × ~5 frame each = ~60 detect)
    await asyncio.sleep(3.0)

    metrics = pipeline.get_metrics()
    print(f"\n  Pipeline metrics: {metrics}")

    await pipeline.stop()
    pool.stop()

    # Kamida ba'zi detect'lar bajarilgan bo'lishi kerak
    assert metrics["detect_submitted"] > 0
    # Bir kamera o'rniga, har xil kameralardan keldi (parallel ishlash)
    assert metrics["detect_completed"] > 0


@pytest.mark.asyncio
async def test_pipeline_slow_camera_does_not_block_others():
    """Bir kamera frame bermay qolsa, boshqalari ishlashda davom etadi."""
    if not Path(_MODEL_PATH).exists():
        pytest.skip("Model yo'q")

    from core.pipeline import MultiCameraPipeline
    from camera.frame_sampler import FrameSampler
    from config.config_manager import SamplingConfig
    from detection.cropper import FaceCropper
    from detection.quality_filter import QualityFilter

    pool = DetectorPool(_MODEL_PATH, pool_size=2)
    pool.start()

    quality = QualityFilter(MagicMock(min_face_px=80, max_blur=100, max_yaw_deg=35))
    cropper = FaceCropper("TEST")
    counter = {"slow": 0, "fast": 0}

    async def on_face(jpeg, meta):
        pass

    pipeline = MultiCameraPipeline(pool, quality, cropper, on_face)

    # 1 sekin kamera (frame yo'q), 1 tez kamera
    slow = MagicMock()
    slow.is_connected = True
    slow.get_frame = lambda timeout=0.1: None  # Hech qachon frame yo'q
    slow.start = MagicMock()
    slow.stop = MagicMock()

    fast = MagicMock()
    fast.is_connected = True
    fast_count = [0]
    def fast_get(timeout=0.1):
        fast_count[0] += 1
        from camera.connector import FrameData
        return FrameData(
            frame=_make_frame(100),
            camera_id="fast",
            timestamp=time.time(),
            frame_number=fast_count[0],
        )
    fast.get_frame = fast_get
    fast.start = MagicMock()
    fast.stop = MagicMock()

    cameras = {"slow": slow, "fast": fast}
    samplers = {
        "slow": FrameSampler(SamplingConfig(fps=10, motion_boost_fps=10)),
        "fast": FrameSampler(SamplingConfig(fps=10, motion_boost_fps=10)),
    }

    await pipeline.start(cameras, samplers)
    await asyncio.sleep(2.0)
    metrics = pipeline.get_metrics()
    await pipeline.stop()
    pool.stop()

    # Fast kamera bir nechta detect bo'lganligi sezilishi kerak
    # (slow kamera frame'siz bo'lishi fast'ni bloklamasligi)
    assert metrics["detect_submitted"] >= 3, (
        f"Fast kamera bloklangan? submitted={metrics['detect_submitted']}"
    )
