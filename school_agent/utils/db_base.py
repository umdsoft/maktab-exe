"""
Database baza klassi - SQLite operatsiyalari uchun.

Bu modul barcha SQLite operatsiyalarini markazlashtiradi:
- Ulanish boshqaruvi
- Tranzaksiya boshqaruvi
- CRUD operatsiyalari
- Xatolik boshqaruvi

DRY va SOLID tamoyillariga mos.

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 2.0.0
"""

import re
import sqlite3
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple, TypeVar, Generic
from contextlib import contextmanager
from dataclasses import dataclass

from utils.logger import get_logger
from utils.decorators import OperationResult
from utils.file_manager import get_file_manager

T = TypeVar('T')

# Xavfsiz SQL identifikator (jadval/ustun nomi) namunasi.
# Faqat harf, raqam va pastki chiziq - SQL injection himoyasi.
_IDENTIFIER_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def _safe_identifier(name: str) -> str:
    """
    SQL identifikatorni (jadval/ustun nomi) validatsiya qilish.

    Parametrlanmaydigan joylar (jadval/ustun nomlari) uchun
    SQL injection himoyasi. Faqat ichki konstantalar uchun.

    Args:
        name: Tekshiriladigan identifikator

    Returns:
        str: Xavfsiz identifikator

    Raises:
        ValueError: Identifikator xavfsiz bo'lmasa
    """
    if not isinstance(name, str) or not _IDENTIFIER_RE.match(name):
        raise ValueError(f"Xavfsiz bo'lmagan SQL identifikator: {name!r}")
    return name


@dataclass
class QueryResult:
    """SQL so'rov natijasi."""
    success: bool
    rows: List[Tuple] = None
    row_count: int = 0
    last_id: Optional[int] = None
    error: Optional[str] = None

    def __bool__(self) -> bool:
        return self.success

    @classmethod
    def ok(
        cls,
        rows: List[Tuple] = None,
        row_count: int = 0,
        last_id: int = None
    ) -> 'QueryResult':
        return cls(
            success=True,
            rows=rows or [],
            row_count=row_count,
            last_id=last_id
        )

    @classmethod
    def fail(cls, error: str) -> 'QueryResult':
        return cls(success=False, error=error)


