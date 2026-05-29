"""
End-to-end per-yuz latency benchmark — 1 ta yuzni "rasmga olib jo'natish"
qancha ms olishini bosqichma-bosqich o'lchaydi (haqiqiy ONNX modellar bilan).

Ishga tushirish:
    python -m tests.benchmark_pipeline

Bosqichlar:
    detect (YuNet)  → quality → crop+JPEG → recognize (SFace, offline) → encrypt
Capture (RTSP o'qish) — I/O bound, kameraga bog'liq (alohida izoh).
"""

import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))

from cryptography.fernet import Fernet  # noqa: E402

from detection.cropper import FaceCropper  # noqa: E402
from detection.face_detector import FaceDetection, FaceDetector  # noqa: E402
from detection.quality_filter import QualityFilter  # noqa: E402
from recognition.offline_sface import OfflineSFace  # noqa: E402

cv2.setNumThreads(1)
cv2.setUseOptimized(True)

_MODELS = Path(__file__).parent.parent / "assets" / "models"
_YUNET = _MODELS / "face_detection_yunet_2023mar.onnx"
_SFACE = _MODELS / "face_recognition_sface_2021dec.onnx"


def _measure(fn, iterations: int, warmup: int = 5):
    """fn ni o'lchaydi → (mean_ms, min_ms, max_ms)."""
    for _ in range(min(warmup, iterations)):
        fn()
    samples = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    samples.sort()
    return sum(samples) / len(samples), samples[0], samples[-1]


def _fake_face(w=1280, h=720) -> FaceDetection:
    """Kadr markazida realistik bbox + 5 landmark."""
    bw, bh = 180, 180
    x, y = (w - bw) // 2, (h - bh) // 2
    lm = np.array([
        [x + 55, y + 70],    # chap ko'z
        [x + 125, y + 70],   # o'ng ko'z
        [x + 90, y + 105],   # burun
        [x + 62, y + 140],   # og'iz chap
        [x + 118, y + 140],  # og'iz o'ng
    ], dtype=np.float32)
    return FaceDetection(bbox=(x, y, bw, bh), confidence=0.95, landmarks=lm)


def main():
    print("\n=== PER-YUZ LATENCY BENCHMARK (haqiqiy modellar) ===\n")
    if not _YUNET.exists() or not _SFACE.exists():
        print("Modellar topilmadi — o'lchab bo'lmaydi.")
        return

    frame = np.random.randint(0, 255, (720, 1280, 3), dtype=np.uint8)
    face = _fake_face()
    face_crop = np.random.randint(0, 255, (180, 180, 3), dtype=np.uint8)

    detector = FaceDetector(str(_YUNET))
    quality = QualityFilter(None)
    cropper = FaceCropper("XOR-001")
    sface = OfflineSFace(str(_SFACE), 0.5)
    fkey = Fernet(Fernet.generate_key())

    # JPEG namuna (encrypt o'lchovi uchun)
    cres0 = cropper.crop(frame, face, "cam-1", keep_image=True)
    jpeg_sample = cres0.jpeg_data or b"\x00" * 8192

    results = []

    m = _measure(lambda: detector.detect(frame), 40)
    results.append(("1. detect — YuNet (1280x720 kadr)", m))

    m = _measure(lambda: quality.check(frame, face), 200)
    results.append(("2. quality filter (blur+pose+size)", m))

    m = _measure(lambda: cropper.crop(frame, face, "cam-1", keep_image=True), 200)
    results.append(("3. crop + JPEG encode", m))

    m = _measure(lambda: sface.get_embedding(face_crop), 40)
    results.append(("4. recognize — SFace embedding (offline)", m))

    m = _measure(lambda: fkey.encrypt(jpeg_sample), 500)
    results.append(("5. Fernet encrypt (offline queue push)", m))

    print(f"  {'Bosqich':<44}{'mean':>9}{'min':>9}{'max':>9}")
    print("  " + "-" * 70)
    for name, (mean, mn, mx) in results:
        print(f"  {name:<44}{mean:>8.2f}ms{mn:>8.2f}ms{mx:>8.2f}ms")
    print("  " + "-" * 70)

    by = {n: r[0] for n, r in results}
    detect = by["1. detect — YuNet (1280x720 kadr)"]
    qual = by["2. quality filter (blur+pose+size)"]
    crop = by["3. crop + JPEG encode"]
    rec = by["4. recognize — SFace embedding (offline)"]
    enc = by["5. Fernet encrypt (offline queue push)"]

    online = detect + qual + crop
    offline = detect + qual + crop + rec + enc
    print(f"\n  ONLINE  yo'l (detect+quality+crop, keyin tarmoqqa): "
          f"{online:.1f} ms / yuz (CPU ishi)")
    print(f"  OFFLINE yo'l (+ SFace tanish + shifrlab navbatga):  "
          f"{offline:.1f} ms / yuz (CPU ishi)")
    print("\n  Eslatma: RTSP capture (kadr o'qish) I/O-bound — bu raqamlarga "
          "kirmaydi\n  (kadr allaqachon ring-buffer'da tayyor turadi). "
          "Tarmoqqa yuborish\n  (online upload) tarmoq tezligiga bog'liq, "
          "shared loop'da non-blocking.\n")


if __name__ == "__main__":
    main()
