"""
DetectorPool — N ta parallel ONNX FaceDetector instance.

Muammo (oldin):
    Bitta ONNX detector + max_workers=1 executor → 12 ta kamera bitta
    thread'da seriallashtirilgan. Har detect 50ms = 12 kamera × 50ms =
    600ms per cycle → maksimal 1.7 FPS per kamera.

Yechim:
    Pool of N independent FaceDetector instances (har biri o'z thread'ida).
    Asyncio.Queue orqali frame'lar distribute qilinadi. Round-robin yoki
    "available worker takes next frame" pattern.

Arxitektura:
    ┌──────────────────────────────────────────────┐
    │  Capture threads (per camera)                 │
    │    │ frame                                    │
    │    ▼                                          │
    │  detect_queue (asyncio.Queue, bounded)        │
    │    │                                          │
    │    ▼ round-robin                              │
    │  ┌─────────┬─────────┬─────────┬──────┐      │
    │  │Worker 1 │Worker 2 │Worker 3 │ ...  │      │
    │  │ONNX 1   │ONNX 2   │ONNX 3   │      │      │
    │  └─────────┴─────────┴─────────┴──────┘      │
    │    │ detections                               │
    │    ▼                                          │
    │  process_queue (asyncio.Queue, bounded)       │
    └──────────────────────────────────────────────┘

Memory:
    Har FaceDetector ~150-200 MB (YuNet ONNX). Pool size = M
    → M × 200 MB. Kuchsiz HW (4GB) uchun M=2-3 maqbul, server uchun M=8.

Foydalanish:
    pool = DetectorPool(model_path, pool_size=4)
    await pool.start()
    # Submit frame
    faces = await pool.detect(frame)
    await pool.stop()
"""

import asyncio
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

import numpy as np

from detection.face_detector import FaceDetection, FaceDetector
from utils.logger import get_logger


@dataclass
class DetectMetrics:
    """Pool statistika."""
    submitted: int = 0
    completed: int = 0
    failed: int = 0
    queue_dropped: int = 0
    avg_latency_ms: float = 0.0
    workers: int = 0
    queue_size: int = 0
    queue_maxsize: int = 0


class DetectorPool:
    """
    Pool of N FaceDetector instances for parallel multi-camera processing.

    Thread-safe: har worker o'zining ONNX session'iga ega. Pool size
    config'dan o'qiladi (default: min(4, n_cores // 2)).
    """

    def __init__(
        self,
        model_path: str,
        pool_size: int = 0,
        max_queue_size: int = 100,
        max_inference_dim: int = 640,
    ):
        """
        Args:
            model_path: YuNet ONNX model fayl yo'li
            pool_size: Worker'lar soni (0 = auto: min(4, cpu_count // 2))
            max_queue_size: Detect queue maksimal hajmi (drop-oldest)
            max_inference_dim: Frame downscale (cropper.py bilan bir xil)
        """
        import os as _os
        if pool_size <= 0:
            cpu = _os.cpu_count() or 4
            pool_size = max(2, min(4, cpu // 2))

        self.model_path = model_path
        self.pool_size = pool_size
        self.max_queue_size = max_queue_size
        self.max_inference_dim = max_inference_dim
        self.logger = get_logger(__name__)

        # Pool of detectors (har biri alohida ONNX instance)
        self._detectors: list[FaceDetector] = []
        # Har detector uchun alohida executor (max_workers=1 — ONNX thread-safety)
        self._executors: list[ThreadPoolExecutor] = []
        # Lock — round-robin counter va submit guard
        self._lock = threading.Lock()
        self._next_worker_idx = 0
        self._started = False

        # Metrics
        self._metrics = DetectMetrics(
            workers=pool_size, queue_maxsize=max_queue_size
        )
        # Latency tracking — sliding window (deque maxlen: O(1) bound,
        # oldin list.pop(0) — O(n) har sampleda).
        self._latency_samples: deque[float] = deque(maxlen=100)
        self._latency_lock = threading.Lock()

    def start(self) -> None:
        """Pool'ni init: N ta FaceDetector + executor."""
        if self._started:
            return
        self.logger.info(
            "DetectorPool ishga tushmoqda: pool_size=%d, queue=%d",
            self.pool_size, self.max_queue_size
        )
        for i in range(self.pool_size):
            try:
                # Har detector alohida ONNX session + alohida executor
                executor = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix=f"onnx-pool-{i}"
                )
                detector = FaceDetector(
                    self.model_path,
                    max_inference_dim=self.max_inference_dim,
                    executor=executor,
                )
                self._detectors.append(detector)
                self._executors.append(executor)
            except Exception as e:
                self.logger.error("Detector %d yaratishda xato: %s", i, e)
        self._started = True
        self.logger.info(
            "DetectorPool tayyor: %d ta worker (%.1f GB nazariy max RAM)",
            len(self._detectors), len(self._detectors) * 0.2
        )

    def stop(self) -> None:
        """Pool'ni yopish — barcha executor'lar graceful shutdown."""
        if not self._started:
            return
        self.logger.info("DetectorPool to'xtatilmoqda...")
        for detector in self._detectors:
            try:
                detector.close()
            except Exception as e:
                self.logger.debug("Detector close xatosi: %s", e)
        for executor in self._executors:
            try:
                executor.shutdown(wait=True, cancel_futures=False)
            except Exception:
                pass
        self._detectors.clear()
        self._executors.clear()
        self._started = False

    async def detect(self, frame: np.ndarray) -> list[FaceDetection]:
        """
        Frame'ni detect qilish — round-robin tarzda pool worker'ga submit.

        Args:
            frame: BGR numpy array

        Returns:
            List[FaceDetection]
        """
        if not self._started or not self._detectors:
            return []

        # Round-robin worker tanlash
        with self._lock:
            idx = self._next_worker_idx % len(self._detectors)
            self._next_worker_idx += 1
            self._metrics.submitted += 1

        detector = self._detectors[idx]
        executor = self._executors[idx]

        loop = asyncio.get_running_loop()
        start = time.perf_counter()
        try:
            # `_detect_unlocked` — lock siz, chunki executor max_workers=1
            faces = await loop.run_in_executor(
                executor, detector._detect_unlocked, frame
            )
            elapsed_ms = (time.perf_counter() - start) * 1000
            self._record_latency(elapsed_ms)
            with self._lock:
                self._metrics.completed += 1
            return faces
        except Exception as e:
            self.logger.error("Pool detect xato (worker %d): %s", idx, e)
            with self._lock:
                self._metrics.failed += 1
            return []

    def _record_latency(self, ms: float) -> None:
        """Sliding window latency tracking (oxirgi 100 sample)."""
        with self._latency_lock:
            # deque(maxlen=100) — eng eski sample avtomatik chiqib ketadi
            self._latency_samples.append(ms)
            self._metrics.avg_latency_ms = (
                sum(self._latency_samples) / len(self._latency_samples)
            )

    def get_metrics(self) -> dict:
        """Pool statistika (observability uchun)."""
        with self._lock:
            return {
                "workers": self._metrics.workers,
                "submitted": self._metrics.submitted,
                "completed": self._metrics.completed,
                "failed": self._metrics.failed,
                "queue_dropped": self._metrics.queue_dropped,
                "avg_latency_ms": round(self._metrics.avg_latency_ms, 1),
                "started": self._started,
            }
