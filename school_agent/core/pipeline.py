"""
Multi-camera async pipeline (v2.4).

Maqsad: 10-12 kamera **parallel, bloksiz** ishlashi.

Eski muammo (_main_loop):
    for cam in cameras:
        frame = get_frame()  # non-block
        faces = detect(frame)  # BLOCKING — boshqa kameralar kutadi
        process(faces)
    → 12 cam × 50ms detect = 600ms cycle = max 1.7 FPS per cam

Yangi pipeline:
    Capture (per-cam thread)
        ↓ asyncio.Queue (bounded, drop-oldest)
    Detect dispatcher (asyncio task, async)
        ↓ DetectorPool (N workers parallel)
        ↓ asyncio.Queue
    Process (asyncio task: quality → crop → submit)

Har stage'da:
    - Bounded queue (drop-oldest backpressure)
    - Adaptive sampling (queue to'lganda kamera FPS pasayadi)
    - Per-camera fairness (round-robin pool worker)

Foydalanish:
    pipeline = MultiCameraPipeline(detector_pool, quality, cropper, on_face_ready)
    await pipeline.start(cameras_dict)
    # Kameralar mustaqil parallel ishlaydi
    await pipeline.stop()
"""

import asyncio
import threading
import time
from collections.abc import Callable, Awaitable
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np

from camera.connector import CameraConnector, FrameData
from camera.frame_sampler import FrameSampler
from core.detector_pool import DetectorPool
from detection.cropper import FaceCropper
from detection.quality_filter import QualityFilter
from utils.logger import get_logger


@dataclass
class PipelineMetrics:
    """Pipeline'ning to'liq metrikalari."""
    capture_queue_size: int = 0
    capture_queue_dropped: int = 0
    detect_submitted: int = 0
    detect_completed: int = 0
    quality_passed: int = 0
    quality_failed: int = 0
    faces_submitted: int = 0