class BaseRepository(ABC):
    """
    SQLite repository baza klassi.

    Barcha database operatsiyalari uchun umumiy funksionallik.
    Meros oluvchi klasslar faqat o'ziga xos logikani implement qiladi.

    Attributes:
        db_path: Database fayli yo'li
        _conn: SQLite ulanishi

    Example:
        class UserRepository(BaseRepository):
            def _create_tables(self):
                self.execute('''
                    CREATE TABLE IF NOT EXISTS users (
                        id INTEGER PRIMARY KEY,
                        name TEXT NOT NULL
                    )
                ''')

            def add_user(self, name: str) -> int:
                result = self.execute(
                    "INSERT INTO users (name) VALUES (?)",
                    (name,)
                )
                return result.last_id
    """

    def __init__(self, db_path: str):
        """
        Repository yaratish.

        Args:
            db_path: Database fayli yo'li
        """
        self.db_path = Path(db_path)
        self._conn: Optional[sqlite3.Connection] = None
        self.logger = get_logger(self.__class__.__name__)

        # Papkani yaratish va jadvallarni yaratish
        self._initialize()

    def _initialize(self) -> None:
        """Database va jadvallarni yaratish."""
        fm = get_file_manager()
        fm.ensure_parent_dir(self.db_path)

        # Vaqtinchalik ulanish orqali jadvallar yaratish
        with self.connection() as conn:
            self._create_tables()
            self.logger.info(f"Database tayyor: {self.db_path}")

    @abstractmethod
    def _create_tables(self) -> None:
        """
        Jadvallarni yaratish.

        Meros oluvchi klass implement qilishi kerak.
        """
        pass

    # SQLite ishlash optimizatsiyasi (PRAGMA).
    # WAL: bir vaqtda o'qish/yozish bloklanmaydi (kameralar parallel).
    # NORMAL: fsync kamaytirish - WAL bilan xavfsiz, sezilarli tezroq.
    # cache_size manfiy = KB (kuchsiz 4GB RAM HW uchun 16 MB sahifa keshi).
    # mmap_size: fayl xotiraga map qilinadi - o'qish tez (4GB RAM uchun 64 MB).
    # wal_autocheckpoint: WAL fayl o'sib ketmasligi uchun.
    # busy_timeout: lock kutish (kameralar to'qnashganda).
    _PRAGMAS = (
        "PRAGMA journal_mode=WAL",
        "PRAGMA synchronous=NORMAL",
        "PRAGMA cache_size=-16384",       # 16 MB (oldin 64 MB)
        "PRAGMA temp_store=MEMORY",
        "PRAGMA mmap_size=67108864",      # 64 MB (oldin 256 MB)
        "PRAGMA wal_autocheckpoint=1000", # 1000 sahifa = ~4 MB
        "PRAGMA busy_timeout=5000",
        "PRAGMA foreign_keys=ON",
    )

    def _apply_pragmas(self, conn: sqlite3.Connection) -> None:
        """Ulanishga ishlash optimizatsiyasi PRAGMA'larini qo'llash."""
        cursor = conn.cursor()
        for pragma in self._PRAGMAS:
            try:
                cursor.execute(pragma)
            except sqlite3.Error as e:
                self.logger.debug(f"PRAGMA o'rnatilmadi ({pragma}): {e}")
        cursor.close()

    def open(self) -> None:
        """Database ulanishini ochish (optimizatsiya bilan)."""
        if self._conn is None:
            self._conn = sqlite3.connect(
                str(self.db_path),
                check_same_thread=False
            )
            self._conn.row_factory = sqlite3.Row
            self._apply_pragmas(self._conn)

    def close(self) -> None:
        """Database ulanishini yopish."""
        if self._conn:
            self._conn.close()
            self._conn = None

    @contextmanager
    def connection(self):
        """
        Context manager - xavfsiz ulanish (optimizatsiya bilan).

        Example:
            with self.connection() as conn:
                cursor = conn.cursor()
                cursor.execute(sql)
        """
        conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False
        )
        conn.row_factory = sqlite3.Row
        self._apply_pragmas(conn)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def transaction(self):
        """
        Tranzaksiya context manager.

        Example:
            with self.transaction():
                self.execute("INSERT ...")
                self.execute("UPDATE ...")
        """
        self.open()
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def execute(
        self,
        sql: str,
        params: Tuple = (),
        commit: bool = True
    ) -> QueryResult:
        """
        SQL so'rovni bajarish.

        Args:
            sql: SQL so'rov
            params: Parametrlar
            commit: Avtomatik commit

        Returns:
            QueryResult: So'rov natijasi
        """
        try:
            self.open()
            cursor = self._conn.cursor()
            cursor.execute(sql, params)

            if commit:
                self._conn.commit()

            return QueryResult.ok(
                rows=cursor.fetchall(),
                row_count=cursor.rowcount,
                last_id=cursor.lastrowid
            )

        except sqlite3.IntegrityError as e:
            self.logger.warning(f"Integrity xatosi: {e}")
            return QueryResult.fail(f"Integrity xatosi: {e}")

        except Exception as e:
            self.logger.error(f"SQL xatosi: {e}")
            return QueryResult.fail(f"SQL xatosi: {e}")

    def execute_many(
        self,
        sql: str,
        params_list: List[Tuple],
        commit: bool = True
    ) -> QueryResult:
        """
        Ko'p qatorli SQL so'rovni bajarish.

        Args:
            sql: SQL so'rov (parametrli)
            params_list: Parametrlar ro'yxati
            commit: Avtomatik commit

        Returns:
            QueryResult: So'rov natijasi
        """
        try:
            self.open()
            cursor = self._conn.cursor()
            cursor.executemany(sql, params_list)

            if commit:
                self._conn.commit()

            return QueryResult.ok(row_count=cursor.rowcount)

        except Exception as e:
            self.logger.error(f"SQL xatosi: {e}")
            return QueryResult.fail(f"SQL xatosi: {e}")

    def fetch_one(
        self,
        sql: str,
        params: Tuple = ()
    ) -> Optional[sqlite3.Row]:
        """
        Bitta qator olish.

        Args:
            sql: SELECT so'rov
            params: Parametrlar

        Returns:
            Row yoki None
        """
        result = self.execute(sql, params, commit=False)
        if result and result.rows:
            return result.rows[0]
        return None

    def fetch_all(
        self,
        sql: str,
        params: Tuple = ()
    ) -> List[sqlite3.Row]:
        """
        Barcha qatorlarni olish.

        Args:
            sql: SELECT so'rov
            params: Parametrlar

        Returns:
            List[Row]
        """
        result = self.execute(sql, params, commit=False)
        return result.rows if result else []

    def count(self, table: str, where: str = "", params: Tuple = ()) -> int:
        """
        Qatorlar sonini olish.

        Args:
            table: Jadval nomi
            where: WHERE sharti (optional)
            params: Parametrlar

        Returns:
            int: Qatorlar soni
        """
        table = _safe_identifier(table)
        sql = f"SELECT COUNT(*) FROM {table}"
        if where:
            sql += f" WHERE {where}"

        result = self.execute(sql, params, commit=False)
        if result and result.rows:
            return result.rows[0][0]
        return 0

    def exists(self, table: str, where: str, params: Tuple = ()) -> bool:
        """
        Qator mavjudligini tekshirish.

        Args:
            table: Jadval nomi
            where: WHERE sharti
            params: Parametrlar

        Returns:
            bool: Mavjud
        """
        return self.count(table, where, params) > 0

    def insert(
        self,
        table: str,
        data: Dict[str, Any]
    ) -> QueryResult:
        """
        Yangi qator qo'shish.

        Args:
            table: Jadval nomi
            data: {column: value} dict

        Returns:
            QueryResult
        """
        table = _safe_identifier(table)
        columns = ', '.join(_safe_identifier(k) for k in data.keys())
        placeholders = ', '.join(['?'] * len(data))
        sql = f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"

        return self.execute(sql, tuple(data.values()))

    def update(
        self,
        table: str,
        data: Dict[str, Any],
        where: str,
        params: Tuple = ()
    ) -> QueryResult:
        """
        Qatorlarni yangilash.

        Args:
            table: Jadval nomi
            data: {column: value} dict
            where: WHERE sharti
            params: WHERE parametrlari

        Returns:
            QueryResult
        """
        table = _safe_identifier(table)
        set_clause = ', '.join([f"{_safe_identifier(k)} = ?" for k in data.keys()])
        sql = f"UPDATE {table} SET {set_clause} WHERE {where}"

        return self.execute(sql, tuple(data.values()) + params)

    def delete(
        self,
        table: str,
        where: str,
        params: Tuple = ()
    ) -> QueryResult:
        """
        Qatorlarni o'chirish.

        Args:
            table: Jadval nomi
            where: WHERE sharti
            params: Parametrlar

        Returns:
            QueryResult
        """
        table = _safe_identifier(table)
        sql = f"DELETE FROM {table} WHERE {where}"
        return self.execute(sql, params)

    def vacuum(self) -> None:
        """Database hajmini optimallashtirish."""
        try:
            self.open()
            self._conn.execute("VACUUM")
            self.logger.debug("VACUUM bajarildi")
        except Exception as e:
            self.logger.error(f"VACUUM xatosi: {e}")

    @property
    def size_mb(self) -> float:
        """Database fayl hajmi (MB)."""
        if self.db_path.exists():
            return self.db_path.stat().st_size / (1024 * 1024)
        return 0.0


