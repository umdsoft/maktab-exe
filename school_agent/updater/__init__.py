"""
Updater moduli - Avtomatik yangilash.

Bu modul agentni avtomatik yangilash uchun javobgar.

Komponent:
- AutoUpdater: Versiya tekshirish va yangilash

Xususiyatlar:
- Markazdan versiya tekshirish
- Imzolangan paket yuklash
- Imzo tekshirish
- Xavfsiz yangilash (rollback bilan)
"""

from .auto_updater import AutoUpdater

__all__ = ["AutoUpdater"]
