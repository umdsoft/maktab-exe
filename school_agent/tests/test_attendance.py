"""
Davomat algoritmi testlari.

Qamrov:
    - IoUTracker: IoU, iz davomiyligi, eskirgan iz tozalanishi
    - ClassroomGallery: sinfga filtr, raw-cosine moslik, chegara
    - AttendanceEngine: jadval darvozasi, temporal konsensus,
      cooldown, set_attendance yozilishi, begona rad etilishi

Engine sof embedding bilan ishlaydi -> cv2/model SHART EMAS.
"""

import tempfile
import threading
from datetime import datetime, date, time as dtime
from pathlib import Path

import numpy as np
import pytest

from school.school_repository import SchoolRepository
from recognition.local_db import LocalDatabase
from attendance.tracker import IoUTracker, iou
from attendance.gallery import ClassroomGallery
from attendance.attendance_engine import AttendanceEngine, AttendanceConfig


# ============================================================
# IoUTracker
# ============================================================

def test_iou_basic():
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == pytest.approx(1.0)
    assert iou((0, 0, 10, 10), (100, 100, 10, 10)) == 0.0
    # 50% ustma-ust (x bo'yicha yarmi)
    assert 0.0 < iou((0, 0, 10, 10), (5, 0, 10, 10)) < 1.0


def test_tracker_persists_same_id():
    tr = IoUTracker(iou_threshold=0.3, max_age=5)
    r1 = tr.update([(0, 0, 50, 50)])
    r2 = tr.update([(2, 2, 50, 50)])  # deyarli bir joyda -> bir iz
    assert r1[0][0] == r2[0][0]
    assert tr.get(r1[0][0]).hits == 2


def test_tracker_new_id_for_far_box():
    tr = IoUTracker()
    a = tr.update([(0, 0, 20, 20)])[0][0]
    b = tr.update([(500, 500, 20, 20)])[0][0]
    assert a != b


def test_tracker_evicts_stale():
    tr = IoUTracker(max_age=2)
    tid = tr.update([(0, 0, 10, 10)])[0][0]
    for _ in range(4):
        tr.update([(900, 900, 10, 10)])  # boshqa joyda
    assert tid not in [t.track_id for t in tr.tracks]


# ============================================================
# ClassroomGallery
# ============================================================

@pytest.fixture
def vectors_db():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    db = LocalDatabase(path)
    yield db
    db.close()
    for s in ("", "-wal", "-shm"):
        Path(path + s).unlink(missing_ok=True)


def _unit(vec: np.ndarray) -> np.ndarray:
    return (vec / np.linalg.norm(vec)).astype(np.float32)


def test_gallery_filters_to_roster(vectors_db):
    rng = np.random.default_rng(1)
    for code in ("A-1", "A-2", "OTHER-9"):
        vectors_db.upsert(code, _unit(rng.standard_normal(128)))

    g = ClassroomGallery.from_local_db(vectors_db, ["A-1", "A-2"])
    assert g.size == 2
    assert set(g.codes) == {"A-1", "A-2"}


def test_gallery_match_and_threshold(vectors_db):
    rng = np.random.default_rng(2)
    v1 = _unit(rng.standard_normal(128))
    v2 = _unit(rng.standard_normal(128))
    vectors_db.upsert("S-1", v1)
    vectors_db.upsert("S-2", v2)

    g = ClassroomGallery.from_local_db(vectors_db, ["S-1", "S-2"])

    # Aynan o'sha vektor -> cos ~1 -> S-1
    m = g.match(v1)
    assert m is not None and m[0] == "S-1" and m[1] > 0.9

    # Begona (yuqori o'lchamda kvazi-ortogonal) -> chegaradan past -> None
    impostor = _unit(rng.standard_normal(128))
    assert g.match(impostor) is None


def test_gallery_empty_when_no_vectors(vectors_db):
    g = ClassroomGallery.from_local_db(vectors_db, ["NOPE"])
    assert g.size == 0
    assert g.match(np.ones(128, np.float32)) is None


# ============================================================
# AttendanceEngine
# ============================================================

@pytest.fixture
def school_db():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    repo = SchoolRepository(path)
    yield repo
    repo.close()
    for s in ("", "-wal", "-shm"):
        Path(path + s).unlink(missing_ok=True)