class CRUDMixin(Generic[T]):
    """
    Generic CRUD operatsiyalari mixin.

    Repository'ga standart CRUD metodlarni qo'shadi.

    Example:
        class UserRepository(BaseRepository, CRUDMixin[User]):
            _table = "users"
            _model = User

            def _row_to_model(self, row) -> User:
                return User(**dict(row))
    """

    _table: str = ""
    _model: type = None

    @abstractmethod
    def _row_to_model(self, row: sqlite3.Row) -> T:
        """Row'ni model'ga aylantirish."""
        pass

    def get_by_id(self, id: int) -> Optional[T]:
        """ID bo'yicha olish."""
        row = self.fetch_one(
            f"SELECT * FROM {self._table} WHERE id = ?",
            (id,)
        )
        return self._row_to_model(row) if row else None

    def get_all(self, limit: int = 100, offset: int = 0) -> List[T]:
        """Barcha qatorlarni olish."""
        rows = self.fetch_all(
            f"SELECT * FROM {self._table} LIMIT ? OFFSET ?",
            (limit, offset)
        )
        return [self._row_to_model(row) for row in rows]

    def delete_by_id(self, id: int) -> bool:
        """ID bo'yicha o'chirish."""
        result = self.delete(self._table, "id = ?", (id,))
        return result.success and result.row_count > 0
