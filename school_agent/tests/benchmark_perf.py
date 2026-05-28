"""
Mikro-benchmark — performance o'lchash.

Refaktor before/after solishtirish uchun:
    python -m tests.benchmark_perf
"""

import time
import hashlib
import sys
import gc
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))


def bench(name: str, iterations: int):
    """Dekorator: funksiya bajarish vaqtini o'lchaydi."""
    def wrap(fn):
        gc.collect()
        # Warmup
        for _ in range(min(5, iterations)):
            fn()
        # O'lchov
        start = time.perf_counter()
        for _ in range(iterations):
            fn()
        elapsed = time.perf_counter() - start
        per_call_us = (elapsed / iterations) * 1_000_000
        print(f"  {name:<40} {per_call_us:>10.2f} µs ({iterations} marta)")
        return fn
    return wrap


def main():
    print("\n=== MIKRO-BENCHMARK ===\n")

    # Sintetik kadr
    frame_hd = np.random.randint(0, 255, (720, 1280, 3), dtype=np.uint8)
    frame_sd = np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)
    face_roi = np.random.randint(0, 255, (200, 200), dtype=np.uint8)
    face_color = np.random.randint(0, 255, (200, 200, 3), dtype=np.uint8)

    print("Laplacian variance (quality_filter):")

    @bench("CV_64F (eski)", 200)
    def _():
        lap = cv2.Laplacian(face_roi, cv2.CV_64F)
        _ = lap.var()

    @bench("CV_32F (yangi)", 200)
    def _():
        lap = cv2.Laplacian(face_roi, cv2.CV_32F)
        _ = lap.var()

    print("\nResize 200x200 -> 112x112 (cropper):")

    @bench("INTER_LINEAR (eski)", 500)
    def _():
        cv2.resize(face_color, (112, 112), interpolation=cv2.INTER_LINEAR)

    @bench("INTER_AREA (yangi)", 500)
    def _():
        cv2.resize(face_color, (112, 112), interpolation=cv2.INTER_AREA)

    print("\nFrame hash (cropper._calculate_frame_hash):")

    @bench("SHA256 64x64 (eski)", 200)
    def _():
        small = cv2.resize(frame_sd, (64, 64))
        h = hashlib.sha256(small.tobytes()).hexdigest()[:12]

    @bench("BLAKE2b 32x32 (yangi)", 200)
    def _():
        small = cv2.resize(frame_sd, (32, 32), interpolation=cv2.INTER_AREA)
        h = hashlib.blake2b(small.tobytes(), digest_size=6).hexdigest()

    print("\nFrame downscale 1280x720 -> 640x360 (face_detector):")

    @bench("INTER_LINEAR", 100)
    def _():
        cv2.resize(frame_hd, (640, 360), interpolation=cv2.INTER_LINEAR)

    @bench("INTER_AREA (yangi)", 100)
    def _():
        cv2.resize(frame_hd, (640, 360), interpolation=cv2.INTER_AREA)

    print("\ncv2.setNumThreads ta'siri:")
    cv2.setNumThreads(4)
    print(f"  setNumThreads(4):")

    @bench("    detect HD frame x10", 20)
    def _():
        for _ in range(10):
            cv2.resize(frame_hd, (640, 360))
            cv2.Laplacian(cv2.cvtColor(frame_hd, cv2.COLOR_BGR2GRAY), cv2.CV_32F)

    cv2.setNumThreads(1)
    print(f"  setNumThreads(1) (yangi):")

    @bench("    detect HD frame x10", 20)
    def _():
        for _ in range(10):
            cv2.resize(frame_hd, (640, 360))
            cv2.Laplacian(cv2.cvtColor(frame_hd, cv2.COLOR_BGR2GRAY), cv2.CV_32F)

    print("\n=== ASYNC PATTERN BENCHMARK ===\n")

    import asyncio

    async def fake_face_process():
        await asyncio.sleep(0.001)  # 1ms simulyatsiya I/O
        return True

    print("Per-face async pattern (10 ta yuz, 100 tsikl):")

    # ESKI: asyncio.run() per face
    start = time.perf_counter()
    for _ in range(100):
        for _ in range(10):
            asyncio.run(fake_face_process())
    eski_ms = (time.perf_counter() - start) * 1000
    print(f"  asyncio.run() per face (eski): {eski_ms:>10.2f} ms (1000 ta yuz)")

    # YANGI: shared event loop
    import threading

    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    time.sleep(0.1)

    start = time.perf_counter()
    futures = []
    for _ in range(100):
        for _ in range(10):
            fut = asyncio.run_coroutine_threadsafe(fake_face_process(), loop)
            futures.append(fut)
    for f in futures:
        f.result(timeout=10)
    yangi_ms = (time.perf_counter() - start) * 1000
    print(f"  shared event loop (yangi):     {yangi_ms:>10.2f} ms (1000 ta yuz)")
    print(f"  Yaxshilanish: {eski_ms / yangi_ms:.1f}x tezroq")

    loop.call_soon_threadsafe(loop.stop)
    t.join(timeout=2)

    print()


if __name__ == "__main__":
    main()
