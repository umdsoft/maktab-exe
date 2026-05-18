"""
TeacherMixin - o'qituvchi CRUD (maktab darajasida).
"""

from typing import List, Optional, Dict, Any

from school.models import Teacher, _now


class TeacherMixin:
    """O'qituvchi qo'shish/yangilash/o'chirish/ro'yxat."""

    @staticmethod
    def _row_to_teacher(r) -> Teacher:
        """Row -> Teacher."""
        return Teacher(
            id=r["id"], full_name=r["full_name"],
            subject=r["subject"], phone=r["phone"], mahalla=r["mahalla"],
            gender=r["gender"], birth_date=r["birth_date"],
            has_photo=bool(r["has_photo"]),
            has_vector=bool(r["has_vector"]),
            created_at=r["created_at"], updated_at=r["updated_at"],
        )

    def add_teacher(
        self,
        full_name: str,
        subject: str = "",
        phone: str = "",
        mahalla: str = "",
        gender: str = "",
        birth_date: str = ""
    ) -> int:
        """O'qituvchi qo'shish. Returns: yangi ID (-1 agar xato)."""
        now = _now()
        result = self.insert("teachers", {
            "full_name": full_name.strip(),
            "subject": (subject or "").strip(),
            "phone": (phone or "").strip(),
            "mahalla": (mahalla or "").strip(),
            "gender": (gender or "").strip(),
            "birth_date": (birth_date or "").strip(),
            "has_photo": 0,
            "has_vector": 0,
            "created_at": now,
            "updated_at": now,
        })
        return result.last_id if result.success else -1

    def update_teacher(
        self,
        teacher_id: int,
        full_name: str,
        subject: str = "",
        phone: str = "",
        mahalla: str = "",
        gender: str = "",
        birth_date: str = ""
    ) -> bool:
        """O'qituvchini yangilash."""
        result = self.update(
            "teachers",
            {
                "full_name": full_name.strip(),
                "subject": (subject or "").strip(),
                "phone": (phone or "").strip(),
                "mahalla": (mahalla or "").strip(),
                "gender": (gender or "").strip(),
                "birth_date": (birth_date or "").strip(),
                "updated_at": _now(),
            },
            "id = ?",
            (teacher_id,)
        )
        return result.success and result.row_count > 0

    def set_teacher_flags(
        self,
        teacher_id: int,
        has_photo: Optional[bool] = None,
        has_vector: Optional[bool] = None
    ) -> bool:
        """O'qituvchi rasm/vektor holatini belgilash."""
        data: Dict[str, Any] = {"updated_at": _now()}
        if has_photo is not None:
            data["has_photo"] = 1 if has_photo else 0
        if has_vector is not None:
            data["has_vector"] = 1 if has_vector else 0
        result = self.update("teachers", data, "id = ?", (teacher_id,))
        return result.success and result.row_count > 0

    def delete_teacher(self, teacher_id: int) -> bool:
        """
        O'qituvchini o'chirish.

        Bog'langan sinflarning sinf rahbari NULL ga o'tadi
        (ma'lumot buzilmaydi).
        """
        result = self.delete("teachers", "id = ?", (teacher_id,))
        if result.success and result.row_count > 0:
            # Sinf rahbari va dars o'qituvchisi bog'lanishlarini bo'shatish
            self.update(
                "classrooms", {"teacher_id": None},
                "teacher_id = ?", (teacher_id,)
            )
            self.update(
                "lessons", {"teacher_id": None},
                "teacher_id = ?", (teacher_id,)
            )
            return True
        return False

    def get_teacher(self, teacher_id: int) -> Optional[Teacher]:
        """Bitta o'qituvchini olish."""
        r = self.fetch_one(
            "SELECT * FROM teachers WHERE id = ?", (teacher_id,)
        )
        return self._row_to_teacher(r) if r else None

    def list_teachers(self) -> List[Teacher]:
        """Barcha o'qituvchilar (alifbo tartibida)."""
        rows = self.fetch_all(
            "SELECT * FROM teachers ORDER BY full_name ASC"
        )
        return [self._row_to_teacher(r) for r in rows]
