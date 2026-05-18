"""
RoomMixin - fizik xonalar CRUD (sinf'dan ALOHIDA).

Xona = kamera o'rnatilgan fizik makon. Sinf (Classroom) =
o'quvchilar guruhi. Maxsus xonalar (Informatika, Sport zal)
endi soxta "0 o'quvchili sinf" emas, balki haqiqiy rooms yozuvi.
"""

from typing import List, Optional

from school.models import Room, _now


class RoomMixin:
    """Xona yaratish/yangilash/o'chirish/ro'yxat."""

    def add_room(
        self,
        name: str,
        building: str = "",
        floor: int = 1
    ) -> int:
        """Yangi fizik xona qo'shish. Returns: id (-1 agar xato)."""
        result = self.insert("rooms", {
            "name": name.strip(),
            "building": (building or "").strip(),
            "floor": int(floor),
            "created_at": _now(),
        })
        return result.last_id if result.success else -1

    def update_room(
        self,
        room_id: int,
        name: str,
        building: str = "",
        floor: int = 1
    ) -> bool:
        """Xonani yangilash."""
        result = self.update(
            "rooms",
            {
                "name": name.strip(),
                "building": (building or "").strip(),
                "floor": int(floor),
            },
            "id = ?",
            (room_id,)
        )
        return result.success and result.row_count > 0

    def delete_room(self, room_id: int) -> bool:
        """
        Xonani o'chirish.

        Xavfsizlik: xonaga bog'langan sinf (home_room) yoki dars
        (lessons.room_id) bo'lsa - o'chirilmaydi (ma'lumot yaxlitligi).
        Kameralar bilan birga o'chmaydi - avval kamerani ko'chiring.
        """
        used_home = self.count("classrooms", "home_room_id = ?", (room_id,))
        used_lesson = self.count("lessons", "room_id = ?", (room_id,))
        used_cam = self.count("cameras", "room_id = ?", (room_id,))
        if used_home or used_lesson or used_cam:
            self.logger.warning(
                f"Xona {room_id} o'chirilmadi: "
                f"sinf={used_home}, dars={used_lesson}, kamera={used_cam}"
            )
            return False
        result = self.delete("rooms", "id = ?", (room_id,))
        return result.success and result.row_count > 0

    @staticmethod
    def _row_to_room(r) -> Room:
        keys = r.keys()
        return Room(
            id=r["id"], name=r["name"],
            building=r["building"] if "building" in keys else "",
            floor=r["floor"] if "floor" in keys else 1,
            created_at=r["created_at"] if "created_at" in keys else "",
            camera_count=r["cam_cnt"] if "cam_cnt" in keys else 0,
        )

    def list_rooms(self) -> List[Room]:
        """Barcha xonalar (kamera sanog'i bilan)."""
        rows = self.fetch_all("""
            SELECT r.id, r.name, r.building, r.floor, r.created_at,
                   (SELECT COUNT(*) FROM cameras WHERE room_id = r.id) AS cam_cnt
            FROM rooms r
            ORDER BY r.building ASC, r.floor ASC, r.name ASC
        """)
        return [self._row_to_room(r) for r in rows]

    def get_room(self, room_id: int) -> Optional[Room]:
        """Bitta xonani olish."""
        r = self.fetch_one("""
            SELECT r.id, r.name, r.building, r.floor, r.created_at,
                   (SELECT COUNT(*) FROM cameras WHERE room_id = r.id) AS cam_cnt
            FROM rooms r WHERE r.id = ?
        """, (room_id,))
        return self._row_to_room(r) if r else None
