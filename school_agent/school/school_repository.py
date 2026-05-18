"""
Maktab tuzilmasi repozitoriysi - FASAD.

Avval bu fayl 1245 qator edi (modellar + barcha CRUD bitta klassda).
Endi domen bo'yicha ajratilgan (SRP, CLAUDE.md 500-qator chegarasi):

    models.py          - dataclasslar, konstantalar, yordamchilar
    _schema.py         - SchemaMixin (DDL, migratsiya)
    settings_repo.py   - SettingsMixin (sozlamalar + stats)
    attendance_repo.py - AttendanceMixin (davomat)
    classroom_repo.py  - ClassroomMixin
    camera_repo.py     - CameraMixin
    mahalla_repo.py    - MahallaMixin
    student_repo.py    - StudentMixin
    teacher_repo.py    - TeacherMixin
    lesson_repo.py     - LessonMixin (dars jadvali)

SchoolRepository - shu mixinlarni birlashtiruvchi fasad.
Tashqi import yo'llari O'ZGARMAYDI: dataclasslar va WEEKDAYS shu
moduldan qayta eksport qilinadi (web/app.py va testlar tegilmaydi).

Ierarxik model:
    Sinfxona (classroom)
      ├── Kameralar (cameras)      - RTSP manzillar
      └── O'quvchilar (students)   - offline tanish uchun

Foreign key CASCADE: sinfxona o'chirilsa, uning kamera va
o'quvchilari ham avtomatik o'chiriladi.

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 2.0.0
"""

from utils.db_base import BaseRepository

# Modellar / konstantalar - qayta eksport (orqaga-moslik)
from school.models import (
    ATTENDANCE_PRESENT, ATTENDANCE_ABSENT, ATTENDANCE_NONE, WEEKDAYS,
    Classroom, Lesson, Camera, Mahalla, Student, Teacher, Room, Holiday,
)

# Domen mixinlari
from school._schema import SchemaMixin
from school.settings_repo import SettingsMixin
from school.attendance_repo import AttendanceMixin
from school.room_repo import RoomMixin
from school.classroom_repo import ClassroomMixin
from school.camera_repo import CameraMixin
from school.mahalla_repo import MahallaMixin
from school.student_repo import StudentMixin
from school.teacher_repo import TeacherMixin
from school.lesson_repo import LessonMixin
from school.holiday_repo import HolidayMixin

__all__ = [
    "SchoolRepository",
    "Classroom", "Lesson", "Camera", "Mahalla", "Student", "Teacher",
    "Room", "Holiday",
    "WEEKDAYS",
    "ATTENDANCE_PRESENT", "ATTENDANCE_ABSENT", "ATTENDANCE_NONE",
]


class SchoolRepository(
    SchemaMixin,
    SettingsMixin,
    AttendanceMixin,
    RoomMixin,
    ClassroomMixin,
    CameraMixin,
    MahallaMixin,
    StudentMixin,
    TeacherMixin,
    LessonMixin,
    HolidayMixin,
    BaseRepository,
):
    """
    Maktab tuzilmasi - sinfxona/kamera/o'quvchi/o'qituvchi/jadval CRUD.

    Mixinlar BaseRepository metodlariga (execute, fetch_all, fetch_one,
    insert, update, delete, count, logger) tayanadi. MRO: mixinlar
    BaseRepository'dan oldin - SchemaMixin._create_tables abstraktni
    qondiradi, __init__ esa BaseRepository'dan keladi.

    Example:
        repo = SchoolRepository("data/school.db")

        room_id = repo.add_classroom("7-A", floor=2, capacity=30)
        repo.add_camera(room_id, "Old kamera", "rtsp://...")
        repo.add_student(room_id, "Aliyev Ali")

        rooms = repo.list_classrooms()  # sanoqlar bilan
        detail = repo.get_classroom(room_id)
    """
