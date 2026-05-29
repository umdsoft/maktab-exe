"""
Lokal vektor bazasi - shifrlangan shaxslar bazasi.

Bu modul quyidagi vazifalarni bajaradi:
- Maktab shaxslarining SFace vektorlarini saqlash
- AES shifrlash bilan himoyalash
- Markazdan sinxronlash (GET /api/v1/sync/persons/{school_code})
- Har 6 soatda yoki markazdan signal kelganda yangilash

Maxfiylik:
- Faqat o'sha maktab shaxslari saqlanadi
- Vektorlar AES-256 bilan shifrlangan
- Shaxsiy ma'lumot (ism, rasm) saqlanmaydi - faqat ID va vektor

Saqlash formati: SQLite (shifrlangan)

DRY: BaseRepository orqali SQLite operatsiyalari
SOLID: Single Responsibility - faqat vektor saqlash

Example:
    db = LocalDatabase("local_vectors.db")

    # Markazdan sinxronlash
    await db.sync_from_server(api_client)

    # Vektorlarni olish
    vectors = db.get_all_embeddings()
    for person_id, embedding in vectors:
        print(f"{person_id}: {embedding.shape}")

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 2.0.0
"""

import threading
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np

from utils.crypto import CryptoManager
from utils.db_base import BaseRepository


@dataclass
class PersonVector:
    """
    Shaxs vektor ma'lumotlari.

    Attributes:
        person_id: Shaxs identifikatori (markazdan)
        embedding: 128 o'lchamli SFace vektor
        updated_at: Oxirgi yangilanish vaqti
    """
    person_id: str
    embedding: np.ndarray
    updated_at: datetime


