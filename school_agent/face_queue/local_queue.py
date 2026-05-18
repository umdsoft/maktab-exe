"""
Lokal navbat - SQLite asosidagi doimiy navbat.

Bu modul quyidagi vazifalarni bajaradi:
- Yuz ma'lumotlarini doimiy navbatda saqlash
- Internet tiklanganda FIFO tartibda yuborish
- at-least-once kafolat (ACK kelmaguncha o'chirilmaydi)
- Disk hajmi va retention nazorati

DRY va SOLID tamoyillariga mos qayta yozilgan.

Saqlash formati: SQLite
Kafolat: at-least-once delivery

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 2.0.0
"""

import json
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Dict, Any
from dataclasses import dataclass
from enum import Enum

from utils.db_base import BaseRepository
from utils.decorators import safe_operation
from utils.logger import get_logger


class QueueItemStatus(Enum):
    """Navbat elementi holatlari."""
    PENDING = "pending"    # Yuborilmagan
    SENT = "sent"          # Yuborildi, ACK kutilmoqda
    ACKED = "acked"        # Markaz tasdiqladi


@dataclass
class QueueItem:
    """
    Navbat elementi.

    Attributes:
        id: Noyob identifikator (auto-increment)
        uuid: Yuz UUID'si
        jpeg_path: JPEG fayl yo'li (yoki None agar inline)
        jpeg_data: JPEG ma'lumot (agar inline saqlangan bo'lsa)
        metadata: Yuz metadata'si (JSON)
        offline_result: Offline tanish natijasi (agar bor bo'lsa)
        status: Joriy holat
        created_at: Yaratilgan vaqt
        sent_at: Yuborilgan vaqt (agar yuborilgan bo'lsa)
        retry_count: Qayta urinish soni
    """
    id: int
    uuid: str
    jpeg_path: Optional[str]
    jpeg_data: Optional[bytes]
    metadata: Dict[str, Any]
    offline_result: Optional[Dict[str, Any]]
    status: QueueItemStatus
    created_at: datetime
    sent_at: Optional[datetime] = None
    retry_count: int = 0


