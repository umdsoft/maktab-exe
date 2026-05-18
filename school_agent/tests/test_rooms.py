"""
Xona (rooms) - sinf'dan ALOHIDA - testlari + eski baza migratsiyasi.

Qamrov:
    - Room CRUD; bog'langan bo'lsa o'chmaslik
    - add_classroom uy xonasini avtomatik yaratadi
    - Eski (classroom_id li cameras) baza -> yangi rooms sxemasiga
      idempotent migratsiya (seed + backfill + cameras rebuild +
      lessons.room_id repoint)
"""

import sqlite3
import tempfile
from pathlib import Path

import pytest

from school.school_repository import SchoolRepository


@pytest.fixture
def repo():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    r = SchoolRepository(path)
    yield r
    r.close()
    for s in ("", "-wal", "-shm"):
        Path(path + s).unlink(missing_ok=True)


# ============================================================
# Room CRUD
# ============================================================

def test_room_crud(repo):
    rid = repo.add_room("Informatika xonasi", building="A", floor=2)
    assert rid > 0
    rm = repo.get_room(rid)
    assert rm is not None and rm.name == "Informatika xonasi"
    assert rm.building == "A" and rm.floor == 2

    assert repo.update_room(rid, "Informatika-1", "B", 3) is True
    assert repo.get_room(rid).name == "Informatika-1"

    assert any(r.id == rid for r in repo.list_rooms())
    assert repo.delete_room(rid) is True
    assert repo.get_room(rid) is None


def test_add_classroom_auto_home_room(repo):
    cid = repo.add_classroom("7-A")
    c = repo.get_classroom(cid)
    assert c.home_room_id is not None
    room = repo.get_room(c.home_room_id)
    assert room is not None and room.name == "7-A"


def test_delete_room_blocked_when_referenced(repo):
    cid = repo.add_classroom("7-A")
    home = repo.get_classroom(cid).home_room_id
    # Sinfning uy xonasi -> o'chmaydi
    assert repo.delete_room(home) is False

    rid = repo.add_room("Sport zal")
    repo.add_camera(rid, "Cam", "rtsp://x")
    # Kamera bog'langan -> o'chmaydi
    assert repo.delete_room(rid) is False


def test_holiday_crud_and_range(repo):
    # Bir kunlik (end bo'sh -> start)
    h1 = repo.add_holiday("2026-09-01", "", "Bilim kuni")
    assert h1 > 0
    # Oraliq (yozgi ta'til)
    h2 = repo.add_holiday("2026-06-01", "2026-08-25", "Yozgi ta'til")
    assert h2 > 0
    # Teskari berilsa - almashtiradi
    h3 = repo.add_holiday("2026-03-23", "2026-03-21", "Navro'z")
    assert h3 > 0

    hs = repo.list_holidays()
    assert len(hs) == 3
    one = next(h for h in hs if h.id == h1)
    assert one.start_date == one.end_date == "2026-09-01"
    nav = next(h for h in hs if h.id == h3)
    assert nav.start_date == "2026-03-21" and nav.end_date == "2026-03-23"

    # is_holiday: oraliq inklyuziv
    assert repo.is_holiday("2026-09-01") is True
    assert repo.is_holiday("2026-07-15") is True      # ta'til ichida
    assert repo.is_holiday("2026-06-01") is True      # chegara
    assert repo.is_holiday("2026-08-25") is True      # chegara
    assert repo.is_holiday("2026-05-31") is False     # ta'tildan oldin
    assert repo.is_holiday("2026-09-02") is False

    assert repo.delete_holiday(h1) is True
    assert repo.is_holiday("2026-09-01") is False
    assert len(repo.list_holidays()) == 2

    # Noto'g'ri sana -> -1
    assert repo.add_holiday("not-a-date") < 0


def test_camera_contract_is_room_based(repo):
    # Runner (jonli yo'l, unit-testsiz) cam.room_id ga tayanadi.
    # Bu kontrakt buzilsa runner runtime'da AttributeError beradi.
    cid = repo.add_classroom("7-A")
    rid = repo.get_classroom(cid).home_room_id
    repo.add_camera(rid, "Cam", "rtsp://x")
    cam = repo.list_all_cameras()[0]
    assert hasattr(cam, "room_id") and not hasattr(cam, "classroom_id")
    assert cam.room_id == rid
    assert all(c.room_id is not None for c in repo.list_all_cameras())


