"""
Davomat paketi - kamera orqali avtomatik davomat (lokal).

Tamoyil: jadval darvozasi + sinfga cheklangan galereya +
track-then-recognize + temporal konsensus.

    gallery.py           - sinfga cheklangan SFace galereya (raw-cosine)
    tracker.py           - minimal IoU tracker (kutubxonasiz)
    attendance_engine.py - jadval darvozasi + konsensus + set_attendance
    runner.py            - jonli kamera oqimini engine ga ulaydi

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

from attendance.gallery import ClassroomGallery
from attendance.tracker import IoUTracker, Track
from attendance.attendance_engine import AttendanceEngine, AttendanceConfig

__all__ = [
    "ClassroomGallery",
    "IoUTracker",
    "Track",
    "AttendanceEngine",
    "AttendanceConfig",
]