class LocalQueue(BaseRepository):
    """
    SQLite asosidagi doimiy navbat.

    BaseRepository'dan meros olib, navbat operatsiyalarini
    implement qiladi. DRY tamoyiliga mos.

    Attributes:
        retention_days: Yozuvlarni saqlash muddati
        max_disk_gb: Maksimal disk hajmi

    Kafolat:
        at-least-once - markaz ACK bermaguncha o'chirilmaydi

    Example:
        queue = LocalQueue(
            db_path="data/queue.db",
            retention_days=7,
            max_disk_gb=20
        )

        # Qo'shish
        item_id = queue.push(uuid, jpeg_data, metadata)

        # Olish va yuborish
        items = queue.peek(25)
        for item in items:
            queue.mark_sent(item.id)
            if server_ack:
                queue.ack(item.id)
    """

    # Jadval nomi
    TABLE = "queue"

    def __init__(
        self,
        db_path: str = "data/queue.db",
        retention_days: int = 7,
        max_disk_gb: float = 20.0
    ):
        """
        Navbatni yaratish/ochish.

        Args:
            db_path: Baza fayli yo'li
            retention_days: Yozuvlarni saqlash muddati (kun)
            max_disk_gb: Maksimal disk hajmi (GB)
        """
        self.retention_days = retention_days
        self.max_disk_gb = max_disk_gb

        # Parent konstruktorni chaqirish (jadval yaratadi)
        super().__init__(db_path)

    def _create_tables(self) -> None:
        """Navbat jadvalini yaratish."""
        # Asosiy jadval
        self.execute("""
            CREATE TABLE IF NOT EXISTS queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uuid TEXT UNIQUE NOT NULL,
                jpeg_path TEXT,
                jpeg_data BLOB,
                metadata TEXT NOT NULL,
                offline_result TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                sent_at TEXT,
                retry_count INTEGER DEFAULT 0
            )
        """)

        # Indekslar
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_queue_status ON queue(status)"
        )
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_queue_created ON queue(created_at)"
        )

    def _row_to_item(self, row) -> QueueItem:
        """Row'ni QueueItem'ga aylantirish."""
        return QueueItem(
            id=row['id'],
            uuid=row['uuid'],
            jpeg_path=row['jpeg_path'],
            jpeg_data=row['jpeg_data'],
            metadata=json.loads(row['metadata']) if row['metadata'] else {},
            offline_result=json.loads(row['offline_result']) if row['offline_result'] else None,
            status=QueueItemStatus(row['status']),
            created_at=datetime.fromisoformat(row['created_at']),
            sent_at=datetime.fromisoformat(row['sent_at']) if row['sent_at'] else None,
            retry_count=row['retry_count']
        )

    def push(
        self,
        uuid: str,
        jpeg_data: bytes,
        metadata: Dict[str, Any],
        offline_result: Optional[Dict[str, Any]] = None
    ) -> int:
        """
        Navbatga yangi yozuv qo'shish.

        Args:
            uuid: Yuz UUID'si
            jpeg_data: JPEG formatdagi yuz
            metadata: Yuz metadata'si
            offline_result: Offline tanish natijasi

        Returns:
            int: Yangi yozuv ID'si (-1 agar xato)
        """
        result = self.insert(self.TABLE, {
            'uuid': uuid,
            'jpeg_data': jpeg_data,
            'metadata': json.dumps(metadata),
            'offline_result': json.dumps(offline_result) if offline_result else None,
            'status': QueueItemStatus.PENDING.value,
            'created_at': datetime.now(timezone.utc).isoformat()
        })

        if result.success:
            return result.last_id
        else:
            if "UNIQUE constraint" in str(result.error):
                self.logger.warning(f"UUID allaqachon navbatda: {uuid}")
            return -1

    def peek(self, batch_size: int = 25) -> List[QueueItem]:
        """
        Navbatdan yozuvlarni olish (o'chirmasdan).

        FIFO tartibda pending holatdagi yozuvlarni qaytaradi.

        Args:
            batch_size: Maksimal yozuvlar soni

        Returns:
            List[QueueItem]: Navbat elementlari
        """
        rows = self.fetch_all(
            """
            SELECT * FROM queue
            WHERE status = ?
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (QueueItemStatus.PENDING.value, batch_size)
        )

        return [self._row_to_item(row) for row in rows]

    def mark_sent(self, item_id: int) -> bool:
        """
        Yozuvni yuborildi deb belgilash.

        Args:
            item_id: Yozuv ID'si

        Returns:
            bool: Muvaffaqiyatli belgilandi
        """
        # Atomik UPDATE - alohida SELECT (retry_count) so'rovisiz.
        # retry_count = retry_count + 1 bazaning o'zida hisoblanadi.
        result = self.execute(
            """
            UPDATE queue
            SET status = ?, sent_at = ?, retry_count = retry_count + 1
            WHERE id = ?
            """,
            (
                QueueItemStatus.SENT.value,
                datetime.now(timezone.utc).isoformat(),
                item_id,
            )
        )
        return result.success and result.row_count > 0

    def ack(self, item_id: int) -> bool:
        """
        Markaz tasdiqlashini qayd qilish.

        Args:
            item_id: Yozuv ID'si

        Returns:
            bool: Muvaffaqiyatli tasdiqlandi
        """
        return self._update_status(item_id, QueueItemStatus.ACKED)

    def nack(self, item_id: int) -> bool:
        """
        Yuborish muvaffaqiyatsiz - qaytadan pending ga.

        Args:
            item_id: Yozuv ID'si

        Returns:
            bool: Muvaffaqiyatli qaytarildi
        """
        return self._update_status(item_id, QueueItemStatus.PENDING)

    def _update_status(self, item_id: int, status: QueueItemStatus) -> bool:
        """
        Holatni yangilash (DRY - ack/nack uchun umumiy).

        Args:
            item_id: Yozuv ID'si
            status: Yangi holat

        Returns:
            bool: Muvaffaqiyatli
        """
        result = self.update(
            self.TABLE,
            {'status': status.value},
            "id = ?",
            (item_id,)
        )
        return result.success and result.row_count > 0

    def delete_item(self, item_id: int) -> bool:
        """
        Yozuvni o'chirish.

        Args:
            item_id: Yozuv ID'si

        Returns:
            bool: Muvaffaqiyatli o'chirildi
        """
        result = self.delete(self.TABLE, "id = ?", (item_id,))
        return result.success and result.row_count > 0

    def cleanup(self) -> int:
        """
        Eski va ortiqcha yozuvlarni tozalash.

        Returns:
            int: O'chirilgan yozuvlar soni
        """
        deleted = 0

        # 1. Eski acked yozuvlarni o'chirish (1 kun)
        acked_cutoff = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        result = self.delete(
            self.TABLE,
            "status = ? AND created_at < ?",
            (QueueItemStatus.ACKED.value, acked_cutoff)
        )
        deleted += result.row_count if result else 0

        # 2. Juda eski yozuvlarni o'chirish (retention_days)
        retention_cutoff = (
            datetime.now(timezone.utc) - timedelta(days=self.retention_days)
        ).isoformat()
        result = self.delete(self.TABLE, "created_at < ?", (retention_cutoff,))
        deleted += result.row_count if result else 0

        # 3. Disk hajmi tekshirish.
        # Standart SQLite DELETE ... ORDER BY ... LIMIT ni qo'llamaydi,
        # shuning uchun subquery orqali eng eski acked yozuvlar o'chiriladi.
        if self.size_mb > self.max_disk_gb * 1024:
            result = self.execute(
                """
                DELETE FROM queue
                WHERE id IN (
                    SELECT id FROM queue
                    WHERE status = ?
                    ORDER BY created_at ASC
                    LIMIT 1000
                )
                """,
                (QueueItemStatus.ACKED.value,)
            )
            deleted += result.row_count if result else 0

        # 4. VACUUM
        if deleted > 0:
            self.logger.info(f"Navbat tozalandi: {deleted} yozuv o'chirildi")
            self.vacuum()

        return deleted

    def get_stats(self) -> Dict[str, Any]:
        """
        Navbat statistikasini olish.

        Returns:
            Dict: Statistika
        """
        stats = {
            'pending': self.count(self.TABLE, "status = ?", (QueueItemStatus.PENDING.value,)),
            'sent': self.count(self.TABLE, "status = ?", (QueueItemStatus.SENT.value,)),
            'acked': self.count(self.TABLE, "status = ?", (QueueItemStatus.ACKED.value,)),
            'total_size_mb': self.size_mb,
            'oldest_item': self._get_oldest_item_date()
        }
        return stats

    def _get_oldest_item_date(self) -> Optional[datetime]:
        """Eng eski yozuv vaqtini olish."""
        row = self.fetch_one(
            "SELECT MIN(created_at) as oldest FROM queue WHERE status != ?",
            (QueueItemStatus.ACKED.value,)
        )
        if row and row['oldest']:
            return datetime.fromisoformat(row['oldest'])
        return None

    @property
    def pending_count(self) -> int:
        """Yuborilmagan yozuvlar soni."""
        return self.count(self.TABLE, "status = ?", (QueueItemStatus.PENDING.value,))

    @property
    def total_count(self) -> int:
        """Jami yozuvlar soni."""
        return self.count(self.TABLE)
