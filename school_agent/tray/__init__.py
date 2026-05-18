"""
Tray moduli - System tray ilovasi.

Bu modul Windows system tray'da agent holatini
ko'rsatish uchun javobgar.

Komponent:
- TrayApp: System tray ilovasi (pystray)

Xususiyatlar:
- Holat indikatori (yashil/sariq/qizil)
- O'ng tugma menyusi
- Tooltip (maktab kodi, holat, navbat)
"""

from .tray_app import TrayApp

__all__ = ["TrayApp"]