class MultiCameraPipeline:
    """
    Multi-camera parallel non-blocking pipeline.

    Har kamera o'z asyncio task'i bilan ishlaydi — birovi blok bo'lsa
    boshqalari ta'sirsiz davom etadi. DetectorPool orqali ONNX
    detect parallel bajariladi.
    """

    def __init__(
        self,
        detector_pool: DetectorPool,
        quality_filter: QualityFilter,
        cropper: FaceCropper,
        on_face_ready: Callable[[bytes, dict[str, Any]], Awaitable[None]],
        capture_queue_size: int = 4,  # Per-cam queue (kichik — eski kadr kerak emas)
    ):
        """
        Args:
            detector_pool: DetectorPool (N workers)
            quality_filter: Sifat tekshiruvi
            cropper: Yuz kesuvchi
            on_face_ready: async callback (face_jpeg, metadata) chaqiriladi
                har sifatli yuz uchun
            capture_queue_size: Per-camera capture queue (drop-oldest)
        """
        self.detector_pool = detector_pool
        self.quality_filter = quality_filter
        self.cropper = cropper
        self.on_face_ready = on_face_ready
        self.capture_queue_size = capture_queue_size
        self.logger = get_logger(__name__)

        # Har kamera uchun async task + queue
        self._camera_tasks: dict[str, asyncio.Task] = {}
        self._camera_queues: dict[str, asyncio.Queue] = {}
        self._cameras: dict[str, CameraConnector] = {}
        self._samplers: dict[str, FrameSampler] = {}

        # Stop signal
        self._stop_event = asyncio.Event()
        self._started = False

        # Metrics
        self._metrics = PipelineMetrics()
        self._metrics_lock = threading.Lock()

    async def start(
        self,
        cameras: dict[str, CameraConnector],
        samplers: dict[str, FrameSampler],
    ) -> None:
        """
        Pipeline'ni ishga tushirish — har kamera uchun parallel task.

        Args:
            cameras: {cam_id: CameraConnector}
            samplers: {cam_id: FrameSampler}
        """
        if self._started:
            return
        self._started = True
        self._stop_event.clear()
        self._cameras = cameras
        self._samplers = samplers

        # Har kamera uchun queue va worker task
        for cam_id, connector in cameras.items():
            queue: asyncio.Queue = asyncio.Queue(maxsize=self.capture_queue_size)
            self._camera_queues[cam_id] = queue

            # Capture poller (thread → asyncio.Queue bridge)
            poller = asyncio.create_task(
                self._capture_poller(cam_id, connector),
                name=f"poller-{cam_id}"
            )

            # Worker — queue dan oladi va detect → quality → submit
            worker = asyncio.create_task(
                self._camera_worker(cam_id),
                name=f"worker-{cam_id}"
            )
            self._camera_tasks[cam_id] = asyncio.gather(poller, worker)

        self.logger.info(
            "Pipeline ishga tushdi: %d kamera, capture_queue=%d, detector_pool=%d",
            len(cameras), self.capture_queue_size, self.detector_pool.pool_size
        )

    async def stop(self) -> None:
        """Pipeline'ni graceful to'xtatish."""
        if not self._started:
            return
        self.logger.info("Pipeline to'xtatilmoqda...")
        self._stop_event.set()

        # Barcha task'larni bekor qilish
        for task in self._camera_tasks.values():
            try:
                task.cancel()
            except Exception:
                pass

        # Tugashini kutish
        await asyncio.gather(
            *self._camera_tasks.values(),
            return_exceptions=True
        )
        self._camera_tasks.clear()
        self._camera_queues.clear()
        self._started = False
        self.logger.info("Pipeline to'xtatildi")

    async def _capture_poller(
        self,
        cam_id: str,
        connector: CameraConnector,
    ) -> None:
        """
        Per-camera frame poller — thread'dan asyncio.Queue ga.

        Drop-oldest: queue to'lganda eski kadr tashlanadi (real-time).
        """
        queue = self._camera_queues[cam_id]
        sampler = self._samplers.get(cam_id)
        loop = asyncio.get_running_loop()

        try:
            while not self._stop_event.is_set():
                if not connector.is_connected:
                    await asyncio.sleep(0.5)
                    continue

                # Sync get_frame — thread'dan, executor orqali (block emas)
                frame_data = await loop.run_in_executor(
                    None, connector.get_frame, 0.1
                )

                if frame_data is None:
                    await asyncio.sleep(0.01)
                    continue

                # FPS sampling
                if sampler and not sampler.should_process(frame_data.frame):
                    continue

                # Queue'ga qo'shish (drop-oldest)
                if queue.full():
                    try:
                        queue.get_nowait()  # Eski kadr drop
                        with self._metrics_lock:
                            self._metrics.capture_queue_dropped += 1
                    except asyncio.QueueEmpty:
                        pass
                try:
                    queue.put_nowait(frame_data)
                except asyncio.QueueFull:
                    pass

        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.logger.error("Capture poller %s xatosi: %s", cam_id, e)

    async def _camera_worker(self, cam_id: str) -> None:
        """
        Per-camera worker — queue'dan kadr oladi, detect+quality+submit.

        Boshqa kameralar ta'sirsiz — har worker mustaqil async task.
        """
        queue = self._camera_queues[cam_id]
        try:
            while not self._stop_event.is_set():
                try:
                    frame_data: FrameData = await asyncio.wait_for(
                        queue.get(), timeout=1.0
                    )
                except asyncio.TimeoutError:
                    continue

                frame = frame_data.frame
                with self._metrics_lock:
                    self._metrics.detect_submitted += 1

                # Detect — pool worker'ga (parallel)
                try:
                    faces = await self.detector_pool.detect(frame)
                except Exception as e:
                    self.logger.error("Detect xato %s: %s", cam_id, e)
                    continue

                with self._metrics_lock:
                    self._metrics.detect_completed += 1

                if not faces:
                    continue

                # Quality + crop + submit har yuz uchun
                for face in faces:
                    try:
                        quality_result = self.quality_filter.check(frame, face)
                    except Exception as e:
                        self.logger.debug("Quality xato: %s", e)
                        continue

                    if not quality_result.passed:
                        with self._metrics_lock:
                            self._metrics.quality_failed += 1
                        continue

                    with self._metrics_lock:
                        self._metrics.quality_passed += 1

                    # Crop + JPEG
                    try:
                        crop_result = self.cropper.crop(
                            frame, face, cam_id, keep_image=True
                        )
                    except Exception as e:
                        self.logger.debug("Crop xato: %s", e)
                        continue

                    if not crop_result.jpeg_data:
                        continue

                    metadata = {
                        "uuid": crop_result.uuid,
                        "school_code": crop_result.metadata.school_code,
                        "camera_id": crop_result.metadata.camera_id,
                        "captured_at": crop_result.metadata.captured_at,
                        "bbox": crop_result.metadata.bbox,
                        "frame_hash": crop_result.metadata.frame_hash,
                    }

                    # Submit (callback async — sync_manager.process_face)
                    try:
                        await self.on_face_ready(
                            crop_result.jpeg_data, metadata
                        )
                        with self._metrics_lock:
                            self._metrics.faces_submitted += 1
                    except Exception as e:
                        self.logger.error("Face submit xato: %s", e)

        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.logger.error("Camera worker %s xatosi: %s", cam_id, e)

    def get_metrics(self) -> dict[str, Any]:
        """Pipeline + DetectorPool metrikalari."""
        with self._metrics_lock:
            cam_metrics = {}
            for cam_id, queue in self._camera_queues.items():
                cam_metrics[cam_id] = {
                    "queue_size": queue.qsize(),
                    "queue_maxsize": self.capture_queue_size,
                }
            return {
                "cameras": cam_metrics,
                "capture_queue_dropped": self._metrics.capture_queue_dropped,
                "detect_submitted": self._metrics.detect_submitted,
                "detect_completed": self._metrics.detect_completed,
                "quality_passed": self._metrics.quality_passed,
                "quality_failed": self._metrics.quality_failed,
                "faces_submitted": self._metrics.faces_submitted,
                "pool": self.detector_pool.get_metrics(),
            }
