"""
Queue moduli - Lokal navbat boshqaruvi.

Bu modul internet yo'q bo'lganda yuzlarni lokal
navbatda saqlash va internet tiklanganda yuborish
uchun javobgar.

Komponent:
- LocalQueue: SQLite asosidagi persist-queue

Xususiyatlar:
- at-least-once kafolat (markaz ACK bermaguncha o'chirilmaydi)
- FIFO tartibda yuborish
- Retention: 7 kun, maksimal 20 GB
"""

from .local_queue import LocalQueue

__all__ = ["LocalQueue"]
