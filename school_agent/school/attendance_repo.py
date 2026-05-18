"""
AttendanceMixin - kunlik davomat (upsert, statistika, xulosa).
"""

from typing import List, Optional, Dict

from school.models import (
    _now, _today,
    ATTENDANCE_PRESENT, ATTENDANCE_ABSENT, ATTENDANCE_NONE,
)


class AttendanceMixin:
    """O'quvchi davomati - belgilash va hisobotlar."""

    def set_attendance(
        self,
        student_id: int,
        status: str,
        day: Optional[str] = None
    ) -> bool:
        """
        O'quvchi davomatini belgilash (upsert, kun bo'yicha).

        Args:
            student_id: O'quvchi ID'si
            status: 'present' | 'absent' | 'none'
            day: Sana (YYYY-MM-DD), None = bugun

        Returns:
            bool: Muvaffaqiyatli
        """
        if status not in (ATTENDANCE_PRESENT, ATTENDANCE_ABSENT, ATTENDANCE_NONE):
            return False

        day = day or _today()

        # 'none' - yozuvni o'chirish (belgilanmagan holat)
        if status == ATTENDANCE_NONE:
            self.delete(
                "attendance", "student_id = ? AND day = ?", (student_id, day)
            )
            return True

        result = self.execute(
            """
            INSERT INTO attendance (student_id, day, status, marked_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(student_id, day)
            DO UPDATE SET status = excluded.status, marked_at = excluded.marked_at
            """,
            (student_id, day, status, _now())
        )
        return result.success

    def get_student_attendance(
        self,
        student_id: int,
        limit: int = 30
    ) -> List[Dict[str, str]]:
        """
        O'quvchining davomat tarixi (oxirgi N kun).

        Args:
            student_id: O'quvchi ID'si
            limit: Maksimal yozuvlar soni

        Returns:
            List[Dict]: [{day, status, marked_at}, ...] - yangi -> eski
        """
        rows = self.fetch_all(
            """
            SELECT day, status, marked_at
            FROM attendance
            WHERE student_id = ?
            ORDER BY day DESC
            LIMIT ?
            """,
            (student_id, limit)
        )
        return [
            {"day": r["day"], "status": r["status"],
             "marked_at": r["marked_at"]}
            for r in rows
        ]

    def get_student_attendance_stats(
        self,
        student_id: int
    ) -> Dict[str, int]:
        """O'quvchi davomat statistikasi (jami keldi/kelmadi)."""
        row = self.fetch_one(
            """
            SELECT
                SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS present,
                SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS absent
            FROM attendance WHERE student_id = ?
            """,
            (ATTENDANCE_PRESENT, ATTENDANCE_ABSENT, student_id)
        )
        return {
            "present": (row["present"] or 0) if row else 0,
            "absent": (row["absent"] or 0) if row else 0,
        }

    def get_attendance_summary(
        self,
        classroom_id: int,
        day: Optional[str] = None
    ) -> Dict[str, int]:
        """
        Sinfxona uchun kunlik davomat xulosasi.

        Returns:
            Dict: {present, absent, unmarked, total}
        """
        day = day or _today()
        total = self.count("students", "classroom_id = ?", (classroom_id,))

        row = self.fetch_one(
            """
            SELECT
                SUM(CASE WHEN a.status = ? THEN 1 ELSE 0 END) AS present,
                SUM(CASE WHEN a.status = ? THEN 1 ELSE 0 END) AS absent
            FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE s.classroom_id = ? AND a.day = ?
            """,
            (ATTENDANCE_PRESENT, ATTENDANCE_ABSENT, classroom_id, day)
        )
        present = (row["present"] or 0) if row else 0
        absent = (row["absent"] or 0) if row else 0
        return {
            "present": present,
            "absent": absent,
            "unmarked": max(total - present - absent, 0),
            "total": total,
        }
