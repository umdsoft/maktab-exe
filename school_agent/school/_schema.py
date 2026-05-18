"""
SchemaMixin - jadvallar yaratish va migratsiya (DDL).

Bu mixin BaseRepository metodlariga tayanadi (self.execute,
self.fetch_all, self.logger). Faqat SchoolRepository fasadi orqali
ishlatiladi - alohida instansiya qilinmaydi.
"""


class SchemaMixin:
    """Maktab bazasi jadvallari va migratsiyasi."""

    def _create_tables(self) -> None:
        """Jadvallarni yaratish (FK CASCADE bilan)."""
        # XONA (rooms) - kameralar shunga bog'lanadi (FK uchun cameras'dan
        # OLDIN yaratiladi). Sinf'dan ALOHIDA entity.
        self.execute("""
            CREATE TABLE IF NOT EXISTS rooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                building TEXT NOT NULL DEFAULT '',
                floor INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
        """)
        self.execute("""
            CREATE TABLE IF NOT EXISTS classrooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                floor INTEGER NOT NULL DEFAULT 1,
                capacity INTEGER NOT NULL DEFAULT 30,
                created_at TEXT NOT NULL
            )
        """)
        # Yangi o'rnatish: kamera XONAGA bog'lanadi (room_id FK rooms).
        # Eski bazalar (classroom_id li) keyin _migrate_cameras_rebuild
        # orqali shu sxemaga keltiriladi.
        self.execute("""
            CREATE TABLE IF NOT EXISTS cameras (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                rtsp TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (room_id)
                    REFERENCES rooms(id) ON DELETE CASCADE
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
        # Dars o'tiladigan FIZIK xona (NULL = uy sinfining o'z xonasi).
        # Informatika/jismoniy kabi fanlar boshqa xonada o'tilishi mumkin -
        # kamera shu xona bo'yicha qaysi guruh dars qilayotganini hal qiladi.
        self._migrate_add_column("lessons", "room_id", "INTEGER")
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_les_room "
            "ON lessons(classroom_id, weekday, period)"
        )
        # Xona-asosli qidiruv uchun (kamera -> qaysi guruh hozir shu xonada)
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_les_roomtime "
            "ON lessons(room_id, weekday)"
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
            "CREATE INDEX IF NOT EXISTS idx_stu_room ON students(classroom_id)"
        )
        # Bayram / dam olish kunlari (oraliq: bir kun = start==end).
        # Bu kunlarda agent HECH NARSA yozmaydi (jadval darvozasi yopiq).
        self.execute("""
            CREATE TABLE IF NOT EXISTS holidays (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_hol_range "
            "ON holidays(start_date, end_date)"
        )

        # ============================================================
        # XONA (rooms) migratsiyasi - SINF (classrooms) dan ALOHIDA
        # ============================================================
        # Sinf = o'quvchilar guruhi. Xona = fizik joy (kamera). Avval
        # maxsus xona = 0 o'quvchili classroom edi (noto'g'ri). Endi:
        #   - cameras.room_id         -> rooms.id
        #   - classrooms.home_room_id -> rooms.id (sinf uy xonasi)
        #   - lessons.room_id         -> rooms.id (NULL = uy xonasi)
        # rooms jadvali yuqorida (cameras FK uchun) yaratilgan.
        self._migrate_add_column("cameras", "room_id", "INTEGER")
        self._migrate_add_column("classrooms", "home_room_id", "INTEGER")
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_cam_room ON cameras(room_id)"
        )
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_les_eroom "
            "ON lessons(room_id, weekday)"
        )

        # Bir martalik ma'lumot migratsiyasi (idempotent, tartib muhim):
        # 1) har sinfga room yaratib backfill, 2) eski cameras jadvalini
        # (classroom_id li) yangi room_id FK sxemasiga qayta qurish.
        self._migrate_rooms_seed()
        self._migrate_cameras_rebuild()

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

    def _migrate_rooms_seed(self) -> None:
        """
        Eski model -> yangi: har classroom uchun room yaratish.

        IDEMPOTENT: faqat home_room_id IS NULL bo'lgan sinflar
        qayta ishlanadi. Birinchi yurishda:
          - har sinfga 1:1 room yaratiladi, home_room_id bog'lanadi
          - cameras.classroom_id -> cameras.room_id ko'chiriladi
          - lessons.room_id (eski = classroom id) yangi room id ga
            qayta yo'naltiriladi (NULL -> NULL, uy xonasi sifatida hal)

        Eski "0 o'quvchili classroom = xona" yozuvlari ham room
        oladi; ular keyin UI orqali alohida tozalanadi (xavfsiz,
        chunki lessons.room_id reflari ko'chirilgan).
        """
        legacy = self.fetch_all(
            "SELECT id, name, floor FROM classrooms WHERE home_room_id IS NULL"
        )
        if not legacy:
            return

        from school.models import _now
        now = _now()
        for c in legacy:
            res = self.execute(
                "INSERT INTO rooms (name, building, floor, created_at) "
                "VALUES (?, '', ?, ?)",
                (c["name"], c["floor"], now),
            )
            if not res.success or res.last_id is None:
                self.logger.error(
                    f"Room seed xato: classroom {c['id']} ({c['name']})"
                )
                continue
            rid = res.last_id
            self.execute(
                "UPDATE classrooms SET home_room_id = ? WHERE id = ?",
                (rid, c["id"]),
            )
            # Kameralarni xonaga ko'chirish (faqat hali ko'chirilmagan)
            self.execute(
                "UPDATE cameras SET room_id = ? "
                "WHERE classroom_id = ? AND room_id IS NULL",
                (rid, c["id"]),
            )
            # Eski lessons.room_id = o'sha pseudo-xona classroom id ->
            # yangi room id ga qayta yo'naltirish
            self.execute(
                "UPDATE lessons SET room_id = ? WHERE room_id = ?",
                (rid, c["id"]),
            )
        self.logger.info(
            f"Migratsiya: {len(legacy)} sinf uchun room yaratildi (rooms)"
        )

    def _migrate_cameras_rebuild(self) -> None:
        """
        Eski cameras (classroom_id NOT NULL FK classrooms) jadvalini
        yangi sxemaga (room_id NOT NULL FK rooms) qayta quradi.

        IDEMPOTENT: cameras'da classroom_id ustuni bo'lmasa - skip
        (jadval allaqachon yangi). _migrate_rooms_seed dan KEYIN
        chaqiriladi (room_id backfill qilingan bo'lishi shart).

        SQLite ustun tashlay olmaydi -> jadvalni qayta yaratamiz.
        FK tekshiruvi swap davrida o'chiriladi.
        """
        cols = {r["name"] for r in self.fetch_all("PRAGMA table_info(cameras)")}
        if "classroom_id" not in cols:
            return  # allaqachon yangi sxema

        self.logger.info("Migratsiya: cameras jadvali room_id sxemasiga...")
        # room_id backfill bo'lmagan kameralar (yetim - sinfsiz) -
        # jim yo'qotmaymiz, ogohlantiramiz
        orphan = self.fetch_one(
            "SELECT COUNT(*) AS n FROM cameras WHERE room_id IS NULL"
        )
        if orphan and orphan["n"]:
            self.logger.warning(
                f"Migratsiya: {orphan['n']} ta yetim kamera (xonasiz) "
                "tashlab yuborildi - eski sinfi mavjud emas edi"
            )
        self.execute("PRAGMA foreign_keys=OFF")
        self.execute("""
            CREATE TABLE cameras_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                rtsp TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (room_id)
                    REFERENCES rooms(id) ON DELETE CASCADE
            )
        """)
        # Faqat room_id backfill qilingan kameralar ko'chiriladi
        self.execute("""
            INSERT INTO cameras_new (id, room_id, name, rtsp, created_at)
            SELECT id, room_id, name, rtsp, created_at
            FROM cameras WHERE room_id IS NOT NULL
        """)
        self.execute("DROP TABLE cameras")
        self.execute("ALTER TABLE cameras_new RENAME TO cameras")
        self.execute(
            "CREATE INDEX IF NOT EXISTS idx_cam_room ON cameras(room_id)"
        )
        self.execute("PRAGMA foreign_keys=ON")
        self.logger.info("Migratsiya: cameras qayta qurildi (room_id FK rooms)")
