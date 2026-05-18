#!/usr/bin/env python
"""
Davomat agentini ishga tushirish (ishlab chiqarish).

school.db dagi har kamera uchun ishchi thread: jadval darvozasi ->
faqat dars vaqtida kamera ulanadi -> YuNet -> tracker -> sifat ->
SFace -> konsensus -> set_attendance (school.db).

Ishlatish:
    py run_attendance.py
    py run_attendance.py --school data/school.db --vectors data/local_vectors.db

To'xtatish: Ctrl+C (barcha kameralar toza yopiladi).

Eslatma: jonli/diagnostika sinov (RTSP/jadvalsiz) uchun:
    py -m attendance.diagnose ...

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from attendance.runner import AttendanceRunner  # noqa: E402
from attendance.attendance_engine import AttendanceConfig  # noqa: E402
from utils.logger import setup_logger, get_logger  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Maktab davomat agenti")
    ap.add_argument("--school", default="data/school.db")
    ap.add_argument("--vectors", default="data/local_vectors.db")
    ap.add_argument("--threshold", type=float, default=None,
                    help="SFace xom kosinus chegarasi (default ~0.36)")
    ap.add_argument("--consensus", type=int, default=None,
                    help="present uchun kerakli kuzatish soni (default 3)")
    ap.add_argument("--margin", type=int, default=None,
                    help="dars oldi/keyin grace daqiqa (default 0)")
    ap.add_argument("--max-blur", type=float, default=None, dest="max_blur",
                    help="min Laplacian variance, 112x112 kanonik "
                         "(default 30; past=ko'p recall)")
    ap.add_argument("--min-face", type=int, default=None, dest="min_face",
                    help="minimal yuz o'lchami px (default 80)")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()

    setup_logger(debug=args.debug)
    logger = get_logger(__name__)

    cfg = AttendanceConfig()
    if args.threshold is not None:
        cfg.cosine_threshold = args.threshold
    if args.consensus is not None:
        cfg.consensus_frames = args.consensus
    if args.margin is not None:
        cfg.lesson_margin_min = args.margin
    if args.max_blur is not None:
        cfg.max_blur = args.max_blur
    if args.min_face is not None:
        cfg.min_face_px = args.min_face

    runner = AttendanceRunner(args.school, args.vectors, cfg)
    runner.start()
    logger.info("Davomat agenti ishlamoqda. To'xtatish: Ctrl+C")

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        logger.info("Ctrl+C - to'xtatilmoqda...")
    finally:
        runner.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