def _setup_class_with_lesson(repo, now: datetime):
    """
    Sinf + uy xonasi + 2 o'quvchi + hozirni qoplaydigan dars.

    Engine XONA id bilan ishlaydi (kamera xonaga bog'langan).
    Dars room_id=NULL -> effektiv xona = sinf home_room_id.

    Returns: (cid, rid, roster)  rid = sinfning uy xonasi
    """
    repo.save_settings({"school_code": "XOR-001", "district": "Urganch"})
    cid = repo.add_classroom("7-A")
    rid = repo.get_classroom(cid).home_room_id
    repo.add_student(cid, "Aliyev Ali")
    repo.add_student(cid, "Valiyev Vali")
    roster = repo.get_classroom_roster(cid)
    wd = now.weekday() + 1  # 1=Dushanba .. 7=Yakshanba
    repo.add_lesson(cid, wd, 1, "08:00", "09:30", "Matematika")
    return cid, rid, roster


def test_engine_schedule_gate(school_db, vectors_db):
    now = datetime.combine(date.today(), dtime(9, 0))
    cid, rid, _ = _setup_class_with_lesson(school_db, now)
    eng = AttendanceEngine(school_db, vectors_db)

    assert eng.is_recording(rid, now) is True
    # Dars oynasidan tashqarida (kechqurun)
    assert eng.is_recording(rid, now.replace(hour=20)) is False
    # Mavjud bo'lmagan xona
    assert eng.is_recording(9999, now) is False


def test_engine_consensus_and_write(school_db, vectors_db):
    now = datetime.combine(date.today(), dtime(9, 0))
    cid, rid, roster = _setup_class_with_lesson(school_db, now)

    rng = np.random.default_rng(7)
    code0 = roster[0]["student_code"]
    sid0 = roster[0]["student_id"]
    emb = _unit(rng.standard_normal(128))
    vectors_db.upsert(code0, emb)

    eng = AttendanceEngine(
        school_db, vectors_db,
        AttendanceConfig(consensus_frames=3),
    )

    # 1- va 2-kuzatish: pending (konsensus yetmagan)
    r1 = eng.observe(rid, emb, now)
    assert r1["status"] == "pending" and r1["votes"] == 1
    r2 = eng.observe(rid, emb, now)
    assert r2["status"] == "pending" and r2["votes"] == 2

    # 3-kuzatish: present + school.db ga yozildi
    r3 = eng.observe(rid, emb, now)
    assert r3["status"] == "present" and r3["student_id"] == sid0
    assert r3["written"] is True

    summary = school_db.get_attendance_summary(cid, eng._day)
    assert summary["present"] == 1

    # Cooldown: keyingi kuzatish 'already'
    r4 = eng.observe(rid, emb, now)
    assert r4["status"] == "already"


def test_engine_ignores_outside_lesson(school_db, vectors_db):
    now = datetime.combine(date.today(), dtime(9, 0))
    cid, rid, roster = _setup_class_with_lesson(school_db, now)
    emb = _unit(np.random.default_rng(8).standard_normal(128))
    vectors_db.upsert(roster[0]["student_code"], emb)

    eng = AttendanceEngine(school_db, vectors_db)
    # Dars vaqtidan tashqarida -> None (e'tibor bermaydi)
    assert eng.observe(rid, emb, now.replace(hour=22)) is None


def test_engine_rejects_stranger(school_db, vectors_db):
    now = datetime.combine(date.today(), dtime(9, 0))
    cid, rid, roster = _setup_class_with_lesson(school_db, now)

    rng = np.random.default_rng(9)
    vectors_db.upsert(roster[0]["student_code"], _unit(rng.standard_normal(128)))

    eng = AttendanceEngine(
        school_db, vectors_db, AttendanceConfig(consensus_frames=2)
    )
    # Begona yuz (galereyadagilarga o'xshamaydi) -> None, davomat yozilmaydi
    stranger = _unit(rng.standard_normal(128))
    assert eng.observe(rid, stranger, now) is None
    assert school_db.get_attendance_summary(cid, eng._day)["present"] == 0


# ---- Xona-asosli (Informatika/sport boshqa xonada) ----

