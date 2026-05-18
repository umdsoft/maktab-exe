"""
LessonMixin - haftalik dars jadvali, amal muddati, yozish oynalari.
"""

from typing import List, Optional, Dict, Any

from school.models import Lesson, _now, opt_teacher


def _norm_hhmm(value: str) -> str:
    """
    Vaqtni "HH:MM" (nol to'ldirilgan, 24-soat) ko'rinishiga keltirish.

    Jadval darvozasi vaqtlarni satr/minut sifatida solishtiradi -
    "8:00" kabi nol to'ldirilmagan qiymat darvozani buzadi. Bu yerda
    bir marta normallashtirib qo'yamiz (tahlil qilinmasa - asl).
    """
    s = (value or "").strip()
    try:
        h, m = s.split(":")
        return f"{int(h):02d}:{int(m):02d}"
    except (ValueError, AttributeError):
        return s


def _hhmm_to_min(value: str) -> Optional[int]:
    """'HH:MM' -> kun boshidan daqiqa (xato bo'lsa None)."""
    try:
        h, m = value.strip().split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


class LessonMixin:
    """Dars jadvali CRUD va agent uchun yozish oynalari."""

    # Sinf darslarini o'qituvchi + xona nomi bilan oladigan umumiy SELECT
    # (xona endi rooms jadvalida; room_id NULL = kogorta uy xonasi)
    _LESSON_SELECT = """
        SELECT l.*, t.full_name AS teacher_name, rm.name AS room_name
        FROM lessons l
        LEFT JOIN teachers t ON t.id = l.teacher_id
        LEFT JOIN rooms rm ON rm.id = l.room_id
    """

    @staticmethod
    def _row_to_lesson(r) -> Lesson:
        keys = r.keys()
        return Lesson(
            id=r["id"], classroom_id=r["classroom_id"],
            weekday=r["weekday"], period=r["period"],
            start_time=r["start_time"], end_time=r["end_time"],
            subject=r["subject"],
            teacher_id=r["teacher_id"] if "teacher_id" in keys else None,
            teacher_name=(r["teacher_name"]
                          if "teacher_name" in keys and r["teacher_name"]
                          else ""),
            room_id=r["room_id"] if "room_id" in keys else None,
            room_name=(r["room_name"]
                       if "room_name" in keys and r["room_name"]
                       else ""),
        )

    def add_lesson(
        self,
        classroom_id: int,
        weekday: int,
        period: int,
        start_time: str,
        end_time: str,
        subject: str = "",
        teacher_id: Optional[int] = None,
        room_id: Optional[int] = None
    ) -> int:
        """
        Dars jadvaliga dars qo'shish. Returns: ID (-1 agar xato).

        room_id: dars o'tiladigan fizik xona (None = uy sinfining
        o'z xonasi). Informatika/jismoniy kabi fanlar boshqa
        xonada o'tilsa shu yerda ko'rsatiladi.
        """
        result = self.insert("lessons", {
            "classroom_id": classroom_id,
            "weekday": int(weekday),
            "period": int(period),
            "start_time": _norm_hhmm(start_time),
            "end_time": _norm_hhmm(end_time),
            "subject": (subject or "").strip(),
            "teacher_id": opt_teacher(teacher_id),
            "room_id": opt_teacher(room_id),
            "created_at": _now(),
        })
        return result.last_id if result.success else -1

    def update_lesson(
        self,
        lesson_id: int,
        weekday: int,
        period: int,
        start_time: str,
        end_time: str,
        subject: str = "",
        teacher_id: Optional[int] = None,
        room_id: Optional[int] = None
    ) -> bool:
        """Darsni yangilash (xona bilan)."""
        result = self.update(
            "lessons",
            {
                "weekday": int(weekday),
                "period": int(period),
                "start_time": _norm_hhmm(start_time),
                "end_time": _norm_hhmm(end_time),
                "subject": (subject or "").strip(),
                "teacher_id": opt_teacher(teacher_id),
                "room_id": opt_teacher(room_id),
            },
            "id = ?",
            (lesson_id,)
        )
        return result.success and result.row_count > 0

    def delete_lesson(self, lesson_id: int) -> bool:
        """Darsni o'chirish."""
        result = self.delete("lessons", "id = ?", (lesson_id,))
        return result.success and result.row_count > 0

    def get_lesson(self, lesson_id: int) -> Optional[Lesson]:
        r = self.fetch_one(
            self._LESSON_SELECT + " WHERE l.id = ?", (lesson_id,)
        )
        return self._row_to_lesson(r) if r else None

    def list_lessons(self, classroom_id: int) -> List[Lesson]:
        """
        Sinf haftalik dars jadvali (o'qituvchi nomi bilan).

        Kun (weekday) va dars raqami (period) bo'yicha tartiblangan.
        """
        rows = self.fetch_all(
            self._LESSON_SELECT +
            """
            WHERE l.classroom_id = ?
            ORDER BY l.weekday ASC, l.period ASC, l.start_time ASC
            """,
            (classroom_id,)
        )
        return [self._row_to_lesson(r) for r in rows]

    def get_schedule_summaries(self) -> List[Dict[str, Any]]:
        """
        Barcha sinflar dars jadvali xulosasi (umumiy ko'rinish uchun).

        Returns:
            List[Dict]: har sinf uchun
                {id, name, floor, lesson_count, day_count,
                 schedule_from, schedule_to}
        """
        rows = self.fetch_all("""
            SELECT
                c.id, c.name, c.floor,
                c.schedule_from, c.schedule_to,
                COUNT(l.id)                  AS lesson_count,
                COUNT(DISTINCT l.weekday)    AS day_count
            FROM classrooms c
            LEFT JOIN lessons l ON l.classroom_id = c.id
            GROUP BY c.id
            ORDER BY c.floor ASC, c.name ASC
        """)
        return [
            {
                "id": r["id"], "name": r["name"], "floor": r["floor"],
                "schedule_from": r["schedule_from"] or "",
                "schedule_to": r["schedule_to"] or "",
                "lesson_count": r["lesson_count"] or 0,
                "day_count": r["day_count"] or 0,
            }
            for r in rows
        ]

    def set_schedule_period(
        self,
        classroom_id: int,
        valid_from: str,
        valid_to: str
    ) -> bool:
        """
        Dars jadvali amal qilish muddatini belgilash (3-6 oy).

        Args:
            classroom_id: Sinfxona ID'si
            valid_from: Boshlanish sanasi (YYYY-MM-DD)
            valid_to: Tugash sanasi (YYYY-MM-DD)
        """
        result = self.update(
            "classrooms",
            {
                "schedule_from": (valid_from or "").strip(),
                "schedule_to": (valid_to or "").strip(),
            },
            "id = ?",
            (classroom_id,)
        )
        return result.success and result.row_count > 0

    def get_active_lessons_in_room(
        self,
        room_id: int,
        weekday: int,
        hhmm: str,
        margin_min: int = 0
    ) -> List[Dict[str, Any]]:
        """
        Berilgan FIZIK xonada, berilgan kun va vaqtda FAOL dars(lar).

        Effektiv xona = COALESCE(l.room_id, c.home_room_id):
        dars room_id si bo'lsa - o'sha xona; bo'lmasa (NULL) -
        kogortaning uy xonasi (classrooms.home_room_id). Shu bilan
        kamera (xona) qaysi GURUH hozir shu yerda dars qilayotganini
        biladi - galereya o'sha guruh bo'yicha quriladi (Informatika/
        sport boshqa xonada o'tilsa ham).

        Vaqt SATR emas, DAQIQA bo'yicha solishtiriladi (substr
        matematika) - shu sabab margin (dars oldi/keyin grace
        oynasi) qo'llanadi va nol-to'ldirilmagan vaqtga chidamli.

        Args:
            room_id: fizik xona (rooms.id; kamera shunga bog'langan)
            weekday: 1=Dushanba .. 7=Yakshanba
            hhmm: joriy vaqt "HH:MM"
            margin_min: dars oldi/keyin grace (daqiqa); o'quvchi
                biroz erta/kech kirsa ham qamrab oladi

        Returns:
            List[Dict]: [{lesson_id, classroom_id, period, start,
                          end, subject, teacher, room_id}, ...]
                start vaqti bo'yicha tartiblangan
        """
        now_min = _hhmm_to_min(hhmm)
        if now_min is None:
            return []
        margin = max(0, int(margin_min))

        # Effektiv xona = COALESCE(l.room_id, c.home_room_id):
        # dars room_id si bo'lsa - o'sha xona; bo'lmasa - kogortaning
        # uy xonasi (classrooms.home_room_id). Shu bilan kamera (xona)
        # qaysi GURUH hozir shu yerda dars qilayotganini biladi.
        # start_min - margin <= now <= end_min + margin
        rows = self.fetch_all(
            """
            SELECT l.id, l.classroom_id, l.period,
                   l.start_time, l.end_time, l.subject,
                   l.room_id,
                   t.full_name AS teacher_name
            FROM lessons l
            LEFT JOIN teachers t ON t.id = l.teacher_id
            LEFT JOIN classrooms c ON c.id = l.classroom_id
            WHERE COALESCE(l.room_id, c.home_room_id) = ?
              AND l.weekday = ?
              AND (CAST(substr(l.start_time, 1, 2) AS INTEGER) * 60
                   + CAST(substr(l.start_time, 4, 2) AS INTEGER)) - ? <= ?
              AND (CAST(substr(l.end_time, 1, 2) AS INTEGER) * 60
                   + CAST(substr(l.end_time, 4, 2) AS INTEGER)) + ? >= ?
            ORDER BY l.start_time ASC
            """,
            (room_id, int(weekday), margin, now_min, margin, now_min)
        )
        return [
            {
                "lesson_id": r["id"],
                "classroom_id": r["classroom_id"],
                "period": r["period"],
                "start": r["start_time"],
                "end": r["end_time"],
                "subject": r["subject"],
                "teacher": r["teacher_name"] or "",
                "room_id": r["room_id"],
            }
            for r in rows
        ]

    def get_recording_windows(
        self,
        classroom_id: int,
        weekday: int
    ) -> List[Dict[str, str]]:
        """
        Agent uchun: berilgan kunda kamera yozib olishi kerak
        bo'lgan vaqt oynalari (darslar boshlanish-tugash).

        Args:
            classroom_id: Sinfxona ID'si
            weekday: Hafta kuni (1=Dushanba .. 6=Shanba)

        Returns:
            List[Dict]: [{period, start, end, subject, teacher}, ...]
                vaqt bo'yicha tartiblangan
        """
        rows = self.fetch_all(
            """
            SELECT l.period, l.start_time, l.end_time, l.subject,
                   t.full_name AS teacher_name
            FROM lessons l
            LEFT JOIN teachers t ON t.id = l.teacher_id
            WHERE l.classroom_id = ? AND l.weekday = ?
            ORDER BY l.start_time ASC
            """,
            (classroom_id, int(weekday))
        )
        return [
            {
                "period": r["period"],
                "start": r["start_time"],
                "end": r["end_time"],
                "subject": r["subject"],
                "teacher": r["teacher_name"] or "",
            }
            for r in rows
        ]
