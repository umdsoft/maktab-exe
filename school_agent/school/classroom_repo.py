"""
ClassroomMixin - sinfxona CRUD (sinf rahbari va sanoqlar bilan).
"""

from typing import List, Optional

from school.models import Classroom, _now, opt_teacher


class ClassroomMixin:
    """Sinfxona yaratish/yangilash/o'chirish/ro'yxat."""

    # opt_teacher modul yordamchisi (LessonMixin ham ishlatadi - fasad birlashtiradi)
    _opt_teacher = staticmethod(opt_teacher)

    def add_classroom(
        self,
        name: str,
        floor: int = 1,
        capacity: int = 30,
        teacher_id: Optional[int] = None,
        home_room_id: Optional[int] = None
    ) -> int:
        """
        Yangi sinf (kogorta) qo'shish.

        home_room_id berilmasa - sinf nomi bilan bitta uy XONASI
        avtomatik yaratiladi va bog'lanadi (sinf odatda bitta
        xonada o'tiradi). Maxsus xonalar alohida `add_room` orqali.

        Returns:
            int: Yangi sinf ID'si (-1 agar xato)
        """
        hr = opt_teacher(home_room_id)
        auto_room = hr is None
        if auto_room:
            # Sinf uchun uy xonasini avtomatik yaratish (RoomMixin)
            hr = self.add_room(name.strip(), floor=int(floor))
            if hr < 0:
                return -1

        result = self.insert("classrooms", {
            "name": name.strip(),
            "floor": int(floor),
            "capacity": int(capacity),
            "teacher_id": opt_teacher(teacher_id),
            "home_room_id": hr,
            "created_at": _now(),
        })
        if not result.success:
            # Sinf yaratilmadi - avto yaratilgan xona yetim qolmasin
            if auto_room:
                self.delete_room(hr)
            return -1
        return result.last_id

    def update_classroom(
        self,
        classroom_id: int,
        name: str,
        floor: int,
        capacity: int,
        teacher_id: Optional[int] = None,
        home_room_id: Optional[int] = None
    ) -> bool:
        """
        Sinfni yangilash. home_room_id berilsa - uy xonasi
        o'zgaradi; berilmasa (None) - o'zgarmaydi.
        """
        data = {
            "name": name.strip(),
            "floor": int(floor),
            "capacity": int(capacity),
            "teacher_id": opt_teacher(teacher_id),
        }
        hr = opt_teacher(home_room_id)
        if hr is not None:
            data["home_room_id"] = hr
        result = self.update(
            "classrooms", data, "id = ?", (classroom_id,)
        )
        return result.success and result.row_count > 0

    def delete_classroom(self, classroom_id: int) -> bool:
        """
        Sinfxonani o'chirish.

        FK CASCADE tufayli kamera va o'quvchilar ham o'chiriladi.
        """
        result = self.delete("classrooms", "id = ?", (classroom_id,))
        return result.success and result.row_count > 0

    def list_classrooms(self) -> List[Classroom]:
        """
        Barcha sinfxonalar (kamera/o'quvchi sanoqlari bilan).

        Kartochka ko'rinishi uchun bitta so'rovda agregat.
        """
        rows = self.fetch_all("""
            SELECT
                c.id, c.name, c.floor, c.capacity, c.created_at,
                c.teacher_id, c.home_room_id,
                c.schedule_from, c.schedule_to,
                t.full_name AS teacher_name,
                hr.name AS home_room_name,
                (SELECT COUNT(*) FROM cameras
                    WHERE room_id = c.home_room_id) AS cam_cnt,
                (SELECT COUNT(*) FROM students WHERE classroom_id = c.id) AS stu_cnt
            FROM classrooms c
            LEFT JOIN teachers t ON t.id = c.teacher_id
            LEFT JOIN rooms hr ON hr.id = c.home_room_id
            ORDER BY c.floor ASC, c.name ASC
        """)
        return [self._row_to_classroom(r) for r in rows]

    def get_classroom(self, classroom_id: int) -> Optional[Classroom]:
        """Bitta sinfxonani olish (sanoqlar + sinf rahbari bilan)."""
        r = self.fetch_one("""
            SELECT
                c.id, c.name, c.floor, c.capacity, c.created_at,
                c.teacher_id, c.home_room_id,
                c.schedule_from, c.schedule_to,
                t.full_name AS teacher_name,
                hr.name AS home_room_name,
                (SELECT COUNT(*) FROM cameras
                    WHERE room_id = c.home_room_id) AS cam_cnt,
                (SELECT COUNT(*) FROM students WHERE classroom_id = c.id) AS stu_cnt
            FROM classrooms c
            LEFT JOIN teachers t ON t.id = c.teacher_id
            LEFT JOIN rooms hr ON hr.id = c.home_room_id
            WHERE c.id = ?
        """, (classroom_id,))

        return self._row_to_classroom(r) if r else None

    @staticmethod
    def _row_to_classroom(r) -> Classroom:
        """Row -> Classroom (sinf rahbari nomi bilan)."""
        keys = r.keys()
        return Classroom(
            id=r["id"], name=r["name"], floor=r["floor"],
            capacity=r["capacity"], created_at=r["created_at"],
            camera_count=r["cam_cnt"], student_count=r["stu_cnt"],
            teacher_id=r["teacher_id"] if "teacher_id" in keys else None,
            teacher_name=(r["teacher_name"]
                          if "teacher_name" in keys and r["teacher_name"]
                          else ""),
            schedule_from=(r["schedule_from"]
                           if "schedule_from" in keys and r["schedule_from"]
                           else ""),
            schedule_to=(r["schedule_to"]
                         if "schedule_to" in keys and r["schedule_to"]
                         else ""),
            home_room_id=(r["home_room_id"]
                          if "home_room_id" in keys else None),
            home_room_name=(r["home_room_name"]
                            if "home_room_name" in keys and r["home_room_name"]
                            else ""),
        )
