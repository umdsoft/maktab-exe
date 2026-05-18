"""
Config moduli - Konfiguratsiya boshqaruvi.

Bu modul shifrlangan config.json faylini o'qish, validatsiya qilish
va boshqa modullarga konfiguratsiya ma'lumotlarini taqdim etish
uchun javobgar.

Komponentlar:
- ConfigManager: Asosiy konfiguratsiya menejeri
- config.schema.json: JSON Schema validatsiya fayli

Shifrlash: AES-256 (Fernet) + Windows DPAPI
"""

from .config_manager import ConfigManager

__all__ = ["ConfigManager"]
