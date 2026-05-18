"""
CameraMixin - XONA (rooms) kameralari CRUD (RTSP).

Kamera SINF emas, XONAGA tegishli (cameras.room_id, FK rooms).
Eski classroom_id li jadval _migrate_cameras_rebuild orqali
yangi sxemaga keltiriladi.
"""

from typing import List, Optional

from school.models import Camera, _now


class CameraMixin:
    """Kamera yaratish/yangilash/o'chirish/olish (xona bo'yicha)."""

    @staticmethod
    def _row_to_camera(r) -> Camera:
        return Camera(
            id=r["id"], room_id=r["room_id"],
            name=r["name"], rtsp=r["rtsp"], created_at=r["created_at"],
        )

    def add_camera(self, room_id: int, name: str, rtsp: str) -> int:
        """Xonaga kamera qo'shish."""
        result = self.insert("cameras", {
            "room_id": int(room_id),
            "name": name.strip(),
            "rtsp": rtsp.strip(),
            "created_at": _now(),
        })
        return result.last_id if result.success else -1

    def update_camera(self, camera_id: int, name: str, rtsp: str) -> bool:
        """Kamerani yangilash."""
        result = self.update(
            "cameras",
            {"name": name.strip(), "rtsp": rtsp.strip()},
            "id = ?",
            (camera_id,)
        )
        return result.success and result.row_count > 0

    def delete_camera(self, camera_id: int) -> bool:
        """Kamerani o'chirish."""
        result = self.delete("cameras", "id = ?", (camera_id,))
        return result.success and result.row_count > 0

    def get_camera(self, camera_id: int) -> Optional[Camera]:
        """Bitta kamerani ID bo'yicha olish."""
        r = self.fetch_one(
            "SELECT * FROM cameras WHERE id = ?", (camera_id,)
        )
        return self._row_to_camera(r) if r is not None else None

    def list_cameras(self, room_id: int) -> List[Camera]:
        """Xona kameralari."""
        rows = self.fetch_all(
            "SELECT * FROM cameras WHERE room_id = ? ORDER BY id ASC",
            (room_id,)
        )
        return [self._row_to_camera(r) for r in rows]

    def list_all_cameras(self) -> List[Camera]:
        """
        Barcha kameralar (xona bo'yicha guruhlangan).

        Davomat agenti uchun: har kamera qaysi XONAGA tegishli
        (room_id) - jadval darvozasi xona bo'yicha hal qilinadi.
        room_id NULL bo'lganlar (eski/buzilgan) tashlanadi.
        """
        rows = self.fetch_all(
            "SELECT * FROM cameras WHERE room_id IS NOT NULL "
            "ORDER BY room_id ASC, id ASC"
        )
        return [self._row_to_camera(r) for r in rows]