class LocalDatabase(BaseRepository):
    """
    Shifrlangan lokal vektor bazasi.

    Maktab shaxslarining SFace embeddinglarini shifrlangan
    SQLite bazasida saqlaydi. Offline tanish uchun ishlatiladi.

    BaseRepository'dan meros oladi - CRUD operatsiyalari tayyor.

    Attributes:
        db_path: Baza fayli yo'li (BaseRepository'dan)
        _crypto: Shifrlash menejeri
        _last_sync: Oxirgi sinxronlash vaqti

    Jadval strukturasi:
        persons:
            - person_id (TEXT PRIMARY KEY)
            - embedding (BLOB, shifrlangan)
            - updated_at (TEXT, ISO-8601)

        sync_state:
            - id (INTEGER PRIMARY KEY)
            - last_sync (TEXT, ISO-8601)

    Example:
        db = LocalDatabase("data/local_vectors.db")

        # Vektor qo'shish
        db.upsert(person_id="P001", embedding=vector)

        # Barcha vektorlarni olish
        vectors = db.get_all_embeddings()
    """

    # Jadval nomlari
    TABLE_PERSONS = "persons"
    TABLE_SYNC = "sync_state"

    # Sinxronlash intervali (sekundlarda)
    SYNC_INTERVAL = 6 * 60 * 60  # 6 soat

    # Cache memory cap — kuchsiz HW da OOM oldini olish.
    # 128-d float32 vektor = 512 bayt; 50 MB ≈ 100K shaxs.
    # Bundan oshsa cache o'chiriladi (har murojaatda decrypt).
    MAX_CACHE_BYTES = 50 * 1024 * 1024
    # Cache TTL — vaqt o'tib cache eskirgan deb hisoblanadi
    # (sync_from_server invalidatsiya o'tkazib yuborilgan bo'lsa, safety net).
    CACHE_TTL_SEC = 300  # 5 daqiqa

    def __init__(self, db_path: str = "data/local_vectors.db"):
        """
        Lokal bazani yaratish/ochish.

        Args:
            db_path: Baza fayli yo'li
        """
        self._crypto = CryptoManager()
        self._last_sync: datetime | None = None

        # In-memory embedding keshi (performance).
        # Har tanishda butun bazani deshifrlash o'rniga -
        # bir marta deshifrlab, L2-normalizatsiya qilingan
        # (N, 128) matritsa sifatida xotirada saqlanadi.
        self._cache_ids: list[str] = []
        self._cache_matrix: np.ndarray | None = None
        self._cache_dirty: bool = True
        self._cache_built_at: float = 0.0  # TTL uchun
        self._cache_lock = threading.RLock()
        # Background rebuild (B.C9) — cache invalidation'dan keyin
        # background thread rebuild qiladi; recognition davom etadi
        # (eski cache bilan) yoki online rejimga o'tadi.
        self._cache_rebuild_lock = threading.Lock()  # Bitta vaqtda 1 ta rebuild
        self._cache_rebuild_thread: threading.Thread | None = None

        # BaseRepository initsializatsiyasi
        super().__init__(db_path)

        # Oxirgi sinxronlash vaqtini yuklash
        self._load_sync_state()

    def trigger_background_rebuild(self) -> None:
        """
        Cache rebuild'ni background thread'da boshlash (B.C9).

        upsert/sync_from_server dan keyin chaqirilsa, recognition
        bloklanmaydi. Rebuild davomida eski cache ishlatiladi.
        """
        # Lock try-acquire — agar boshqa rebuild ishlayotgan bo'lsa, skip
        if not self._cache_rebuild_lock.acquire(blocking=False):
            return
        try:
            def _rebuild():
                try:
                    self.get_embedding_matrix()  # cache_dirty=True bo'lganligi uchun rebuild
                except Exception as e:
                    self.logger.error("Background cache rebuild xatosi: %s", e)
                finally:
                    self._cache_rebuild_lock.release()

            self._cache_rebuild_thread = threading.Thread(
                target=_rebuild, name="cache-rebuild", daemon=True
            )
            self._cache_rebuild_thread.start()
        except Exception:
            self._cache_rebuild_lock.release()
            raise

    def _create_tables(self) -> None:
        """Jadvallarni yaratish (BaseRepository abstract metodi)."""
        # Shaxslar jadvali
        self.execute("""
            CREATE TABLE IF NOT EXISTS persons (
                person_id TEXT PRIMARY KEY,
                embedding BLOB NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        # Sinxronlash holati jadvali
        self.execute("""
            CREATE TABLE IF NOT EXISTS sync_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                last_sync TEXT
            )
        """)

        # Default sync state
        self.execute("""
            INSERT OR IGNORE INTO sync_state (id, last_sync) VALUES (1, NULL)
        """)

    def _load_sync_state(self) -> None:
        """Oxirgi sinxronlash vaqtini yuklash."""
        row = self.fetch_one(
            "SELECT last_sync FROM sync_state WHERE id = 1"
        )
        if row and row['last_sync']:
            self._last_sync = datetime.fromisoformat(row['last_sync'])

    def _save_sync_state(self) -> None:
        """Sinxronlash vaqtini saqlash."""
        self._last_sync = datetime.now(UTC)
        self.update(
            self.TABLE_SYNC,
            {'last_sync': self._last_sync.isoformat()},
            "id = ?",
            (1,)
        )

    # =====================================================
    # Shifrlash metodlari
    # =====================================================

    def _encrypt_embedding(self, embedding: np.ndarray) -> bytes:
        """
        Vektorni shifrlash.

        Args:
            embedding: Numpy vektor

        Returns:
            bytes: Shifrlangan ma'lumot
        """
        raw_data = embedding.astype(np.float32).tobytes()
        return self._crypto.encrypt(raw_data)

    def _decrypt_embedding(self, encrypted: bytes) -> np.ndarray:
        """
        Shifrlangan vektorni ochish.

        Args:
            encrypted: Shifrlangan ma'lumot

        Returns:
            np.ndarray: Original vektor
        """
        raw_data = self._crypto.decrypt(encrypted)
        return np.frombuffer(raw_data, dtype=np.float32)

    # =====================================================
    # Embedding keshi (performance)
    # =====================================================

    def _invalidate_cache(self, background_rebuild: bool = False) -> None:
        """
        Keshni eskirgan deb belgilash.

        Args:
            background_rebuild: True bo'lsa, background thread'da rebuild
                trigger qilinadi — recognition bloklanmaydi (B.C9).
                Default False (backward compat); sync_from_server ham
                bulk update'dan keyin explicit chaqiriladi.
        """
        with self._cache_lock:
            self._cache_dirty = True
        if background_rebuild:
            try:
                self.trigger_background_rebuild()
            except Exception:
                pass  # Background rebuild fail bo'lsa, sync rebuild ishlaydi

    def get_embedding_matrix(self) -> tuple[list[str], np.ndarray]:
        """
        Barcha embeddinglarni L2-normalizatsiya qilingan matritsa sifatida olish.

        Bir marta deshifrlanadi va xotirada keshlanadi. Baza
        o'zgargandagina (upsert/delete/sync) qayta quriladi.
        Bu offline tanishni O(n) Python loop'dan vektorlashtirilgan
        matritsa amaliyotiga aylantiradi (10-100x tezroq).

        Returns:
            Tuple[List[str], np.ndarray]:
                - person_id'lar ro'yxati (N ta)
                - (N, 128) L2-normalizatsiya qilingan float32 matritsa
                  (bo'sh bo'lsa shakli (0, 0))
        """
        # TTL tekshiruvi — cache eskirgan bo'lsa qayta qurish
        import time as _t
        if (
            not self._cache_dirty
            and self._cache_matrix is not None
            and _t.time() - self._cache_built_at > self.CACHE_TTL_SEC
        ):
            self._cache_dirty = True

        # Tezkor lockless tekshiruv (mavjud cache yashash)
        # — boshqa threadlarni kutmaymiz read-only holatda.
        if not self._cache_dirty and self._cache_matrix is not None:
            return self._cache_ids, self._cache_matrix

        # Cache dirty — rebuild kerak. Lock ostida ikkilamchi tekshiruv.
        with self._cache_lock:
            # Double-checked: boshqa thread bizdan oldin yangiladi
            if not self._cache_dirty and self._cache_matrix is not None:
                return self._cache_ids, self._cache_matrix

            rows = self.fetch_all("SELECT person_id, embedding FROM persons")

        # Dekrip va matritsa qurish — LOCK SIZ (uzoq operatsiya)
        # Boshqa threadlar lock siz read qiladi (eski cache yoki dirty)
        ids: list[str] = []
        vectors: list[np.ndarray] = []
        for row in rows:
            try:
                vec = self._decrypt_embedding(row['embedding'])
                ids.append(row['person_id'])
                vectors.append(vec)
            except Exception as e:
                self.logger.error(
                    f"Vektor dekodlashda xato ({row['person_id']}): {e}"
                )

        if vectors:
            matrix = np.vstack(vectors).astype(np.float32)
            # Qatorlarni L2-normalizatsiya qilish (bir marta).
            # Shundan keyin kosinus o'xshashlik = oddiy skalyar ko'paytma.
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            norms[norms < 1e-10] = 1.0
            matrix = matrix / norms
        else:
            matrix = np.empty((0, 0), dtype=np.float32)

        # Memory cap tekshiruvi — kuchsiz HW da OOM oldini olish.
        if matrix.nbytes > self.MAX_CACHE_BYTES:
            self.logger.warning(
                f"Vektor cache {matrix.nbytes / 1024 / 1024:.1f} MB "
                f"(limit {self.MAX_CACHE_BYTES / 1024 / 1024:.1f} MB) — "
                f"keshlash o'chirilmoqda, dekript on-demand"
            )
            with self._cache_lock:
                self._cache_ids = []
                self._cache_matrix = None
                self._cache_dirty = True
            return ids, matrix

        # Yangi cache ni atomically o'rnatish
        with self._cache_lock:
            self._cache_ids = ids
            self._cache_matrix = matrix
            self._cache_dirty = False
            self._cache_built_at = _t.time()
            return self._cache_ids, self._cache_matrix

    # =====================================================
    # CRUD operatsiyalari
    # =====================================================

    def upsert(self, person_id: str, embedding: np.ndarray) -> bool:
        """
        Shaxs vektorini qo'shish yoki yangilash.

        Args:
            person_id: Shaxs identifikatori
            embedding: 128 o'lchamli vektor

        Returns:
            bool: Muvaffaqiyatli saqlandi
        """
        encrypted = self._encrypt_embedding(embedding)
        updated_at = datetime.now(UTC).isoformat()

        result = self.execute(
            """
            INSERT OR REPLACE INTO persons (person_id, embedding, updated_at)
            VALUES (?, ?, ?)
            """,
            (person_id, encrypted, updated_at)
        )

        if result.success:
            self._invalidate_cache()
        return result.success

    def delete_person(self, person_id: str) -> bool:
        """
        Shaxs vektorini o'chirish.

        Args:
            person_id: Shaxs identifikatori

        Returns:
            bool: Muvaffaqiyatli o'chirildi
        """
        result = self.delete(
            self.TABLE_PERSONS,
            "person_id = ?",
            (person_id,)
        )
        deleted = result.success and result.row_count > 0
        if deleted:
            self._invalidate_cache()
        return deleted

    def get_embedding(self, person_id: str) -> np.ndarray | None:
        """
        Shaxs vektorini olish.

        Args:
            person_id: Shaxs identifikatori

        Returns:
            np.ndarray yoki None: 128 o'lchamli vektor
        """
        row = self.fetch_one(
            "SELECT embedding FROM persons WHERE person_id = ?",
            (person_id,)
        )

        if row is None:
            return None

        return self._decrypt_embedding(row['embedding'])

    def get_all_embeddings(self) -> list[tuple[str, np.ndarray]]:
        """
        Barcha vektorlarni olish.

        Returns:
            List[Tuple[str, np.ndarray]]: (person_id, embedding) juftliklari
        """
        rows = self.fetch_all("SELECT person_id, embedding FROM persons")

        result = []
        for row in rows:
            try:
                person_id = row['person_id']
                embedding = self._decrypt_embedding(row['embedding'])
                result.append((person_id, embedding))
            except Exception as e:
                self.logger.error(f"Vektor dekodlashda xato ({row['person_id']}): {e}")

        return result

    def get_person(self, person_id: str) -> PersonVector | None:
        """
        Shaxs ma'lumotlarini olish.

        Args:
            person_id: Shaxs identifikatori

        Returns:
            PersonVector yoki None
        """
        row = self.fetch_one(
            "SELECT person_id, embedding, updated_at FROM persons WHERE person_id = ?",
            (person_id,)
        )

        if row is None:
            return None

        return PersonVector(
            person_id=row['person_id'],
            embedding=self._decrypt_embedding(row['embedding']),
            updated_at=datetime.fromisoformat(row['updated_at'])
        )

    def get_count(self) -> int:
        """
        Bazadagi shaxslar sonini olish.

        Returns:
            int: Shaxslar soni
        """
        return self.count(self.TABLE_PERSONS)

    # =====================================================
    # Sinxronlash
    # =====================================================

    async def sync_from_server(self, api_client) -> bool:
        """
        Markazdan vektorlarni sinxronlash.

        GET /api/v1/sync/persons/{school_code} orqali
        yangi/o'zgargan vektorlarni yuklab oladi.

        Args:
            api_client: API klienti

        Returns:
            bool: Sinxronlash muvaffaqiyatli
        """
        try:
            self.logger.info("Markazdan sinxronlash boshlandi...")

            # API dan vektorlarni olish
            persons_data = await api_client.get_persons_vectors()

            if persons_data is None:
                self.logger.warning("Serverdan ma'lumot olinmadi")
                return False

            # Statistika
            updated = 0
            deleted = 0

            # Tranzaksiya ichida bajarish
            with self.transaction():
                # Yangi/yangilangan shaxslar
                for person in persons_data.get("persons", []):
                    person_id = person.get("person_id")
                    embedding_data = person.get("embedding")

                    if person_id and embedding_data:
                        embedding = np.array(embedding_data, dtype=np.float32)
                        if self.upsert(person_id, embedding):
                            updated += 1

                # O'chirilgan shaxslar
                for person_id in persons_data.get("deleted_ids", []):
                    if self.delete_person(person_id):
                        deleted += 1

            # Sinxronlash vaqtini saqlash
            self._save_sync_state()

            # B.C9: bulk update'dan keyin background cache rebuild
            # — recognition bloklanmaydi, eski cache bilan davom etadi
            if updated > 0 or deleted > 0:
                self._invalidate_cache(background_rebuild=True)

            self.logger.info(
                "Sinxronlash tugadi: %d yangilandi, %d o'chirildi",
                updated, deleted
            )
            return True

        except Exception as e:
            self.logger.error(f"Sinxronlash xatosi: {e}")
            return False

    def needs_sync(self) -> bool:
        """
        Sinxronlash kerakligini tekshirish.

        SYNC_INTERVAL o'tgan bo'lsa True qaytaradi.

        Returns:
            bool: Sinxronlash kerak
        """
        if self._last_sync is None:
            return True

        elapsed = (datetime.now(UTC) - self._last_sync).total_seconds()
        return elapsed >= self.SYNC_INTERVAL

    # =====================================================
    # Properties
    # =====================================================

    @property
    def last_sync(self) -> datetime | None:
        """Oxirgi sinxronlash vaqti."""
        return self._last_sync

    @property
    def person_count(self) -> int:
        """Bazadagi shaxslar soni (alias)."""
        return self.get_count()
