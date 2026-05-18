"""
Resurs yo'lini aniqlash - dev va PyInstaller EXE uchun yagona interfeys.

PyInstaller --onedir/--onefile rejimda paketlangan fayllar
`sys._MEIPASS` papkasiga chiqariladi. Dev rejimda esa fayllar
loyiha ildizida (school_agent/) turadi. Bu modul ikkala holatda
ham to'g'ri absolyut yo'lni qaytaradi.

Misol:
    from utils.resource import resource_path

    model = resource_path("assets/models/face_detection_yunet_2023mar.onnx")
    # dev:  C:\\...\\school_agent\\assets\\models\\...onnx
    # exe:  C:\\...\\_MEI123456\\assets\\models\\...onnx

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import sys
from pathlib import Path

# Loyiha ildizi (school_agent/) - bu fayl utils/ ichida, shuning uchun parents[1]
_PROJECT_ROOT = Path(__file__).resolve().parents[1]


def resource_path(rel: str) -> str:
    """
    Resursning absolyut yo'lini qaytaradi (dev yoki EXE).

    Args:
        rel: Loyiha ildiziga nisbatan yo'l
             (masalan: "assets/models/face_detection_yunet_2023mar.onnx")

    Returns:
        str: Absolyut yo'l. EXE ichida `sys._MEIPASS` dan,
             dev rejimda loyiha ildizidan hisoblanadi.
    """
    base = getattr(sys, "_MEIPASS", None)
    base_path = Path(base) if base else _PROJECT_ROOT
    return str(base_path / rel)