def test_get_active_lessons_in_room_effective_room(school_db):
    """Effektiv xona = COALESCE(l.room_id, c.home_room_id)."""
    now = datetime.combine(date.today(), dtime(9, 0))
    wd = now.weekday() + 1
    school_db.save_settings({"school_code": "XOR-001"})
    cid_a = school_db.add_classroom("7-A")
    home_a = school_db.get_classroom(cid_a).home_room_id
    rid = school_db.add_room("Informatika xonasi")  # haqiqiy xona
    # 7-A darsi Informatika xonasida
    school_db.add_lesson(cid_a, wd, 1, "08:30", "09:15", "Informatika",
                         None, rid)

    # Informatika xonasi (rid) kamerasi -> 7-A guruhini ko'rsatadi
    act = school_db.get_active_lessons_in_room(rid, wd, "09:00")
    assert len(act) == 1 and act[0]["classroom_id"] == cid_a
    # 7-A uy xonasi kamerasi -> hozir bo'sh (dars boshqa xonada)
    assert school_db.get_active_lessons_in_room(home_a, wd, "09:00") == []


def test_engine_special_room_marks_cohort(school_db, vectors_db):
    """7-A Informatika xonasida -> o'sha xona kamerasi 7-A ni belgilaydi."""
    now = datetime.combine(date.today(), dtime(9, 0))
    wd = now.weekday() + 1
    school_db.save_settings({"school_code": "XOR-001", "district": "Urganch"})
    cid_a = school_db.add_classroom("7-A")
    home_a = school_db.get_classroom(cid_a).home_room_id
    school_db.add_student(cid_a, "Aliyev Ali")
    rid = school_db.add_room("Informatika xonasi")
    school_db.add_lesson(cid_a, wd, 1, "08:30", "09:30", "Informatika",
                         None, rid)

    roster = school_db.get_classroom_roster(cid_a)
    code, sid = roster[0]["student_code"], roster[0]["student_id"]
    emb = _unit(np.random.default_rng(11).standard_normal(128))
    vectors_db.upsert(code, emb)

    eng = AttendanceEngine(
        school_db, vectors_db, AttendanceConfig(consensus_frames=1)
    )
    # Maxsus xona kamerasi (rid) -> 7-A guruh galereyasi -> present
    r = eng.observe(rid, emb, now)
    assert r["status"] == "present"
    assert r["student_id"] == sid and r["cohort_id"] == cid_a
    assert school_db.get_attendance_summary(cid_a, eng._day)["present"] == 1
    # 7-A uy xonasi kamerasi -> hozir dars yo'q -> None
    assert eng.observe(home_a, emb, now) is None


def test_engine_shared_room_swaps_cohort(school_db, vectors_db):
    """Ulashilgan xona: 09:00 7-A, 10:00 8-B -> galereya almashadi."""
    school_db.save_settings({"school_code": "XOR-001"})
    cid_a = school_db.add_classroom("7-A")
    cid_b = school_db.add_classroom("8-B")
    rid = school_db.add_room("Sport zal")
    school_db.add_student(cid_a, "Aliyev Ali")
    school_db.add_student(cid_b, "Bobur Bek")

    day = date.today()
    wd = datetime.combine(day, dtime(9, 0)).weekday() + 1
    school_db.add_lesson(cid_a, wd, 1, "09:00", "09:45", "Jismoniy", None, rid)
    school_db.add_lesson(cid_b, wd, 2, "10:00", "10:45", "Jismoniy", None, rid)

    rng = np.random.default_rng(12)
    a_code = school_db.get_classroom_roster(cid_a)[0]["student_code"]
    b_code = school_db.get_classroom_roster(cid_b)[0]["student_code"]
    a_emb = _unit(rng.standard_normal(128))
    b_emb = _unit(rng.standard_normal(128))
    vectors_db.upsert(a_code, a_emb)
    vectors_db.upsert(b_code, b_emb)

    eng = AttendanceEngine(
        school_db, vectors_db, AttendanceConfig(consensus_frames=1)
    )

    t9 = datetime.combine(day, dtime(9, 20))
    # 09:20 -> 7-A sessiyasi: A tanildi, B (galereyada yo'q) tanilmaydi
    assert eng.observe(rid, a_emb, t9)["status"] == "present"
    assert eng.observe(rid, b_emb, t9) is None

    t10 = datetime.combine(day, dtime(10, 20))
    # 10:20 -> guruh 8-B ga almashdi (sessiya reset), B tanildi
    assert eng.observe(rid, b_emb, t10)["status"] == "present"

    assert school_db.get_attendance_summary(cid_a, eng._day)["present"] == 1
    assert school_db.get_attendance_summary(cid_b, eng._day)["present"] == 1