def test_classroom_not_polluted_by_rooms(repo):
    # Maxsus xona endi "0 o'quvchili sinf" emas - sinflar ro'yxatiga
    # tushmaydi (asosiy muammoning yechimi)
    repo.add_classroom("7-A")
    repo.add_room("Informatika xonasi")
    names = [c.name for c in repo.list_classrooms()]
    assert names == ["7-A"]
    assert repo.get_stats()["classrooms"] == 1
    assert repo.get_stats()["rooms"] == 2  # 7-A uy xonasi + Informatika


# ============================================================
# Eski baza -> yangi sxema MIGRATSIYASI (idempotent)
# ============================================================

def _make_legacy_db(path: str) -> None:
    """Eski model: cameras.classroom_id, rooms yo'q, home_room_id yo'q."""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE classrooms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, floor INTEGER NOT NULL DEFAULT 1,
            capacity INTEGER NOT NULL DEFAULT 30, created_at TEXT NOT NULL
        );
        CREATE TABLE cameras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            classroom_id INTEGER NOT NULL,
            name TEXT NOT NULL, rtsp TEXT NOT NULL, created_at TEXT NOT NULL,
            FOREIGN KEY (classroom_id)
                REFERENCES classrooms(id) ON DELETE CASCADE
        );
        CREATE TABLE students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            classroom_id INTEGER NOT NULL, student_code TEXT NOT NULL,
            full_name TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '',
            has_photo INTEGER NOT NULL DEFAULT 0,
            has_vector INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL
        );
        CREATE TABLE lessons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            classroom_id INTEGER NOT NULL, weekday INTEGER NOT NULL,
            period INTEGER NOT NULL, start_time TEXT NOT NULL,
            end_time TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, room_id INTEGER
        );
        INSERT INTO classrooms (id,name,floor,capacity,created_at)
            VALUES (1,'7-A',1,30,'t'), (2,'Informatika xonasi',1,30,'t');
        INSERT INTO cameras (id,classroom_id,name,rtsp,created_at)
            VALUES (1,1,'7A-Cam','rtsp://a','t'),
                   (2,2,'Inf-Cam','rtsp://b','t');
        -- 7-A darsi Informatika xonasida (eski: room_id = pseudo classroom 2)
        INSERT INTO lessons
            (id,classroom_id,weekday,period,start_time,end_time,
             subject,created_at,room_id)
            VALUES (1,1,1,1,'08:30','09:15','Informatika','t',2),
                   (2,1,1,2,'09:30','10:15','Matematika','t',NULL);
    """)
    conn.commit()
    conn.close()


def test_legacy_migration():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    try:
        _make_legacy_db(path)

        # SchoolRepository ochilishi migratsiyani ishga tushiradi
        r = SchoolRepository(path)

        # 1) Har sinf uchun room yaratildi (2 ta), home_room_id bog'landi
        rooms = r.list_rooms()
        assert len(rooms) == 2
        c1 = r.get_classroom(1)
        c2 = r.get_classroom(2)
        assert c1.home_room_id is not None
        assert c2.home_room_id is not None

        # 2) cameras qayta qurildi: classroom_id ustuni YO'Q, room_id bor
        cols = {x["name"]
                for x in r.fetch_all("PRAGMA table_info(cameras)")}
        assert "classroom_id" not in cols
        assert "room_id" in cols

        # 3) Kameralar to'g'ri xonaga ko'chdi
        assert len(r.list_cameras(c1.home_room_id)) == 1
        assert r.list_cameras(c1.home_room_id)[0].name == "7A-Cam"
        assert len(r.list_cameras(c2.home_room_id)) == 1

        # 4) lessons.room_id repoint: 1-dars (eski room_id=2) ->
        #    classroom 2 ning yangi room id siga
        act = r.get_active_lessons_in_room(c2.home_room_id, 1, "09:00")
        assert len(act) == 1 and act[0]["classroom_id"] == 1
        # 2-dars room_id NULL edi -> 7-A uy xonasida hal bo'ladi
        act2 = r.get_active_lessons_in_room(c1.home_room_id, 1, "09:45")
        assert len(act2) == 1 and act2[0]["classroom_id"] == 1

        # 5) IDEMPOTENT: qayta ochilsa o'zgarmaydi (room soni o'smaydi)
        r.close()
        r2 = SchoolRepository(path)
        assert len(r2.list_rooms()) == 2
        r2.close()
    finally:
        for s in ("", "-wal", "-shm"):
            Path(path + s).unlink(missing_ok=True)
