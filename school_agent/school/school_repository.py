"""
Maktab tuzilmasi repozitoriysi - sinfxona, kamera, o'quvchi.

Ierarxik model:
    Sinfxona (classroom)
      ├── Kameralar (cameras)      - RTSP manzillar
      └── O'quvchilar (students)   - offline tanish uchun

BaseRepository'dan meros oladi (DRY) - SQLite operatsiyalari,
WAL optimizatsiya va SQL injection himoyasi tayyor.

Foreign key CASCADE: sinfxona o'chirilsa, uning kamera va
o'quvchilari ham avtomatik o'chiriladi.

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

from datetime import datetime, timezone, date as _date
from typing import List, Optional, Dict, Any
from dataclasses import dataclass, asdict

from utils.db_base import BaseRepository

# Davomat holatlari
ATTENDANCE_PRESENT = "present"
ATTENDANCE_ABSENT = "absent"
ATTENDANCE_NONE = "none"

# Hafta kunlari (O'zbekiston maktabi: Dushanba..Shanba)
WEEKDAYS = {
    1: "Dushanba", 2: "Seshanba", 3: "Chorshanba",
    4: "Payshanba", 5: "Juma", 6: "Shanba",
}


def _now() -> str:
    """Joriy UTC vaqt (ISO-8601)."""
    return datetime.now(timezone.utc).isoformat()


def _today() -> str:
    """Joriy sana (YYYY-MM-DD)."""
    return _date.today().isoformat()


@dataclass
class Classroom:
    """Sinfxona."""
    id: int
    name: str
    floor: int
    capacity: int
    created_at: str
    camera_count: int = 0
    student_count: int = 0
    teacher_id: Optional[int] = None    # sinf rahbari (o'qituvchi)
    teacher_name: str = ""              # JOIN orqali (ko'rsatish uchun)
    schedule_from: str = ""            # dars jadvali amal muddati (boshi)
    schedule_to: str = ""              # dars jadvali amal muddati (oxiri)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Lesson:
    """Sinf dars jadvalidagi bitta dars (haftalik)."""
    id: int
    classroom_id: int
    weekday: int                       # 1=Dushanba .. 6=Shanba
    period: int                        # dars raqami (1..N)
    start_time: str                    # HH:MM
    end_time: str                      # HH:MM
    subject: str = ""                  # fan (ixtiyoriy)
    teacher_id: Optional[int] = None   # fan o'qituvchisi (yumshoq bog'lanish)
    teacher_name: str = ""             # JOIN orqali (ko'rsatish uchun)

    @property
    def weekday_name(self) -> str:
        return WEEKDAYS.get(self.weekday, "?")

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["weekday_name"] = self.weekday_name
        return d


@dataclass
class Camera:
    """Sinfxonaga bog'langan kamera."""
    id: int
    classroom_id: int
    name: str
    rtsp: str
    created_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Mahalla:
    """Tumanga tegishli mahalla."""
    id: int
    district: str
    name: str
    created_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Student:
    """Sinfxonaga bog'langan o'quvchi."""
    id: int
    classroom_id: int
    student_code: str
    full_name: str
    has_photo: bool
    has_vector: bool
    updated_at: str
    phone: str = ""                     # ixtiyoriy telefon raqam
    mahalla: str = ""                   # ixtiyoriy mahalla nomi
    gender: str = ""                    # 'male' | 'female' | ''
    birth_date: str = ""               # ixtiyoriy tug'ilgan sana (YYYY-MM-DD)
    attendance: str = ATTENDANCE_NONE  # bugungi davomat holati

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Teacher:
    """Maktab o'qituvchisi (sinf rahbari bo'lishi mumkin)."""
    id: int
    full_name: str
    subject: str = ""                  # fan (ixtiyoriy)
    phone: str = ""
    mahalla: str = ""
    gender: str = ""                   # 'male' | 'female' | ''
    birth_date: str = ""               # YYYY-MM-DD (ixtiyoriy)
    has_photo: bool = False
    has_vector: bool = False
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class SchoolRepository(BaseRepository):
    """
    Maktab tuzilmasi - sinfxona/kamera/o'quvchi CRUD.

    Example:
        repo = SchoolRepository("data/school.db")

        room_id = repo.add_classroom("7-A", floor=2, capacity=30)
        repo.add_camera(room_id, "Old kamera", "rtsp://...")
        repo.add_student(room_id, "STU001", "Aliyev Ali")

        rooms = repo.list_classrooms()  # sanoqlar bilan
        detail = repo.get_classroom(room_id)
    """

    def _create_tables(self) -> None:
        """Jadvallarni yaratish (FK CASCADE bilan)."""
        self.execute("""
            CREATE TABLE IF NOT EXISTS classrooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                floor INTEGER NOT NULL DEFAULT 1,
                capacity INTEGER NOT NULL DEFAULT 30,
                created_at TEXT NOT NULL
            )
        """)
        self.execute("""
            CREATE TABLE IF NOT EXISTS cameras (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                classroom_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                rtsp TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (classroom_id)
                    REFERENCES classrooms(id) ON DELETE CASCADE
            )
        """)
        self.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                classroom_id INTEGER NOT NULL,
                student_code TEXT NOT NULL,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL DEFAULT '',
                has_photo INTEGER NOT NULL DEFAULT 0,
                has_vector INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (classroom_id)
                    REFERENCES classrooms(id) ON DELETE CASCADE
            )
        """)
        self._migrate_add_column("students", "phone", "TEXT NOT NULL DEFAULT ''")
        self._migrate_add_column("students", "mahalla", "TEXT NOT NULL DEFAULT ''")
        self._migrate_add_column("students", "gender", "TEXT NOT NULL DEFAULT ''")
        self._migrate_add_column("students", "birth_date", "TEXT NOT NULL DEFAULT ''")
        # Sinf rahbari (o'qituvchiga yumshoq bog'lanish)
        self._migrate_add_column("classrooms", "teacher_id", "INTEGER")
        # Dars jadvali amal qilish muddati (3-6 oyda yangilanadi)
        self._migrate_add_column(
            "classrooms", "schedule_from", "TEXT NOT NULL DEFAULT ''")
        self._migrate_add_column(
            "classrooms", "schedule_to", "TEXT NOT NULL DEFAULT ''")
        self.execute("""
            CREATE TABLE IF NOT EXISTS lessons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                classroom_id INTEGER NOT NULL,
                weekday INTEGER NOT NULL,
                period INTEGER NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                subject TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (classroom_id)
                    REFERENCES classrooms(id) ON DELETE CASCADE
            )
        """)
        self._migrate_add_column("lessons", "teacher_id", "INTEGER")
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_les_room "
            "ON lessons(classroom_id, weekday, period)"
        )
        self.execute("""
            CREATE TABLE IF NOT EXISTS teachers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                subject TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                mahalla TEXT NOT NULL DEFAULT '',
                gender TEXT NOT NULL DEFAULT '',
                birth_date TEXT NOT NULL DEFAULT '',
                has_photo INTEGER NOT NULL DEFAULT 0,
                has_vector INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        self.execute("""
            CREATE TABLE IF NOT EXISTS mahallas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                district TEXT NOT NULL,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (district, name)
            )
        """)
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_mah_district ON mahallas(district)"
        )
        self.execute("""
            CREATE TABLE IF NOT EXISTS school_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        self.execute("""
            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                status TEXT NOT NULL,
                marked_at TEXT NOT NULL,
                UNIQUE (student_id, day),
                FOREIGN KEY (student_id)
                    REFERENCES students(id) ON DELETE CASCADE
            )
        """)
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_att_day ON attendance(day)"
        )
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_cam_room ON cameras(classroom_id)"
        )
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_stu_room ON students(classroom_id)"
        )

    def _migrate_add_column(
        self,
        table: str,
        column: str,
        decl: str
    ) -> None:
        """
        Mavjud jadvalga ustun qo'shish (agar yo'q bo'lsa).

        Eski bazalarni yangi sxemaga moslashtirish uchun -
        ma'lumotlar yo'qolmaydi.

        Args:
            table: Jadval nomi
            column: Ustun nomi
            decl: Ustun ta'rifi (masalan: "TEXT NOT NULL DEFAULT ''")
        """
        rows = self.fetch_all(f"PRAGMA table_info({table})")
        existing = {r["name"] for r in rows}
        if column not in existing:
            self.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
            self.logger.info(f"Migratsiya: {table}.{column} qo'shildi")

    # =====================================================
    # Maktab sozlamalari (key-value)
    # =====================================================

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
            "cameras": row["cameras"] or 0,
            "students": row["students"] or 0,
            "teachers": row["teachers"] or 0,
            "students_with_vector": row["with_vector"] or 0,
            "students_with_photo": row["with_photo"] or 0,
            "present_today": row["present_today"] or 0,
        }

    # =====================================================
    # Davomat (Attendance)
    # =====================================================

    def set_attendance(
        self,
        student_id: int,
        status: str,
        day: Optional[str] = None
    ) -> bool:
        """
        O'quvchi davomatini belgilash (upsert, kun bo'yicha).

        Args:
            student_id: O'quvchi ID'si
            status: 'present' | 'absent' | 'none'
            day: Sana (YYYY-MM-DD), None = bugun

        Returns:
            bool: Muvaffaqiyatli
        """
        if status not in (ATTENDANCE_PRESENT, ATTENDANCE_ABSENT, ATTENDANCE_NONE):
            return False

        day = day or _today()

        # 'none' - yozuvni o'chirish (belgilanmagan holat)
        if status == ATTENDANCE_NONE:
            self.delete(
                "attendance", "student_id = ? AND day = ?", (student_id, day)
            )
            return True

        result = self.execute(
            """
            INSERT INTO attendance (student_id, day, status, marked_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(student_id, day)
            DO UPDATE SET status = excluded.status, marked_at = excluded.marked_at
            """,
            (student_id, day, status, _now())
        )
        return result.success

    def get_student_attendance(
        self,
        student_id: int,
        limit: int = 30
    ) -> List[Dict[str, str]]:
        """
        O'quvchining davomat tarixi (oxirgi N kun).

        Args:
            student_id: O'quvchi ID'si
            limit: Maksimal yozuvlar soni

        Returns:
            List[Dict]: [{day, status, marked_at}, ...] - yangi -> eski
        """
        rows = self.fetch_all(
            """
            SELECT day, status, marked_at
            FROM attendance
            WHERE student_id = ?
            ORDER BY day DESC
            LIMIT ?
            """,
            (student_id, limit)
        )
        return [
            {"day": r["day"], "status": r["status"],
             "marked_at": r["marked_at"]}
            for r in rows
        ]

    def get_student_attendance_stats(
        self,
        student_id: int
    ) -> Dict[str, int]:
        """O'quvchi davomat statistikasi (jami keldi/kelmadi)."""
        row = self.fetch_one(
            """
            SELECT
                SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS present,
                SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS absent
            FROM attendance WHERE student_id = ?
            """,
            (ATTENDANCE_PRESENT, ATTENDANCE_ABSENT, student_id)
        )
        return {
            "present": (row["present"] or 0) if row else 0,
            "absent": (row["absent"] or 0) if row else 0,
        }

    def get_attendance_summary(
        self,
        classroom_id: int,
        day: Optional[str] = None
    ) -> Dict[str, int]:
        """
        Sinfxona uchun kunlik davomat xulosasi.

        Returns:
            Dict: {present, absent, unmarked, total}
        """
        day = day or _today()
        total = self.count("students", "classroom_id = ?", (classroom_id,))

        row = self.fetch_one(
            """
            SELECT
                SUM(CASE WHEN a.status = ? THEN 1 ELSE 0 END) AS present,
                SUM(CASE WHEN a.status = ? THEN 1 ELSE 0 END) AS absent
            FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE s.classroom_id = ? AND a.day = ?
            """,
            (ATTENDANCE_PRESENT, ATTENDANCE_ABSENT, classroom_id, day)
        )
        present = (row["present"] or 0) if row else 0
        absent = (row["absent"] or 0) if row else 0
        return {
            "present": present,
            "absent": absent,
            "unmarked": max(total - present - absent, 0),
            "total": total,
        }

    # =====================================================
    # Sinfxona (Classroom)
    # =====================================================

    @staticmethod
    def _opt_teacher(teacher_id: Optional[int]) -> Optional[int]:
        """teacher_id ni xavfsiz int yoki None ga keltirish."""
        try:
            return int(teacher_id) if teacher_id not in (None, "", 0, "0") else None
        except (TypeError, ValueError):
            return None

    def add_classroom(
        self,
        name: str,
        floor: int = 1,
        capacity: int = 30,
        teacher_id: Optional[int] = None
    ) -> int:
        """
        Yangi sinfxona qo'shish.

        Returns:
            int: Yangi sinfxona ID'si (-1 agar xato)
        """
        result = self.insert("classrooms", {
            "name": name.strip(),
            "floor": int(floor),
            "capacity": int(capacity),
            "teacher_id": self._opt_teacher(teacher_id),
            "created_at": _now(),
        })
        return result.last_id if result.success else -1

    def update_classroom(
        self,
        classroom_id: int,
        name: str,
        floor: int,
        capacity: int,
        teacher_id: Optional[int] = None
    ) -> bool:
        """Sinfxonani yangilash (sinf rahbari bilan)."""
        result = self.update(
            "classrooms",
            {
                "name": name.strip(),
                "floor": int(floor),
                "capacity": int(capacity),
                "teacher_id": self._opt_teacher(teacher_id),
            },
            "id = ?",
            (classroom_id,)
        )
        return result.success and result.row_count > 0

    def delete_classroom(self, classroom_id: int) -> bool:
        """
        Sinfxonani o'chirish.

        FK CASCADE tufayli kamera va o'quvchilar ham o'chiriladi.
        """
        result = self.delete("classrooms", "id = ?", (classroom_id,))
        return result.success and result.row_count > 0

    def list_classrooms(self) -> List[Classroom]:
        """
        Barcha sinfxonalar (kamera/o'quvchi sanoqlari bilan).

        Kartochka ko'rinishi uchun bitta so'rovda agregat.
        """
        rows = self.fetch_all("""
            SELECT
                c.id, c.name, c.floor, c.capacity, c.created_at,
                c.teacher_id,
                c.schedule_from, c.schedule_to,
                t.full_name AS teacher_name,
                (SELECT COUNT(*) FROM cameras  WHERE classroom_id = c.id) AS cam_cnt,
                (SELECT COUNT(*) FROM students WHERE classroom_id = c.id) AS stu_cnt
            FROM classrooms c
            LEFT JOIN teachers t ON t.id = c.teacher_id
            ORDER BY c.floor ASC, c.name ASC
        """)
        return [self._row_to_classroom(r) for r in rows]

    def get_classroom(self, classroom_id: int) -> Optional[Classroom]:
        """Bitta sinfxonani olish (sanoqlar + sinf rahbari bilan)."""
        r = self.fetch_one("""
            SELECT
                c.id, c.name, c.floor, c.capacity, c.created_at,
                c.teacher_id,
                c.schedule_from, c.schedule_to,
                t.full_name AS teacher_name,
                (SELECT COUNT(*) FROM cameras  WHERE classroom_id = c.id) AS cam_cnt,
                (SELECT COUNT(*) FROM students WHERE classroom_id = c.id) AS stu_cnt
            FROM classrooms c
            LEFT JOIN teachers t ON t.id = c.teacher_id
            WHERE c.id = ?
        """, (classroom_id,))

        return self._row_to_classroom(r) if r else None

    @staticmethod
    def _row_to_classroom(r) -> Classroom:
        """Row -> Classroom (sinf rahbari nomi bilan)."""
        keys = r.keys()
        return Classroom(
            id=r["id"], name=r["name"], floor=r["floor"],
            capacity=r["capacity"], created_at=r["created_at"],
            camera_count=r["cam_cnt"], student_count=r["stu_cnt"],
            teacher_id=r["teacher_id"] if "teacher_id" in keys else None,
            teacher_name=(r["teacher_name"]
                          if "teacher_name" in keys and r["teacher_name"]
                          else ""),
            schedule_from=(r["schedule_from"]
                           if "schedule_from" in keys and r["schedule_from"]
                           else ""),
            schedule_to=(r["schedule_to"]
                         if "schedule_to" in keys and r["schedule_to"]
                         else ""),
        )

    # =====================================================
    # Kamera (Camera)
    # =====================================================

    def add_camera(self, classroom_id: int, name: str, rtsp: str) -> int:
        """Sinfxonaga kamera qo'shish."""
        result = self.insert("cameras", {
            "classroom_id": classroom_id,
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
        if r is None:
            return None
        return Camera(
            id=r["id"], classroom_id=r["classroom_id"],
            name=r["name"], rtsp=r["rtsp"], created_at=r["created_at"],
        )

    def list_cameras(self, classroom_id: int) -> List[Camera]:
        """Sinfxona kameralari."""
        rows = self.fetch_all(
            "SELECT * FROM cameras WHERE classroom_id = ? ORDER BY id ASC",
            (classroom_id,)
        )
        return [
            Camera(
                id=r["id"], classroom_id=r["classroom_id"],
                name=r["name"], rtsp=r["rtsp"], created_at=r["created_at"],
            )
            for r in rows
        ]

    # =====================================================
    # Mahalla (tuman bo'yicha)
    # =====================================================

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

    # =====================================================
    # O'quvchi (Student)
    # =====================================================

    def _make_student_code(self, student_id: int) -> str:
        """
        O'quvchi kodini avtomatik yaratish.

        Format: {TUMAN3}{MAKTAB_KOD}-{ID:04d}
        Masalan: tuman "Urganch", maktab "XOR-042", id=7
                 -> "URGXOR042-0007"

        Args:
            student_id: O'quvchining avtomatik ID'si

        Returns:
            str: Noyob o'quvchi kodi
        """
        settings = self.get_settings()

        def _clean(s: str) -> str:
            return "".join(ch for ch in s if ch.isalnum()).upper()

        district = _clean(settings.get("district", ""))[:3]
        school = _clean(settings.get("school_code", ""))
        if not school:
            school = _clean(settings.get("school_name", ""))[:6] or "MKT"

        prefix = f"{district}{school}" or "MKT"
        return f"{prefix}-{student_id:04d}"

    def add_student(
        self,
        classroom_id: int,
        full_name: str,
        student_code: Optional[str] = None,
        phone: str = "",
        mahalla: str = "",
        gender: str = "",
        birth_date: str = ""
    ) -> int:
        """
        Sinfxonaga o'quvchi qo'shish.

        student_code berilmasa - tuman+maktab+id asosida
        avtomatik generatsiya qilinadi.

        Args:
            classroom_id: Sinfxona ID'si
            full_name: O'quvchi F.I.O
            student_code: Kod (None = avtomatik)

        Returns:
            int: Yangi o'quvchi ID'si (-1 agar xato)
        """
        result = self.insert("students", {
            "classroom_id": classroom_id,
            "student_code": (student_code or "").strip() or "PENDING",
            "full_name": full_name.strip(),
            "phone": (phone or "").strip(),
            "mahalla": (mahalla or "").strip(),
            "gender": (gender or "").strip(),
            "birth_date": (birth_date or "").strip(),
            "has_photo": 0,
            "has_vector": 0,
            "updated_at": _now(),
        })
        if not result.success:
            return -1

        sid = result.last_id

        # Kod berilmagan bo'lsa - avtomatik generatsiya (id asosida)
        if not student_code:
            code = self._make_student_code(sid)
            self.update(
                "students", {"student_code": code}, "id = ?", (sid,)
            )

        return sid

    def update_student(
        self,
        student_id: int,
        student_code: str,
        full_name: str,
        phone: str = "",
        mahalla: str = "",
        gender: str = "",
        birth_date: str = ""
    ) -> bool:
        """O'quvchini yangilash."""
        result = self.update(
            "students",
            {
                "student_code": student_code.strip(),
                "full_name": full_name.strip(),
                "phone": (phone or "").strip(),
                "mahalla": (mahalla or "").strip(),
                "gender": (gender or "").strip(),
                "birth_date": (birth_date or "").strip(),
                "updated_at": _now(),
            },
            "id = ?",
            (student_id,)
        )
        return result.success and result.row_count > 0

    def set_student_flags(
        self,
        student_id: int,
        has_photo: Optional[bool] = None,
        has_vector: Optional[bool] = None
    ) -> bool:
        """O'quvchi rasm/vektor holatini belgilash."""
        data: Dict[str, Any] = {"updated_at": _now()}
        if has_photo is not None:
            data["has_photo"] = 1 if has_photo else 0
        if has_vector is not None:
            data["has_vector"] = 1 if has_vector else 0

        result = self.update("students", data, "id = ?", (student_id,))
        return result.success and result.row_count > 0

    @staticmethod
    def _row_to_student(r, attendance: str = ATTENDANCE_NONE) -> Student:
        """Row -> Student (eski sxemaga chidamli)."""
        k = r.keys()
        return Student(
            id=r["id"], classroom_id=r["classroom_id"],
            student_code=r["student_code"], full_name=r["full_name"],
            has_photo=bool(r["has_photo"]),
            has_vector=bool(r["has_vector"]),
            updated_at=r["updated_at"],
            phone=r["phone"] if "phone" in k else "",
            mahalla=r["mahalla"] if "mahalla" in k else "",
            gender=r["gender"] if "gender" in k else "",
            birth_date=r["birth_date"] if "birth_date" in k else "",
            attendance=attendance,
        )

    def get_student(self, student_id: int) -> Optional[Student]:
        """Bitta o'quvchini ID bo'yicha olish."""
        r = self.fetch_one(
            "SELECT * FROM students WHERE id = ?", (student_id,)
        )
        return self._row_to_student(r) if r else None

    def delete_student(self, student_id: int) -> bool:
        """O'quvchini o'chirish."""
        result = self.delete("students", "id = ?", (student_id,))
        return result.success and result.row_count > 0

    def list_students(
        self,
        classroom_id: int,
        day: Optional[str] = None
    ) -> List[Student]:
        """
        Sinfxona o'quvchilari (belgilangan kun davomati bilan).

        Args:
            classroom_id: Sinfxona ID'si
            day: Davomat sanasi (YYYY-MM-DD), None = bugun
        """
        day = day or _today()
        rows = self.fetch_all(
            """
            SELECT
                s.*,
                COALESCE(a.status, ?) AS att_status
            FROM students s
            LEFT JOIN attendance a
                ON a.student_id = s.id AND a.day = ?
            WHERE s.classroom_id = ?
            ORDER BY s.full_name ASC
            """,
            (ATTENDANCE_NONE, day, classroom_id)
        )
        return [
            self._row_to_student(r, r["att_status"])
            for r in rows
        ]

    # =====================================================
    # O'qituvchi (Teacher) - maktab darajasida
    # =====================================================

    @staticmethod
    def _row_to_teacher(r) -> Teacher:
        """Row -> Teacher."""
        return Teacher(
            id=r["id"], full_name=r["full_name"],
            subject=r["subject"], phone=r["phone"], mahalla=r["mahalla"],
            gender=r["gender"], birth_date=r["birth_date"],
            has_photo=bool(r["has_photo"]),
            has_vector=bool(r["has_vector"]),
            created_at=r["created_at"], updated_at=r["updated_at"],
        )

    def add_teacher(
        self,
        full_name: str,
        subject: str = "",
        phone: str = "",
        mahalla: str = "",
        gender: str = "",
        birth_date: str = ""
    ) -> int:
        """O'qituvchi qo'shish. Returns: yangi ID (-1 agar xato)."""
        now = _now()
        result = self.insert("teachers", {
            "full_name": full_name.strip(),
            "subject": (subject or "").strip(),
            "phone": (phone or "").strip(),
            "mahalla": (mahalla or "").strip(),
            "gender": (gender or "").strip(),
            "birth_date": (birth_date or "").strip(),
            "has_photo": 0,
            "has_vector": 0,
            "created_at": now,
            "updated_at": now,
        })
        return result.last_id if result.success else -1

    def update_teacher(
        self,
        teacher_id: int,
        full_name: str,
        subject: str = "",
        phone: str = "",
        mahalla: str = "",
        gender: str = "",
        birth_date: str = ""
    ) -> bool:
        """O'qituvchini yangilash."""
        result = self.update(
            "teachers",
            {
                "full_name": full_name.strip(),
                "subject": (subject or "").strip(),
                "phone": (phone or "").strip(),
                "mahalla": (mahalla or "").strip(),
                "gender": (gender or "").strip(),
                "birth_date": (birth_date or "").strip(),
                "updated_at": _now(),
            },
            "id = ?",
            (teacher_id,)
        )
        return result.success and result.row_count > 0

    def set_teacher_flags(
        self,
        teacher_id: int,
        has_photo: Optional[bool] = None,
        has_vector: Optional[bool] = None
    ) -> bool:
        """O'qituvchi rasm/vektor holatini belgilash."""
        data: Dict[str, Any] = {"updated_at": _now()}
        if has_photo is not None:
            data["has_photo"] = 1 if has_photo else 0
        if has_vector is not None:
            data["has_vector"] = 1 if has_vector else 0
        result = self.update("teachers", data, "id = ?", (teacher_id,))
        return result.success and result.row_count > 0

    def delete_teacher(self, teacher_id: int) -> bool:
        """
        O'qituvchini o'chirish.

        Bog'langan sinflarning sinf rahbari NULL ga o'tadi
        (ma'lumot buzilmaydi).
        """
        result = self.delete("teachers", "id = ?", (teacher_id,))
        if result.success and result.row_count > 0:
            # Sinf rahbari va dars o'qituvchisi bog'lanishlarini bo'shatish
            self.update(
                "classrooms", {"teacher_id": None},
                "teacher_id = ?", (teacher_id,)
            )
            self.update(
                "lessons", {"teacher_id": None},
                "teacher_id = ?", (teacher_id,)
            )
            return True
        return False

    def get_teacher(self, teacher_id: int) -> Optional[Teacher]:
        """Bitta o'qituvchini olish."""
        r = self.fetch_one(
            "SELECT * FROM teachers WHERE id = ?", (teacher_id,)
        )
        return self._row_to_teacher(r) if r else None

    def list_teachers(self) -> List[Teacher]:
        """Barcha o'qituvchilar (alifbo tartibida)."""
        rows = self.fetch_all(
            "SELECT * FROM teachers ORDER BY full_name ASC"
        )
        return [self._row_to_teacher(r) for r in rows]

    # =====================================================
    # Dars jadvali (Lesson) - haftalik, sinf bo'yicha
    # =====================================================

    @staticmethod
    def _row_to_lesson(r) -> Lesson:
        keys = r.keys()
        return Lesson(
            id=r["id"], classroom_id=r["classroom_id"],
            weekday=r["weekday"], period=r["period"],
            start_time=r["start_time"], end_time=r["end_time"],
            subject=r["subject"],
            teacher_id=r["teacher_id"] if "teacher_id" in keys else None,
            teacher_name=(r["teacher_name"]
                          if "teacher_name" in keys and r["teacher_name"]
                          else ""),
        )

    # Sinf darslarini o'qituvchi nomi bilan oladigan umumiy SELECT
    _LESSON_SELECT = """
        SELECT l.*, t.full_name AS teacher_name
        FROM lessons l
        LEFT JOIN teachers t ON t.id = l.teacher_id
    """

    def add_lesson(
        self,
        classroom_id: int,
        weekday: int,
        period: int,
        start_time: str,
        end_time: str,
        subject: str = "",
        teacher_id: Optional[int] = None
    ) -> int:
        """Dars jadvaliga dars qo'shish. Returns: ID (-1 agar xato)."""
        result = self.insert("lessons", {
            "classroom_id": classroom_id,
            "weekday": int(weekday),
            "period": int(period),
            "start_time": start_time.strip(),
            "end_time": end_time.strip(),
            "subject": (subject or "").strip(),
            "teacher_id": self._opt_teacher(teacher_id),
            "created_at": _now(),
        })
        return result.last_id if result.success else -1

    def update_lesson(
        self,
        lesson_id: int,
        weekday: int,
        period: int,
        start_time: str,
        end_time: str,
        subject: str = "",
        teacher_id: Optional[int] = None
    ) -> bool:
        """Darsni yangilash."""
        result = self.update(
            "lessons",
            {
                "weekday": int(weekday),
                "period": int(period),
                "start_time": start_time.strip(),
                "end_time": end_time.strip(),
                "subject": (subject or "").strip(),
                "teacher_id": self._opt_teacher(teacher_id),
            },
            "id = ?",
            (lesson_id,)
        )
        return result.success and result.row_count > 0

    def delete_lesson(self, lesson_id: int) -> bool:
        """Darsni o'chirish."""
        result = self.delete("lessons", "id = ?", (lesson_id,))
        return result.success and result.row_count > 0

    def get_lesson(self, lesson_id: int) -> Optional[Lesson]:
        r = self.fetch_one(
            self._LESSON_SELECT + " WHERE l.id = ?", (lesson_id,)
        )
        return self._row_to_lesson(r) if r else None

    def list_lessons(self, classroom_id: int) -> List[Lesson]:
        """
        Sinf haftalik dars jadvali (o'qituvchi nomi bilan).

        Kun (weekday) va dars raqami (period) bo'yicha tartiblangan.
        """
        rows = self.fetch_all(
            self._LESSON_SELECT +
            """
            WHERE l.classroom_id = ?
            ORDER BY l.weekday ASC, l.period ASC, l.start_time ASC
            """,
            (classroom_id,)
        )
        return [self._row_to_lesson(r) for r in rows]

    def get_schedule_summaries(self) -> List[Dict[str, Any]]:
        """
        Barcha sinflar dars jadvali xulosasi (umumiy ko'rinish uchun).

        Returns:
            List[Dict]: har sinf uchun
                {id, name, floor, lesson_count, day_count,
                 schedule_from, schedule_to}
        """
        rows = self.fetch_all("""
            SELECT
                c.id, c.name, c.floor,
                c.schedule_from, c.schedule_to,
                COUNT(l.id)                  AS lesson_count,
                COUNT(DISTINCT l.weekday)    AS day_count
            FROM classrooms c
            LEFT JOIN lessons l ON l.classroom_id = c.id
            GROUP BY c.id
            ORDER BY c.floor ASC, c.name ASC
        """)
        return [
            {
                "id": r["id"], "name": r["name"], "floor": r["floor"],
                "schedule_from": r["schedule_from"] or "",
                "schedule_to": r["schedule_to"] or "",
                "lesson_count": r["lesson_count"] or 0,
                "day_count": r["day_count"] or 0,
            }
            for r in rows
        ]

    def set_schedule_period(
        self,
        classroom_id: int,
        valid_from: str,
        valid_to: str
    ) -> bool:
        """
        Dars jadvali amal qilish muddatini belgilash (3-6 oy).

        Args:
            classroom_id: Sinfxona ID'si
            valid_from: Boshlanish sanasi (YYYY-MM-DD)
            valid_to: Tugash sanasi (YYYY-MM-DD)
        """
        result = self.update(
            "classrooms",
            {
                "schedule_from": (valid_from or "").strip(),
                "schedule_to": (valid_to or "").strip(),
            },
            "id = ?",
            (classroom_id,)
        )
        return result.success and result.row_count > 0

    def get_recording_windows(
        self,
        classroom_id: int,
        weekday: int
    ) -> List[Dict[str, str]]:
        """
        Agent uchun: berilgan kunda kamera yozib olishi kerak
        bo'lgan vaqt oynalari (darslar boshlanish-tugash).

        Args:
            classroom_id: Sinfxona ID'si
            weekday: Hafta kuni (1=Dushanba .. 6=Shanba)

        Returns:
            List[Dict]: [{period, start, end, subject, teacher}, ...]
                vaqt bo'yicha tartiblangan
        """
        rows = self.fetch_all(
            """
            SELECT l.period, l.start_time, l.end_time, l.subject,
                   t.full_name AS teacher_name
            FROM lessons l
            LEFT JOIN teachers t ON t.id = l.teacher_id
            WHERE l.classroom_id = ? AND l.weekday = ?
            ORDER BY l.start_time ASC
            """,
            (classroom_id, int(weekday))
        )
        return [
            {
                "period": r["period"],
                "start": r["start_time"],
                "end": r["end_time"],
                "subject": r["subject"],
                "teacher": r["teacher_name"] or "",
            }
            for r in rows
        ]
