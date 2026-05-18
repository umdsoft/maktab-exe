"""
StudentMixin - o'quvchi CRUD, kod generatsiyasi, davomatli ro'yxat.
"""

from typing import List, Optional, Dict, Any

from school.models import Student, _now, _today, ATTENDANCE_NONE


class StudentMixin:
    """O'quvchi qo'shish/yangilash/o'chirish/ro'yxat."""

    def _make_student_code(self, student_id: int) -> str:
        """
        O'quvchi kodini avtomatik yaratish.

        Format: {TUMAN3}{MAKTAB_KOD}-{ID:04d}
        Masalan: tuman "Urganch", maktab "XOR-042", id=7
                 -> "URGXOR042-0007"

        Args:
            student_id: O'quvchining avtomatik ID'si

        Returns:
            str: Noyob o'quvchi kodi
        """
        settings = self.get_settings()

        def _clean(s: str) -> str:
            return "".join(ch for ch in s if ch.isalnum()).upper()

        district = _clean(settings.get("district", ""))[:3]
        school = _clean(settings.get("school_code", ""))
        if not school:
            school = _clean(settings.get("school_name", ""))[:6] or "MKT"

        prefix = f"{district}{school}" or "MKT"
        return f"{prefix}-{student_id:04d}"

    def add_student(
        self,
        classroom_id: int,
        full_name: str,
        student_code: Optional[str] = None,
        phone: str = "",
        mahalla: str = "",
        gender: str = "",
        birth_date: str = ""
    ) -> int:
        """
        Sinfxonaga o'quvchi qo'shish.

        student_code berilmasa - tuman+maktab+id asosida
        avtomatik generatsiya qilinadi.

        Args:
            classroom_id: Sinfxona ID'si
            full_name: O'quvchi F.I.O
            student_code: Kod (None = avtomatik)

        Returns:
            int: Yangi o'quvchi ID'si (-1 agar xato)
        """
        result = self.insert("students", {
            "classroom_id": classroom_id,
            "student_code": (student_code or "").strip() or "PENDING",
            "full_name": full_name.strip(),
            "phone": (phone or "").strip(),
            "mahalla": (mahalla or "").strip(),
            "gender": (gender or "").strip(),
            "birth_date": (birth_date or "").strip(),
            "has_photo": 0,
            "has_vector": 0,
            "updated_at": _now(),
        })
        if not result.success:
            return -1

        sid = result.last_id

        # Kod berilmagan bo'lsa - avtomatik generatsiya (id asosida)
        if not student_code:
            code = self._make_student_code(sid)
            self.update(
                "students", {"student_code": code}, "id = ?", (sid,)
            )

        return sid

    def update_student(
        self,
        student_id: int,
        student_code: str,
        full_name: str,
        phone: str = "",
        mahalla: str = "",
        gender: str = "",
        birth_date: str = ""
    ) -> bool:
        """O'quvchini yangilash."""
        result = self.update(
            "students",
            {
                "student_code": student_code.strip(),
                "full_name": full_name.strip(),
                "phone": (phone or "").strip(),
                "mahalla": (mahalla or "").strip(),
                "gender": (gender or "").strip(),
                "birth_date": (birth_date or "").strip(),
                "updated_at": _now(),
            },
            "id = ?",
            (student_id,)
        )
        return result.success and result.row_count > 0

    def set_student_flags(
        self,
        student_id: int,
        has_photo: Optional[bool] = None,
        has_vector: Optional[bool] = None
    ) -> bool:
        """O'quvchi rasm/vektor holatini belgilash."""
        data: Dict[str, Any] = {"updated_at": _now()}
        if has_photo is not None:
            data["has_photo"] = 1 if has_photo else 0
        if has_vector is not None:
            data["has_vector"] = 1 if has_vector else 0

        result = self.update("students", data, "id = ?", (student_id,))
        return result.success and result.row_count > 0

    @staticmethod
    def _row_to_student(r, attendance: str = ATTENDANCE_NONE) -> Student:
        """Row -> Student (eski sxemaga chidamli)."""
        k = r.keys()
        return Student(
            id=r["id"], classroom_id=r["classroom_id"],
            student_code=r["student_code"], full_name=r["full_name"],
            has_photo=bool(r["has_photo"]),
            has_vector=bool(r["has_vector"]),
            updated_at=r["updated_at"],
            phone=r["phone"] if "phone" in k else "",
            mahalla=r["mahalla"] if "mahalla" in k else "",
            gender=r["gender"] if "gender" in k else "",
            birth_date=r["birth_date"] if "birth_date" in k else "",
            attendance=attendance,
        )

    def get_classroom_roster(
        self,
        classroom_id: int
    ) -> List[Dict[str, Any]]:
        """
        Sinf o'quvchilarining davomat uchun minimal ro'yxati.

        Davomat engine sinfga cheklangan galereya qurish va
        tanilgan student_code ni student_id ga bog'lash uchun
        ishlatadi (kichik, tez so'rov - to'liq Student emas).

        Returns:
            List[Dict]: [{student_id, student_code, full_name}, ...]
        """
        rows = self.fetch_all(
            """
            SELECT id, student_code, full_name
            FROM students
            WHERE classroom_id = ?
            ORDER BY full_name ASC
            """,
            (classroom_id,)
        )
        return [
            {
                "student_id": r["id"],
                "student_code": r["student_code"],
                "full_name": r["full_name"],
            }
            for r in rows
        ]

    def get_student(self, student_id: int) -> Optional[Student]:
        """Bitta o'quvchini ID bo'yicha olish."""
        r = self.fetch_one(
            "SELECT * FROM students WHERE id = ?", (student_id,)
        )
        return self._row_to_student(r) if r else None

    def delete_student(self, student_id: int) -> bool:
        """O'quvchini o'chirish."""
        result = self.delete("students", "id = ?", (student_id,))
        return result.success and result.row_count > 0

    def list_students(
        self,
        classroom_id: int,
        day: Optional[str] = None
    ) -> List[Student]:
        """
        Sinfxona o'quvchilari (belgilangan kun davomati bilan).

        Args:
            classroom_id: Sinfxona ID'si
            day: Davomat sanasi (YYYY-MM-DD), None = bugun
        """
        day = day or _today()
        rows = self.fetch_all(
            """
            SELECT
                s.*,
                COALESCE(a.status, ?) AS att_status
            FROM students s
            LEFT JOIN attendance a
                ON a.student_id = s.id AND a.day = ?
            WHERE s.classroom_id = ?
            ORDER BY s.full_name ASC
            """,
            (ATTENDANCE_NONE, day, classroom_id)
        )
        return [
            self._row_to_student(r, r["att_status"])
            for r in rows
        ]
