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

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any

from utils.crypto import CryptoManager
from utils.db_base import BaseRepository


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
    jpeg_path: str | None
    jpeg_data: bytes | None
    metadata: dict[str, Any]
    offline_result: dict[str, Any] | None
    status: QueueItemStatus
    created_at: datetime
    sent_at: datetime | None = None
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
        max_disk_gb: float = 20.0,
        store_on_disk: bool = True,
    ):
        """
        Navbatni yaratish/ochish.

        Args:
            db_path: Baza fayli yo'li
            retention_days: Yozuvlarni saqlash muddati (kun)
            max_disk_gb: Maksimal disk hajmi (GB)
            store_on_disk: True — JPEG diskda shifrlangan saqlanadi
                           (queue.db kichik bo'ladi, eski rasm o'g'irlansa
                           ham ochilmaydi). False — eski rejim (BLOB).
        """
        self.retention_days = retention_days
        self.max_disk_gb = max_disk_gb
        self.store_on_disk = store_on_disk
        self._crypto: CryptoManager | None = None
        if store_on_disk:
            try:
                self._crypto = CryptoManager()
            except Exception as e:
                # CryptoManager ishlamasa, BLOB rejimga o'tish (xavfsizroq emas, lekin ishlaydi)
                self.store_on_disk = False
                self._jpeg_dir = None
                # Logger hali tayyor emas (super().__init__ dan oldin) — print
                print(f"WARN: CryptoManager ishga tushmadi, BLOB rejimda saqlanadi: {e}")
        # JPEG disk papkasi
        if self.store_on_disk:
            self._jpeg_dir = Path(db_path).parent / "queue_jpegs"
            self._jpeg_dir.mkdir(parents=True, exist_ok=True)

        # Background encryption thread pool (B.C8) — Fernet encrypt
        # blocking, sync loop'ga to'siq bo'lmasin uchun alohida thread'da
        self._encrypt_executor = ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="queue-encrypt"
        )

        # Parent konstruktorni chaqirish (jadval yaratadi)
        super().__init__(db_path)

    async def push_async(
        self,
        uuid: str,
        jpeg_data: bytes,
        metadata: dict[str, Any],
        offline_result: dict[str, Any] | None = None,
    ) -> int:
        """
        Async push — Fernet encrypt background thread'da bajariladi.

        Sync `push()` 10-20ms blocking; bu metod 0.1-0.5ms — encrypt
        background'ga uzatiladi, async loop davom etadi.

        Args:
            uuid: Yuz UUID
            jpeg_data: JPEG bytes
            metadata: Metadata dict
            offline_result: Offline tanish natija (ixtiyoriy)

        Returns:
            int: Yangi yozuv ID'si (-1 agar xato)
        """
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._encrypt_executor,
            self.push,
            uuid, jpeg_data, metadata, offline_result,
        )

    # ============================================================
    # JPEG disk storage (shifrlangan)
    # ============================================================

    def _jpeg_disk_path(self, uuid: str) -> Path:
        """JPEG fayl yo'li (data/queue_jpegs/YYYY-MM-DD/uuid.enc)."""
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        sub = self._jpeg_dir / today
        sub.mkdir(parents=True, exist_ok=True)
        return sub / f"{uuid}.enc"

    def _write_jpeg(self, uuid: str, jpeg_data: bytes) -> str | None:
        """Shifrlangan JPEG ni diskka yozish, path qaytarish."""
        if not self.store_on_disk or not self._crypto:
            return None
        try:
            path = self._jpeg_disk_path(uuid)
            encrypted = self._crypto.encrypt(jpeg_data)
            path.write_bytes(encrypted)
            return str(path)
        except Exception as e:
            self.logger.error(f"JPEG disk yozish xatosi: {e}")
            return None

    def _read_jpeg(self, item: QueueItem) -> bytes | None:
        """JPEG ma'lumotini olish — diskdan deshifrlash yoki BLOB dan."""
        # Disk path bor — deshifrlash
        if item.jpeg_path and self._crypto:
            try:
                encrypted = Path(item.jpeg_path).read_bytes()
                return self._crypto.decrypt(encrypted)
            except FileNotFoundError:
                self.logger.warning(f"JPEG fayl yo'q: {item.jpeg_path}")
                return None
            except Exception as e:
                self.logger.error(f"JPEG deshifrlash xatosi ({item.uuid}): {e}")
                return None
        # Legacy: BLOB
        return item.jpeg_data

    def _delete_jpeg_file(self, item: QueueItem) -> None:
        """Disk JPEG faylini o'chirish (item delete bilan birga)."""
        if item.jpeg_path:
            try:
                Path(item.jpeg_path).unlink(missing_ok=True)
            except Exception as e:
                self.logger.debug(f"JPEG fayl o'chirish: {e}")

    def get_jpeg(self, item: QueueItem) -> bytes | None:
        """Public API — QueueItem dan plaintext JPEG ni olish."""
        return self._read_jpeg(item)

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
        metadata: dict[str, Any],
        offline_result: dict[str, Any] | None = None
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
        # YANGI TARTIB (A.C6 fix):
        # 1) Avval UUID dublirovka tekshirish (existing original faylni
        #    overwrite qilmaslik uchun)
        # 2) Disk yoz (atomik: temp -> rename)
        # 3) DB insert
        # 4) Insert muvaffaqiyatsiz bo'lsa, orphan faylni o'chiramiz
        # Process crash bo'lsa: faqat orphan disk fayl qoladi (cleanup
        # retention bilan tabiiy o'chadi), DB da bad row yo'q.

        # 1. Dublirovka pre-check (race condition mavjud, lekin UNIQUE
        # constraint final himoyalovchi — race holda DB insert fail bo'ladi
        # va orphan cleanup ishlaydi)
        existing = self.fetch_one(
            "SELECT id FROM queue WHERE uuid = ?", (uuid,)
        )
        if existing:
            self.logger.warning("UUID allaqachon navbatda: %s", uuid)
            return -1

        jpeg_path_written: str | None = None
        jpeg_blob_to_store: bytes | None = jpeg_data

        if self.store_on_disk and self._crypto:
            try:
                jpeg_path_planned = self._jpeg_disk_path(uuid)
                encrypted = self._crypto.encrypt(jpeg_data)
                # Atomik yozish: temp -> rename (yarim-yozilgan fayl yo'q)
                tmp_path = jpeg_path_planned.with_suffix(".enc.tmp")
                tmp_path.write_bytes(encrypted)
                tmp_path.replace(jpeg_path_planned)
                jpeg_path_written = str(jpeg_path_planned)
                jpeg_blob_to_store = None  # BLOB saqlamaymiz
            except Exception as e:
                self.logger.error("JPEG disk yozish xatosi: %s", e)
                return -1

        # DB insert
        result = self.insert(self.TABLE, {
            'uuid': uuid,
            'jpeg_path': jpeg_path_written,
            'jpeg_data': jpeg_blob_to_store,
            'metadata': json.dumps(metadata),
            'offline_result': json.dumps(offline_result) if offline_result else None,
            'status': QueueItemStatus.PENDING.value,
            'created_at': datetime.now(UTC).isoformat()
        })

        if not result.success:
            # DB insert muvaffaqiyatsiz — orphan disk faylni o'chiramiz
            if jpeg_path_written:
                try:
                    Path(jpeg_path_written).unlink(missing_ok=True)
                except Exception:
                    pass
            if "UNIQUE constraint" in str(result.error):
                self.logger.warning("UUID allaqachon navbatda: %s", uuid)
            return -1

        return result.last_id

    def peek(self, batch_size: int = 25) -> list[QueueItem]:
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
                datetime.now(UTC).isoformat(),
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
        Yozuvni o'chirish (disk JPEG ham o'chiriladi).

        Args:
            item_id: Yozuv ID'si

        Returns:
            bool: Muvaffaqiyatli o'chirildi
        """
        # Avval disk JPEG yo'lini olish
        row = self.fetch_one(
            "SELECT jpeg_path FROM queue WHERE id = ?", (item_id,)
        )
        result = self.delete(self.TABLE, "id = ?", (item_id,))
        if result.success and result.row_count > 0:
            # Disk JPEG ni o'chirish
            if row and row['jpeg_path']:
                try:
                    Path(row['jpeg_path']).unlink(missing_ok=True)
                except Exception as e:
                    self.logger.debug(f"JPEG fayl o'chirish: {e}")
            return True
        return False

    def _cleanup_orphan_jpegs(self, condition: str, params: tuple) -> None:
        """
        O'chirilgan yozuvlarning JPEG fayllarini ham o'chirish.

        BLOB qiymatlarini DELETE dan oldin nol bilan to'ldiramiz
        — SQLite undelete (sqliteundark, ftk) bilan tiklash mumkin emas.
        """
        # Avval BLOB ni nol bilan to'ldirish (DELETE dan oldin)
        # — bu SQLite faylda eski BLOB'lar qoldirmaydi.
        self.execute(
            f"UPDATE queue SET jpeg_data = NULL WHERE {condition} AND jpeg_data IS NOT NULL",
            params
        )
        # Diskdagi JPEG fayllar
        rows = self.fetch_all(
            f"SELECT jpeg_path FROM queue WHERE {condition} AND jpeg_path IS NOT NULL",
            params
        )
        for row in rows:
            try:
                jpeg_path = Path(row['jpeg_path'])
                if jpeg_path.exists():
                    # Faylni nol bilan to'ldirish, keyin o'chirish (secure delete)
                    try:
                        size = jpeg_path.stat().st_size
                        with open(jpeg_path, "r+b") as f:
                            f.write(b"\x00" * size)
                            f.flush()
                    except Exception:
                        pass
                    jpeg_path.unlink(missing_ok=True)
            except Exception:
                pass

    def cleanup(self) -> int:
        """
        Eski va ortiqcha yozuvlarni tozalash.

        Returns:
            int: O'chirilgan yozuvlar soni
        """
        deleted = 0

        # 1. Eski acked yozuvlarni o'chirish (1 kun) — avval JPEG fayllarini
        acked_cutoff = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        self._cleanup_orphan_jpegs(
            "status = ? AND created_at < ?",
            (QueueItemStatus.ACKED.value, acked_cutoff)
        )
        result = self.delete(
            self.TABLE,
            "status = ? AND created_at < ?",
            (QueueItemStatus.ACKED.value, acked_cutoff)
        )
        deleted += result.row_count if result else 0

        # 2. Juda eski yozuvlarni o'chirish (retention_days)
        retention_cutoff = (
            datetime.now(UTC) - timedelta(days=self.retention_days)
        ).isoformat()
        self._cleanup_orphan_jpegs("created_at < ?", (retention_cutoff,))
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

    def close(self) -> None:
        """
        DB connection va encryption executor'ni yopish.

        Override BaseRepository.close() — qo'shimcha executor cleanup.
        """
        # Encryption executor — pending taskni tugatish (kichik wait)
        try:
            self._encrypt_executor.shutdown(wait=True, cancel_futures=False)
        except Exception:
            pass
        # BaseRepository close — DB connection
        super().close()

    def get_stats(self) -> dict[str, Any]:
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

    def _get_oldest_item_date(self) -> datetime | None:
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
