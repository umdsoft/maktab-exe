"""
Maktab tuzilmasi paketi.

Sinfxona -> Kamera / O'quvchi ierarxik ma'lumot modeli.
"""

from school.school_repository import (
    WEEKDAYS,
    Camera,
    Classroom,
    Lesson,
    Mahalla,
    SchoolRepository,
    Student,
    Teacher,
)

__all__ = [
    "SchoolRepository",
    "Classroom",
    "Camera",
    "Student",
    "Mahalla",
    "Teacher",
    "Lesson",
    "WEEKDAYS",
]
