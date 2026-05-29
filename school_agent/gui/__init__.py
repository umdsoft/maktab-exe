"""
GUI moduli — DEPRECATED (v2.0 dan).

Bu modul **eski tkinter asosidagi UI** edi (v1.0). v2.0 dan boshlab
**web UI** (`web/app.py` + `run_app.py`, Flask + pywebview) ishlatiladi.

Bu modul:
    - Production'da ishlatilmaydi (main.py + run_app.py orqali kirish)
    - 0% test coverage (web testlari mavjud)
    - Hardcoded `admin123` parol (xavfsiz emas)
    - PyInstaller spec'da ham datalar yo'q (build'da qoldirilmaydi)

Saqlanish sababi: kelajakda dev tool sifatida foydali bo'lishi mumkin
(quick local debug GUI). Production'da ishlatmang.

O'chirishdan oldin tasdiqlang:
    grep -r "from gui\|import gui" school_agent/ --include='*.py'
    # Faqat run_gui.py va gui/ ichidagi cross-imports bo'lishi kerak

Texnologiya: tkinter (Python standart) — DEPRECATED
Almashtirishi: web/app.py + run_app.py (Flask + pywebview)
"""

import warnings

warnings.warn(
    "gui/ moduli DEPRECATED — web/app.py ishlatiladi. "
    "run_gui.py faqat dev tool, production'da ishlatmang.",
    DeprecationWarning,
    stacklevel=2,
)

from .camera_manager import CameraManager
from .classroom_manager import ClassroomManager
from .settings_dialog import SettingsDialog
from .student_manager import StudentManager

__all__ = [
    "SettingsDialog",
    "CameraManager",
    "ClassroomManager",
    "StudentManager"
]
