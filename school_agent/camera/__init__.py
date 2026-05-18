"""
Camera moduli - Kamera ulanish va kadr olish.

Bu modul RTSP kameralardan video oqimni olish va
kadrlani tanlash uchun javobgar.

Komponentlar:
- CameraConnector: RTSP ulanish, auto-reconnect
- FrameSampler: Kadr chastotasi, harakat aniqlash

Texnologiya: OpenCV + FFmpeg backend
"""

from .connector import CameraConnector
from .frame_sampler import FrameSampler

__all__ = ["CameraConnector", "FrameSampler"]
