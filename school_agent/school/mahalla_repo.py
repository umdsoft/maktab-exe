"""
MahallaMixin - tuman bo'yicha mahallalar CRUD.
"""

from typing import List, Optional

from school.models import Mahalla, _now


class MahallaMixin:
    """Mahalla qo'shish/o'chirish/ro'yxat (tuman bo'yicha)."""

    def add_mahalla(self, district: str, name: str) -> int:
        """
        Tumanga mahalla qo'shish.

        Args:
            district: Tuman nomi
            name: Mahalla nomi

        Returns:
            int: Yangi mahalla ID (-1 agar xato/dublikat)
        """
        result = self.insert("mahallas", {
            "district": district.strip(),
            "name": name.strip(),
            "created_at": _now(),
        })
        return result.last_id if result.success else -1

    def delete_mahalla(self, mahalla_id: int) -> bool:
        """Mahallani o'chirish."""
        result = self.delete("mahallas", "id = ?", (mahalla_id,))
        return result.success and result.row_count > 0

    def list_mahallas(self, district: Optional[str] = None) -> List[Mahalla]:
        """
        Mahallalar ro'yxati (tuman bo'yicha filtr).

        Args:
            district: Tuman nomi (None = barchasi)

        Returns:
            List[Mahalla]: Alifbo tartibida
        """
        if district:
            rows = self.fetch_all(
                "SELECT * FROM mahallas WHERE district = ? ORDER BY name ASC",
                (district.strip(),)
            )
        else:
            rows = self.fetch_all(
                "SELECT * FROM mahallas ORDER BY district ASC, name ASC"
            )
        return [
            Mahalla(
                id=r["id"], district=r["district"],
                name=r["name"], created_at=r["created_at"],
            )
            for r in rows
        ]