def test_engine_holiday_gate(school_db, vectors_db):
    """Bayram kunida dars bo'lsa ham hech narsa yozilmaydi."""
    now = datetime.combine(date.today(), dtime(9, 0))
    cid, rid, roster = _setup_class_with_lesson(school_db, now)
    emb = _unit(np.random.default_rng(20).standard_normal(128))
    vectors_db.upsert(roster[0]["student_code"], emb)

    # Nazorat: bayramsiz - dars bor
    eng1 = AttendanceEngine(school_db, vectors_db,
                            AttendanceConfig(consensus_frames=1))
    assert eng1.is_recording(rid, now) is True

    # Bugunni bayram qilamiz -> engine __init__ keshlaydi
    school_db.add_holiday(date.today().isoformat(), "", "Test bayram")
    eng = AttendanceEngine(school_db, vectors_db,
                           AttendanceConfig(consensus_frames=1))
    assert eng.is_recording(rid, now) is False        # darvoza yopiq
    assert eng.current_lesson(rid, now) is None
    assert eng.observe(rid, emb, now) is None          # hech narsa
    assert school_db.get_attendance_summary(cid, eng._day)["present"] == 0


def test_engine_class_complete(school_db, vectors_db):
    """Galereyadagi hamma o'quvchi belgilangach is_class_complete True."""
    now = datetime.combine(date.today(), dtime(9, 0))
    school_db.save_settings({"school_code": "XOR-001"})
    cid = school_db.add_classroom("7-A")
    rid = school_db.get_classroom(cid).home_room_id
    wd = now.weekday() + 1
    school_db.add_lesson(cid, wd, 1, "08:00", "09:30", "Dars")
    for i in range(3):
        school_db.add_student(cid, f"O'quvchi {i}")
    roster = school_db.get_classroom_roster(cid)

    rng = np.random.default_rng(21)
    embs = {}
    for r in roster:
        e = _unit(rng.standard_normal(128))
        vectors_db.upsert(r["student_code"], e)
        embs[r["student_code"]] = e

    eng = AttendanceEngine(school_db, vectors_db,
                           AttendanceConfig(consensus_frames=1))
    # Hali hech kim belgilanmagan -> to'liq emas
    assert eng.is_class_complete(rid, now) is False
    # 2 tasi belgilandi - hali to'liq emas (3 dan 2)
    eng.observe(rid, embs[roster[0]["student_code"]], now)
    eng.observe(rid, embs[roster[1]["student_code"]], now)
    assert eng.is_class_complete(rid, now) is False
    # 3-chi ham -> 100% -> to'liq
    eng.observe(rid, embs[roster[2]["student_code"]], now)
    assert eng.is_class_complete(rid, now) is True
    assert school_db.get_attendance_summary(cid, eng._day)["present"] == 3


def test_engine_concurrent_observe_thread_safe(school_db, vectors_db):
    """
    Runner har kamerada thread ishlatadi va bitta engine'ni baham
    ko'radi. Ko'p thread bir vaqtda observe chaqirsa - poyga
    bo'lmasligi, barcha o'quvchilar to'g'ri present bo'lishi kerak.
    """
    now = datetime.combine(date.today(), dtime(9, 0))
    school_db.save_settings({"school_code": "XOR-001"})
    cid = school_db.add_classroom("7-A")
    rid = school_db.get_classroom(cid).home_room_id
    wd = now.weekday() + 1
    school_db.add_lesson(cid, wd, 1, "08:00", "09:30", "Matematika")

    n_students = 8
    for i in range(n_students):
        school_db.add_student(cid, f"O'quvchi {i}")
    roster = school_db.get_classroom_roster(cid)

    rng = np.random.default_rng(42)
    embs = {}
    for r in roster:
        e = _unit(rng.standard_normal(128))
        vectors_db.upsert(r["student_code"], e)
        embs[r["student_code"]] = e

    eng = AttendanceEngine(
        school_db, vectors_db, AttendanceConfig(consensus_frames=3)
    )

    errors = []

    def worker(code, emb):
        try:
            for _ in range(20):
                eng.observe(rid, emb, now)
                eng.stats()  # bir vaqtda o'qish ham xavfsiz bo'lsin
        except Exception as ex:  # noqa: BLE001
            errors.append(ex)

    threads = [
        threading.Thread(target=worker, args=(r["student_code"],
                                               embs[r["student_code"]]))
        for r in roster
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors, f"Thread xatolari: {errors}"
    # Barcha 8 o'quvchi present (poyga tufayli yo'qolish bo'lmasligi kerak)
    assert school_db.get_attendance_summary(cid, eng._day)["present"] == n_students
    assert len(eng.marked_today(rid)) == n_students
