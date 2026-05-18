"""
GUI moduli - Sozlash va boshqaruv interfeysi.

Bu modul kameralar, sinf xonalar va o'quvchilarni
boshqarish uchun grafik interfeys taqdim etadi.

Komponentlar:
- SettingsDialog: Asosiy sozlash oynasi
- CameraManager: Kameralarni qo'shish/o'chirish/tahrirlash
- ClassroomManager: Sinf xonalarni boshqarish
- StudentManager: O'quvchilarni boshqarish (offline baza uchun)

Texnologiya: tkinter (Python standart)
"""

from .settings_dialog import SettingsDialog
from .camera_manager import CameraManager
from .classroom_manager import ClassroomManager
from .student_manager import StudentManager

__all__ = [
    "SettingsDialog",
    "CameraManager",
    "ClassroomManager",
    "StudentManager"
]
