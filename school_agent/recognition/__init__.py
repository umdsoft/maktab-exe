"""
Recognition moduli - Offline yuz tanish.

Bu modul internet yo'q bo'lganda lokal yuz tanish
funksiyasini ta'minlaydi.

Komponentlar:
- OfflineSFace: SFace model bilan embedding va tanish
- LocalDatabase: Shifrlangan lokal vektor bazasi

Model: face_recognition_sface_2021dec.onnx
Arxitektura: B+ (Offline lokal tanish)

MUHIM: Bu modul faqat OFFLINE rejimda ishlaydi.
Internet bor bo'lganda markaz tanish natijasi ustuvor.
"""

from .local_db import LocalDatabase
from .offline_sface import OfflineSFace

__all__ = ["OfflineSFace", "LocalDatabase"]
