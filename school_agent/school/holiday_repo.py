"""
HolidayMixin - bayram / dam olish kunlari.

Bu kunlarda davomat agenti HECH NARSA yozmaydi (jadval darvozasi
yopiq). Oraliq modeli: bir kun = start_date == end_date; uzoq
ta'til (yoz) = bitta yozuv keng oraliq bilan (90 ta qator emas).
"""

from typing import List, Optional

from school.models import Holiday, _now


def _norm_date(s: str) -> str:
    """'YYYY-MM-DD' ga keltirish; NOTO'G'RI bo'lsa '' (validatsiya)."""
    s = (s or "").strip()
    try:
        from datetime import datetime
        return datetime.strptime(s, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        return ""


class HolidayMixin:
    """Bayram kunlari CRUD + tekshiruv."""

    def add_holiday(
        self,
        start_date: str,
        end_date: str = "",
        name: str = ""
    ) -> int:
        """
        Bayram qo'shish. end_date bo'sh bo'lsa - bir kunlik.
        Returns: id (-1 agar xato / sana noto'g'ri).
        """
        sd = _norm_date(start_date)
        ed = _norm_date(end_date) if (end_date or "").strip() else sd
        if not sd or not ed:
            return -1
        if ed < sd:                       # almashtirib yuborilgan bo'lsa
            sd, ed = ed, sd
        result = self.insert("holidays", {
            "start_date": sd,
            "end_date": ed,
            "name": (name or "").strip(),
            "created_at": _now(),
        })
        return result.last_id if result.success else -1

    def delete_holiday(self, holiday_id: int) -> bool:
        """Bayramni o'chirish."""
        result = self.delete("holidays", "id = ?", (holiday_id,))
        return result.success and result.row_count > 0

    @staticmethod
    def _row_to_holiday(r) -> Holiday:
        return Holiday(
            id=r["id"], start_date=r["start_date"],
            end_date=r["end_date"], name=r["name"],
            created_at=r["created_at"] if "created_at" in r.keys() else "",
        )

    def list_holidays(self) -> List[Holiday]:
        """Barcha bayramlar (boshlanish sanasi bo'yicha)."""
        rows = self.fetch_all(
            "SELECT * FROM holidays ORDER BY start_date ASC"
        )
        return [self._row_to_holiday(r) for r in rows]

    def is_holiday(self, day: Optional[str] = None) -> bool:
        """
        Berilgan kun (YYYY-MM-DD) bayramga tushadimi.

        day None bo'lsa - bugun. Oraliq inklyuziv
        (start_date <= day <= end_date).
        """
        if day is None:
            from datetime import date
            day = date.today().isoformat()
        else:
            day = _norm_date(day)
        row = self.fetch_one(
            "SELECT 1 FROM holidays "
            "WHERE start_date <= ? AND end_date >= ? LIMIT 1",
            (day, day),
        )
        return row is not None
