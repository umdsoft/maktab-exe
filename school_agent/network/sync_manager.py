"""
Sinxronlash menejeri - Online/Offline rejim boshqaruvi.

Bu modul quyidagi vazifalarni bajaradi:
- Online/Offline rejim o'tishini boshqarish
- ONLINE: yuzlarni to'g'ridan markazga yuborish
- OFFLINE: lokal SFace tanish + navbatga saqlash
- Internet tiklanganda navbatni FIFO yuborish
- Markaz natijasini ustuvor qilish

Arxitektura B+ (to'liq):
1. Internet BOR -> yuzni markazga POST (online)
2. Internet YO'Q -> lokal SFace tanish + navbat (offline)
3. Internet tiklandi -> navbatni FIFO yuborish
4. Markaz natijasi doimo ustuvor (offline natija vaqtinchalik)

Example:
    manager = SyncManager(
        api_client=client,
        local_queue=queue,
        offline_recognizer=sface,
        local_db=db
    )

    manager.start()

    # Yuz qayta ishlash
    result = await manager.process_face(face_jpeg, metadata)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import Any

from face_queue.local_queue import LocalQueue
from network.api_client import APIClient, UploadResult
from network.net_monitor import NetworkMonitor, NetworkStatus
from recognition.local_db import LocalDatabase
from recognition.offline_sface import OfflineSFace, RecognitionResult
from utils.logger import get_logger


class SyncMode(Enum):
    """Sinxronlash rejimlari."""
    ONLINE = "online"    # Markazga to'g'ridan yuborish
    OFFLINE = "offline"  # Lokal tanish + navbat


@dataclass
class ProcessResult:
    """
    Yuz qayta ishlash natijasi.

    Attributes:
        uuid: Yuz UUID'si
        mode: Ishlangan rejim (online/offline)
        sent_to_server: Markazga yuborildi
        offline_result: Offline tanish natijasi (agar offline)
        server_result: Markaz natijasi (agar online)
        queued: Navbatga qo'shildi
    """
    uuid: str
    mode: SyncMode
    sent_to_server: bool = False
    offline_result: RecognitionResult | None = None
    server_result: UploadResult | None = None
    queued: bool = False
    consent_denied: bool = False  # A1: rozilik yo'q tufayli rad qilingan


class SyncManager:
    """
    Online/Offline rejim boshqaruvchisi.

    Tarmoq holatiga qarab yuzlarni to'g'ri yo'nalishga
    yo'naltiradi va navbatni boshqaradi.

    Attributes:
        api_client: Markaziy server API klienti
        net_monitor: Tarmoq holati monitori
        local_queue: Lokal navbat
        offline_recognizer: Offline SFace tanuvchi
        local_db: Lokal vektor bazasi
        mode: Joriy ish rejimi

    Ishlash tartibi:
        ONLINE rejim:
            1. Yuzni API orqali markazga yuborish
            2. Markaz natijasini qaytarish

        OFFLINE rejim:
            1. Yuzni lokal SFace bilan tanish
            2. Natija + yuz navbatga saqlash
            3. Vaqtinchalik natija qaytarish

        OFFLINE -> ONLINE o'tish:
            1. Navbatdagi barcha pending yuzlarni FIFO yuborish
            2. Markaz natijasiga ko'ra navbatni yangilash

    Example:
        manager = SyncManager(client, monitor, queue, sface, db)
        manager.start()

        result = await manager.process_face(jpeg, metadata)
        if result.mode == SyncMode.OFFLINE:
            print(f"Offline tanildi: {result.offline_result}")
    """

    # Navbat yuborish batch size
    QUEUE_BATCH_SIZE = 25

    def __init__(
        self,
        api_client: APIClient,
        net_monitor: NetworkMonitor,
        local_queue: LocalQueue,
        offline_recognizer: OfflineSFace,
        local_db: LocalDatabase,
        consent_manager=None,
        school_code: str = "",
        school_repo=None,
    ):
        """
        Sinxronlash menejerini yaratish.

        Args:
            api_client: API klienti
            net_monitor: Tarmoq monitori
            local_queue: Lokal navbat
            offline_recognizer: Offline tanuvchi
            local_db: Lokal vektor bazasi
            consent_manager: ConsentManager (A1 — agent biometric ish
                qilishdan oldin school-level rozilikni tekshiradi).
                None bo'lsa, consent tekshiruvi o'tkazib yuboriladi
                (legacy/test rejim).
            school_code: Maktab kodi (consent scope_id sifatida)
        """
        self.api_client = api_client
        self.net_monitor = net_monitor
        self.local_queue = local_queue
        self.offline_recognizer = offline_recognizer
        self.local_db = local_db
        # A1: Consent check infrastructure
        self.consent_manager = consent_manager
        self.school_code = school_code
        # Jonli davomat (keldi-ketdi) — tanilgan person_id school.db'ga
        # yoziladi, web UI uni polling bilan jonli ko'rsatadi. None bo'lsa
        # (test/legacy) — davomat yozilmaydi.
        self.school_repo = school_repo

        self.mode = SyncMode.OFFLINE  # Default holat
        self._running = False
        self._queue_sync_task: asyncio.Task | None = None
        # Shared event loop (main.py orqali set qilinadi)
        self._event_loop: asyncio.AbstractEventLoop | None = None
        # Consent dropped counter (metrika uchun)
        self._consent_dropped = 0
        self.logger = get_logger(__name__)

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """
        Shared event loop'ni o'rnatish.

        Bu chaqirilsa, sync_manager o'z asyncio.run() chaqiriqlari o'rniga
        ushbu shared loop'ga task submit qiladi.

        Args:
            loop: main.py tomonidan boshqariladigan event loop
        """
        self._event_loop = loop

    def start(self) -> None:
        """Sinxronlash menejerini ishga tushirish."""
        if self._running:
            return

        self._running = True

        # Tarmoq monitoriga callback qo'shish
        self.net_monitor.on_status_change(self._on_network_change)

        # Dastlabki rejimni aniqlash
        self._update_mode()

        self.logger.info("Sinxronlash menejeri ishga tushdi, rejim: %s", self.mode.value)

        # S1.W2 BUG FIX: agent ONLINE rejimda boshlansa va queue'da
        # pending items bo'lsa, ularni darhol sinxronlash. Oldin: faqat
        # OFFLINE → ONLINE o'tganda chaqirilardi, demak agent restart
        # qilingan paytda pending queue hech qachon yuborilmas edi.
        try:
            pending = self.local_queue.pending_count
            if self.mode == SyncMode.ONLINE and pending > 0:
                self.logger.info(
                    "Boot'da ONLINE: %d ta pending yuz, sinxronlash boshlanadi",
                    pending
                )
                self._schedule_queue_sync()
        except Exception as e:
            self.logger.warning("Boot sync trigger xatosi: %s", e)

    def stop(self) -> None:
        """Sinxronlash menejerini to'xtatish."""
        if not self._running:
            return

        self._running = False

        # Queue sync task ni bekor qilish
        if self._queue_sync_task and not self._queue_sync_task.done():
            self._queue_sync_task.cancel()

        self.logger.info("Sinxronlash menejeri to'xtatildi")

    async def process_face(
        self,
        face_image: bytes,
        metadata: dict[str, Any]
    ) -> ProcessResult:
        """
        Yuzni qayta ishlash (rejimga qarab).

        A1 — CONSENT CHECK:
            Agar ConsentManager o'rnatilgan bo'lsa, school-level
            biometric consent aktiv ekanligini tekshiradi. Yo'q bo'lsa,
            yuz ishlovsiz rad qilinadi (compliance — GDPR-like).

        Args:
            face_image: JPEG formatdagi yuz
            metadata: Yuz metadata'si

        Returns:
            ProcessResult: Qayta ishlash natijasi
        """
        uuid = metadata.get("uuid", "")

        # A1: Consent check — biometric ish qilishdan oldin
        if self.consent_manager is not None and self.school_code:
            try:
                active = self.consent_manager.is_consent_active(
                    "school", self.school_code, "biometric"
                )
                if not active:
                    self._consent_dropped += 1
                    if self._consent_dropped % 100 == 1:
                        self.logger.warning(
                            "Biometric consent yo'q (%s) — %d ta yuz rad qilindi",
                            self.school_code, self._consent_dropped
                        )
                    return ProcessResult(
                        uuid=uuid,
                        mode=self.mode,
                        sent_to_server=False,
                        consent_denied=True,
                    )
            except Exception as e:
                # Consent check fail — log + davom (fail-OPEN, agar
                # consent_manager broken bo'lsa, agent ish to'xtatmaydi)
                self.logger.error("Consent check xatosi: %s", e)

        # Rejimni yangilash
        self._update_mode()

        if self.mode == SyncMode.ONLINE:
            result = await self._process_online(face_image, metadata)
        else:
            result = await self._process_offline(face_image, metadata)

        # Jonli davomat (keldi-ketdi) — tanilgan person_id lokal school.db'ga.
        # Web UI buni polling bilan sahifani yangilamasdan ko'rsatadi.
        self._record_attendance(result)
        return result

    def _record_attendance(self, result: "ProcessResult") -> None:
        """
        Tanish natijasidan person_id ni olib lokal davomatga yozish.

        person_id manbasi: offline tanish (offline_result) yoki markaz
        javobi (server_result.person_id). Yo'q bo'lsa (tanilmagan yuz)
        yoki school_repo o'rnatilmagan bo'lsa — hech narsa qilinmaydi.
        Xato butun oqimni to'xtatmasligi kerak (fail-soft).
        """
        if self.school_repo is None:
            return
        person_id = None
        if result.offline_result and result.offline_result.person_id:
            person_id = result.offline_result.person_id
        elif result.server_result is not None:
            person_id = getattr(result.server_result, "person_id", None)
        if not person_id:
            return
        try:
            self.school_repo.record_recognition(str(person_id))
        except Exception as e:
            self.logger.debug("Davomat yozish xatosi: %s", e)

    async def _process_online(
        self,
        face_image: bytes,
        metadata: dict[str, Any]
    ) -> ProcessResult:
        """
        Online rejimda qayta ishlash.

        Args:
            face_image: JPEG yuz
            metadata: Metadata

        Returns:
            ProcessResult: Markaz natijasi
        """
        uuid = metadata.get("uuid", "")

        try:
            # Markazga yuborish
            results = await self.api_client.upload_faces([(face_image, metadata)])

            if results and results[0].success:
                return ProcessResult(
                    uuid=uuid,
                    mode=SyncMode.ONLINE,
                    sent_to_server=True,
                    server_result=results[0]
                )
            else:
                # Xato bo'lsa navbatga qo'shish
                self.logger.warning(f"Online yuborish xatosi, navbatga qo'shilmoqda: {uuid}")
                return await self._fallback_to_offline(face_image, metadata)

        except Exception as e:
            self.logger.error(f"Online qayta ishlash xatosi: {e}")
            return await self._fallback_to_offline(face_image, metadata)

    async def _fallback_to_offline(
        self,
        face_image: bytes,
        metadata: dict[str, Any]
    ) -> ProcessResult:
        """Online xatoda offline ga o'tish."""
        self.mode = SyncMode.OFFLINE
        return await self._process_offline(face_image, metadata)

    async def _process_offline(
        self,
        face_image: bytes,
        metadata: dict[str, Any]
    ) -> ProcessResult:
        """
        Offline rejimda qayta ishlash.

        Args:
            face_image: JPEG yuz
            metadata: Metadata

        Returns:
            ProcessResult: Lokal tanish natijasi
        """
        import cv2
        import numpy as np

        uuid = metadata.get("uuid", "")
        offline_result = None

        # JPEG ni numpy array ga aylantirish
        try:
            nparr = np.frombuffer(face_image, np.uint8)
            face_cv = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

            if face_cv is not None:
                # Lokal tanish
                offline_result = self.offline_recognizer.recognize(
                    face_cv,
                    self.local_db
                )

                if offline_result:
                    self.logger.debug(
                        f"Offline tanildi: {offline_result.person_id} "
                        f"(ishonch: {offline_result.confidence:.2f})"
                    )

        except Exception as e:
            self.logger.error(f"Offline tanishda xato: {e}")

        # Navbatga qo'shish
        offline_dict = None
        if offline_result:
            offline_dict = {
                "person_id": offline_result.person_id,
                "confidence": offline_result.confidence,
                "source": offline_result.source,
                "is_temporary": offline_result.is_temporary
            }

        # B.C8: push_async — Fernet encrypt background thread'da
        # (sync push 10-20ms blocking edi, async <1ms)
        queue_id = await self.local_queue.push_async(
            uuid, face_image, metadata, offline_dict
        )
        queued = queue_id > 0

        return ProcessResult(
            uuid=uuid,
            mode=SyncMode.OFFLINE,
            sent_to_server=False,
            offline_result=offline_result,
            queued=queued
        )

    def _on_network_change(
        self,
        old_status: NetworkStatus,
        new_status: NetworkStatus
    ) -> None:
        """
        Tarmoq holati o'zgarganda chaqiriladi.

        Args:
            old_status: Eski holat
            new_status: Yangi holat
        """
        self.logger.info(f"Tarmoq holati o'zgardi: {old_status.value} -> {new_status.value}")

        old_mode = self.mode
        self._update_mode()

        # OFFLINE -> ONLINE o'tganda navbatni sinxronlash
        if old_mode == SyncMode.OFFLINE and self.mode == SyncMode.ONLINE:
            self.logger.info("Online rejimga o'tildi, navbat sinxronlanmoqda...")
            self._schedule_queue_sync()

    def _schedule_queue_sync(self) -> None:
        """
        Navbat sinxronlashni rejalashtirish.

        Shared loop bor bo'lsa — unga submit (yagona loop).
        Yo'q bo'lsa — joriy loop ga task (legacy).
        Hech qaysi bo'lmasa — asyncio.run (test/standalone).
        """
        coro = self._sync_queue()

        # Shared event loop — eng ustun yo'l
        if self._event_loop is not None and not self._event_loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(coro, self._event_loop)
                return
            except RuntimeError as e:
                self.logger.warning(f"Shared loop'ga submit qilib bo'lmadi: {e}")

        # Joriy thread'da event loop bor (asosiy hol — callback ichida)
        try:
            loop = asyncio.get_running_loop()
            self._queue_sync_task = loop.create_task(coro)
            return
        except RuntimeError:
            pass

        # Hech qanday loop yo'q — yangi yaratish (faqat test/standalone)
        self.logger.debug("Event loop topilmadi, asyncio.run() ishlatiladi")
        asyncio.run(coro)

    async def _sync_queue(self) -> None:
        """
        Navbatni markazga sinxronlash.

        OFFLINE -> ONLINE o'tganda chaqiriladi.
        Navbatdagi barcha pending yuzlarni FIFO yuboradi.
        """
        total_sent = 0

        self.logger.info(f"Navbat sinxronlash boshlandi, {self.local_queue.pending_count} yuz kutmoqda")

        while self._running and self.mode == SyncMode.ONLINE:
            sent = await self._send_queue_batch()

            if sent == 0:
                break  # Navbat bo'sh yoki xato

            total_sent += sent

            # Qisqa kutish (server yukini kamaytirish)
            await asyncio.sleep(0.5)

        self.logger.info(f"Navbat sinxronlash tugadi: {total_sent} yuborildi")

        # Navbatni tozalash
        self.local_queue.cleanup()

    async def _send_queue_batch(self) -> int:
        """
        Navbatdan bir batch yuborish.

        Returns:
            int: Muvaffaqiyatli yuborilgan yuzlar soni
        """
        # Navbatdan olish
        items = self.local_queue.peek(self.QUEUE_BATCH_SIZE)

        if not items:
            return 0

        sent_count = 0

        # Batch tayyorlash — JPEG ni disk yoki BLOB dan olish.
        # MUHIM (data integrity): faqat JPEG'i topilgan item'lar batch'ga
        # qo'shiladi va ayni shularning ro'yxati `batch_items`da saqlanadi.
        # Shu bilan `results[i]` ↔ `batch_items[i]` aniq 1:1 mos keladi.
        # (Oldin `results[i]` to'g'ridan-to'g'ri `items[i]`ga map qilinardi —
        # agar bironta item'da JPEG bo'lmasa, faces_batch qisqarib indekslar
        # siljirdi va ack/nack NOTO'G'RI yuzga tegardi.)
        faces_batch = []
        batch_items = []
        for item in items:
            jpeg_bytes = self.local_queue.get_jpeg(item)
            if not jpeg_bytes:
                # JPEG topilmadi (disk xatosi) — item PENDING qoladi
                # (batch'ga qo'shilmaydi, mark_sent qilinmaydi) → yo'qolmaydi.
                self.logger.warning(
                    "Navbat item'ida JPEG topilmadi, pending qoldirildi: %s",
                    item.uuid,
                )
                continue
            # Offline natijani metadata ga qo'shish
            meta = item.metadata.copy()
            if item.offline_result:
                meta["offline_result"] = item.offline_result

            faces_batch.append((jpeg_bytes, meta))
            batch_items.append(item)
            self.local_queue.mark_sent(item.id)

        if not faces_batch:
            return 0

        try:
            # Markazga yuborish
            results = await self.api_client.upload_faces(faces_batch)

            # Natijalar faces_batch bilan 1:1 — batch_items bilan juftlaymiz.
            # strict=False ataylab: server kam natija qaytarsa, qolgani
            # quyida alohida nack qilinadi (len tekshiruvi).
            for item, result in zip(batch_items, results, strict=False):
                if result.success:
                    self.local_queue.ack(item.id)
                    sent_count += 1
                else:
                    self.local_queue.nack(item.id)
                    self.logger.warning(f"Yuborish muvaffaqiyatsiz: {item.uuid}")

            # Agar server kutilganidan kam natija qaytarsa, qolgan
            # (mark_sent qilingan) item'lar SENT holatda osilib qolmasin —
            # ularni PENDING'ga qaytaramiz (keyingi sikl retry qiladi).
            if len(results) < len(batch_items):
                for item in batch_items[len(results):]:
                    self.local_queue.nack(item.id)
                    self.logger.warning(
                        "Server natija qaytarmadi, pending'ga qaytarildi: %s",
                        item.uuid,
                    )

        except Exception as e:
            self.logger.error(f"Batch yuborish xatosi: {e}")
            # Faqat batch'dagi (mark_sent qilingan) item'larni nack qilamiz
            for item in batch_items:
                self.local_queue.nack(item.id)

        return sent_count

    def _update_mode(self) -> None:
        """Joriy rejimni yangilash (tarmoq holatiga qarab)."""
        if self.net_monitor.is_online:
            self.mode = SyncMode.ONLINE
        else:
            self.mode = SyncMode.OFFLINE

    @property
    def is_online(self) -> bool:
        """Online rejimda mi."""
        return self.mode == SyncMode.ONLINE

    @property
    def queue_size(self) -> int:
        """Navbatdagi yuzlar soni."""
        return self.local_queue.pending_count
