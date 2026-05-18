"""
Network moduli - Tarmoq va API boshqaruvi.

Bu modul markaziy server bilan aloqa, internet holati
kuzatuvi va online/offline rejim boshqaruvi uchun javobgar.

Komponentlar:
- APIClient: Markaziy server API klienti (httpx)
- NetworkMonitor: Internet holati kuzatuvchisi
- SyncManager: Online/Offline rejim boshqaruvchisi

Xavfsizlik:
- Barcha aloqa HTTPS/TLS 1.3
- JWT autentifikatsiya
- Sertifikat tekshiruvi majburiy
"""

from .api_client import APIClient
from .net_monitor import NetworkMonitor
from .sync_manager import SyncManager

__all__ = ["APIClient", "NetworkMonitor", "SyncManager"]
