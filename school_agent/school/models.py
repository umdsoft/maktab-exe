"""
Maktab domen modellari - dataclasslar, konstantalar va yordamchilar.

Avval school_repository.py (1245 qator) ichida edi. Endi alohida:
modellar mantiqdan ajratilgan (SRP), repozitoriy mixinlar shu yerdan
import qiladi. Tashqi import yo'llari o'zgarmaydi - school_repository
fasadi barchasini qayta eksport qiladi.

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

from datetime import datetime, timezone, date as _date
from typing import Optional, Dict, Any
from dataclasses import dataclass, asdict

# Davomat holatlari
ATTENDANCE_PRESENT = "present"
ATTENDANCE_ABSENT = "absent"
ATTENDANCE_NONE = "none"

# Hafta kunlari (O'zbekiston maktabi: Dushanba..Shanba)
WEEKDAYS = {
    1: "Dushanba", 2: "Seshanba", 3: "Chorshanba",
    4: "Payshanba", 5: "Juma", 6: "Shanba",
}


def _now() -> str:
    """Joriy UTC vaqt (ISO-8601)."""
    return datetime.now(timezone.utc).isoformat()


def _today() -> str:
    """Joriy sana (YYYY-MM-DD)."""
    return _date.today().isoformat()


def opt_teacher(teacher_id: Optional[int]) -> Optional[int]:
    """teacher_id ni xavfsiz int yoki None ga keltirish."""
    try:
        return int(teacher_id) if teacher_id not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        return None


@dataclass
class Room:
    """
    Fizik xona (kamera o'rnatilgan joy) - SINF dan ALOHIDA.

    Sinf (Classroom) = o'quvchilar guruhi; Room = fizik makon.
    Bir sinf odatda bitta uy xonasida o'tiradi (Classroom.home_room_id),
    lekin Informatika/sport kabi fanlar boshqa xonada o'tilishi mumkin.
    """
    id: int
    name: str
    building: str = ""
    floor: int = 1
    created_at: str = ""
    camera_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Classroom:
    """Sinf (o'quvchilar guruhi / kogorta)."""
    id: int
    name: str
    floor: int
    capacity: int
    created_at: str
    camera_count: int = 0
    student_count: int = 0
    teacher_id: Optional[int] = None    # sinf rahbari (o'qituvchi)
    teacher_name: str = ""              # JOIN orqali (ko'rsatish uchun)
    schedule_from: str = ""            # dars jadvali amal muddati (boshi)
    schedule_to: str = ""              # dars jadvali amal muddati (oxiri)
    home_room_id: Optional[int] = None  # odatdagi fizik xona (rooms.id)
    home_room_name: str = ""            # JOIN orqali (ko'rsatish uchun)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Lesson:
    """Sinf dars jadvalidagi bitta dars (haftalik)."""
    id: int
    classroom_id: int
    weekday: int                       # 1=Dushanba .. 6=Shanba
    period: int                        # dars raqami (1..N)
    start_time: str                    # HH:MM
    end_time: str                      # HH:MM
    subject: str = ""                  # fan (ixtiyoriy)
    teacher_id: Optional[int] = None   # fan o'qituvchisi (yumshoq bog'lanish)
    teacher_name: str = ""             # JOIN orqali (ko'rsatish uchun)
    room_id: Optional[int] = None      # o'tiladigan fizik xona (NULL=uy xonasi)
    room_name: str = ""                # JOIN orqali (ko'rsatish uchun)

    @property
    def weekday_name(self) -> str:
        return WEEKDAYS.get(self.weekday, "?")

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["weekday_name"] = self.weekday_name
        return d


@dataclass
class Camera:
    """Xonaga (rooms) bog'langan kamera."""
    id: int
    room_id: int
    name: str
    rtsp: str
    created_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Mahalla:
    """Tumanga tegishli mahalla."""
    id: int
    district: str
    name: str
    created_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Student:
    """Sinfxonaga bog'langan o'quvchi."""
    id: int
    classroom_id: int
    student_code: str
    full_name: str
    has_photo: bool
    has_vector: bool
    updated_at: str
    phone: str = ""                     # ixtiyoriy telefon raqam
    mahalla: str = ""                   # ixtiyoriy mahalla nomi
    gender: str = ""                    # 'male' | 'female' | ''
    birth_date: str = ""               # ixtiyoriy tug'ilgan sana (YYYY-MM-DD)
    attendance: str = ATTENDANCE_NONE  # bugungi davomat holati

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Holiday:
    """Bayram / dam olish kuni(lari) - oraliq (bir kun = start==end)."""
    id: int
    start_date: str   # YYYY-MM-DD
    end_date: str     # YYYY-MM-DD (inklyuziv)
    name: str = ""
    created_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Teacher:
    """Maktab o'qituvchisi (sinf rahbari bo'lishi mumkin)."""
    id: int
    full_name: str
    subject: str = ""                  # fan (ixtiyoriy)
    phone: str = ""
    mahalla: str = ""
    gender: str = ""                   # 'male' | 'female' | ''
    birth_date: str = ""               # YYYY-MM-DD (ixtiyoriy)
    has_photo: bool = False
    has_vector: bool = False
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
