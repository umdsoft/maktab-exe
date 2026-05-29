"""
Consent management (E.C27) — bolalar biometrik ma'lumotlarini
qayta ishlash uchun ota-ona/direktor roziligini boshqarish.

GDPR-like compliance:
    - Har biometrik amal uchun yozma rozilik kerak
    - Rozilik vaqt bilan cheklangan (yiliga yangilanadi)
    - Audit trail: kim qachon rozilik berdi
    - Rozilik bekor qilinishi mumkin (parol so'rovi orqali)

School table'sida, parent-child relationships'siz minimal interface:
    - school_consent: school-level umumiy rozilik (direktor tomonidan)
    - student_consent: alohida o'quvchi uchun rozilik (kelajakda ota-ona)
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from utils.db_base import BaseRepository


@dataclass
class Consent:
    """Rozilik yozuvi."""
    id: int
    scope: str  # 'school' yoki 'student'
    scope_id: str  # school_code yoki student_id (str)
    consent_type: str  # 'biometric', 'photo', 'attendance'
    given_at: str  # ISO timestamp
    expires_at: str | None  # NULL = limitsiz
    consent_holder: str  # direktor F.I.O yoki ota-ona F.I.O
    revoked_at: str | None  # bekor qilingan bo'lsa


class ConsentManager(BaseRepository):
    """Consent CRUD + verify (E.C27)."""

    TABLE = "consents"

    def _create_tables(self) -> None:
        """consents table yaratish."""
        self.execute("""
            CREATE TABLE IF NOT EXISTS consents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL CHECK (scope IN ('school', 'student')),
                scope_id TEXT NOT NULL,
                consent_type TEXT NOT NULL,
                given_at TEXT NOT NULL,
                expires_at TEXT,
                consent_holder TEXT NOT NULL,
                revoked_at TEXT,
                UNIQUE(scope, scope_id, consent_type)
            )
        """)
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_consent_lookup "
            "ON consents(scope, scope_id, consent_type)"
        )

    def grant_consent(
        self,
        scope: str,
        scope_id: str,
        consent_type: str,
        holder: str,
        expires_at: str | None = None,
    ) -> bool:
        """
        Yangi rozilik berish (yoki yangilash).

        Args:
            scope: 'school' yoki 'student'
            scope_id: school_code yoki student_id
            consent_type: 'biometric' / 'photo' / 'attendance'
            holder: Rozilik beruvchi (F.I.O)
            expires_at: ISO timestamp (None = limitsiz)

        Returns:
            bool: Muvaffaqiyatli
        """
        now = datetime.now(UTC).isoformat()
        result = self.execute(
            """
            INSERT INTO consents (scope, scope_id, consent_type, given_at,
                                  expires_at, consent_holder, revoked_at)
            VALUES (?, ?, ?, ?, ?, ?, NULL)
            ON CONFLICT(scope, scope_id, consent_type) DO UPDATE SET
                given_at = excluded.given_at,
                expires_at = excluded.expires_at,
                consent_holder = excluded.consent_holder,
                revoked_at = NULL
            """,
            (scope, scope_id, consent_type, now, expires_at, holder)
        )
        return result.success

    def revoke_consent(self, scope: str, scope_id: str, consent_type: str) -> bool:
        """Rozilikni bekor qilish."""
        now = datetime.now(UTC).isoformat()
        result = self.execute(
            "UPDATE consents SET revoked_at = ? "
            "WHERE scope = ? AND scope_id = ? AND consent_type = ?",
            (now, scope, scope_id, consent_type)
        )
        return result.success and result.row_count > 0

    def is_consent_active(
        self,
        scope: str,
        scope_id: str,
        consent_type: str,
    ) -> bool:
        """
        Rozilik aktiv ekanligini tekshirish.

        Active = bekor qilinmagan + expires_at hali yetmagan (yoki NULL)
        """
        row = self.fetch_one(
            "SELECT given_at, expires_at, revoked_at FROM consents "
            "WHERE scope = ? AND scope_id = ? AND consent_type = ?",
            (scope, scope_id, consent_type)
        )
        if row is None:
            return False
        if row["revoked_at"]:
            return False
        if row["expires_at"]:
            now = datetime.now(UTC).isoformat()
            if now >= row["expires_at"]:
                return False
        return True

    def list_consents(self) -> list[dict[str, Any]]:
        """Barcha aktiv roziliklar."""
        rows = self.fetch_all(
            "SELECT * FROM consents WHERE revoked_at IS NULL ORDER BY given_at DESC"
        )
        return [dict(row) for row in rows]
