"""
SettingsMixin - maktab sozlamalari (key-value) va dashboard statistikasi.
"""

from typing import Dict, Any

from school.models import _today, ATTENDANCE_PRESENT


class SettingsMixin:
    """Maktab sozlamalari va agregat statistika."""

    # Default maktab sozlamalari
    _DEFAULT_SETTINGS = {
        "school_name": "",
        "school_code": "",
        "region": "Xorazm viloyati",
        "district": "",
        "director": "",
        "server_url": "https://monitoring.xorazm.uz",
    }

    def get_settings(self) -> Dict[str, str]:
        """
        Maktab sozlamalarini olish (defaultlar bilan birlashtirilgan).

        Returns:
            Dict[str, str]: Barcha sozlama kalit-qiymatlari
        """
        settings = dict(self._DEFAULT_SETTINGS)
        for row in self.fetch_all("SELECT key, value FROM school_settings"):
            settings[row["key"]] = row["value"]
        return settings

    def save_settings(self, data: Dict[str, Any]) -> bool:
        """
        Maktab sozlamalarini saqlash (upsert).

        Args:
            data: Saqlanadigan kalit-qiymatlar

        Returns:
            bool: Muvaffaqiyatli saqlandi
        """
        ok = True
        for key, value in data.items():
            if key not in self._DEFAULT_SETTINGS:
                continue  # Faqat ma'lum kalitlar
            result = self.execute(
                """
                INSERT INTO school_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(value).strip())
            )
            ok = ok and result.success
        return ok

    def get_stats(self) -> Dict[str, int]:
        """
        Maktab bo'yicha agregat statistika (dashboard uchun).

        Returns:
            Dict[str, int]: Sinfxona/kamera/o'quvchi sanoqlari
        """
        row = self.fetch_one("""
            SELECT
                (SELECT COUNT(*) FROM classrooms)                   AS classrooms,
                (SELECT COUNT(*) FROM rooms)                         AS rooms,
                (SELECT COUNT(*) FROM cameras)                      AS cameras,
                (SELECT COUNT(*) FROM students)                     AS students,
                (SELECT COUNT(*) FROM students WHERE has_vector=1)  AS with_vector,
                (SELECT COUNT(*) FROM students WHERE has_photo=1)   AS with_photo,
                (SELECT COUNT(*) FROM teachers)                     AS teachers,
                (SELECT COUNT(*) FROM attendance
                    WHERE day = ? AND status = ?)                   AS present_today
        """, (_today(), ATTENDANCE_PRESENT))
        return {
            "classrooms": row["classrooms"] or 0,
            "rooms": row["rooms"] or 0,
            "cameras": row["cameras"] or 0,
            "students": row["students"] or 0,
            "teachers": row["teachers"] or 0,
            "students_with_vector": row["with_vector"] or 0,
            "students_with_photo": row["with_photo"] or 0,
            "present_today": row["present_today"] or 0,
        }
