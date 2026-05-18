"""
SchoolRepository va Flask web app testlari.

Sinfxona -> Kamera / O'quvchi ierarxik model va REST API.
"""

import tempfile
from pathlib import Path

import pytest

from school.school_repository import (
    SchoolRepository, Classroom, Camera, Student, Mahalla, Teacher, Lesson,
    ATTENDANCE_PRESENT, ATTENDANCE_ABSENT, ATTENDANCE_NONE, WEEKDAYS,
)
from web.app import create_app


@pytest.fixture
def repo():
    """Test repository."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    r = SchoolRepository(db_path)
    yield r
    r.close()
    for s in ("", "-wal", "-shm"):
        try:
            Path(db_path + s).unlink(missing_ok=True)
        except PermissionError:
            pass


@pytest.fixture
def client(repo):
    """Flask test client (repo bilan)."""
    app = create_app(str(repo.db_path))
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


# =====================================================
# SchoolRepository - Sinfxona
# =====================================================

class TestClassroomCRUD:

    def test_add_and_get(self, repo):
        cid = repo.add_classroom("7-A", floor=2, capacity=28)
        assert cid > 0

        room = repo.get_classroom(cid)
        assert isinstance(room, Classroom)
        assert room.name == "7-A"
        assert room.floor == 2
        assert room.capacity == 28
        assert room.camera_count == 0
        assert room.student_count == 0

    def test_list_sorted(self, repo):
        repo.add_classroom("9-B", floor=2)
        repo.add_classroom("1-A", floor=1)
        rooms = repo.list_classrooms()
        assert len(rooms) == 2
        # floor ASC, name ASC
        assert rooms[0].name == "1-A"
        assert rooms[1].name == "9-B"

    def test_update(self, repo):
        cid = repo.add_classroom("7-A")
        assert repo.update_classroom(cid, "7-B", 3, 35) is True
        room = repo.get_classroom(cid)
        assert room.name == "7-B"
        assert room.floor == 3
        assert room.capacity == 35

    def test_delete(self, repo):
        cid = repo.add_classroom("7-A")
        assert repo.delete_classroom(cid) is True
        assert repo.get_classroom(cid) is None

    def test_get_nonexistent(self, repo):
        assert repo.get_classroom(9999) is None


# =====================================================
# SchoolRepository - Kamera
# =====================================================

class TestCameraCRUD:

    # Kamera SINF emas, sinfning uy XONASIga (home_room_id) bog'lanadi

    def test_add_camera_counts(self, repo):
        cid = repo.add_classroom("7-A")
        rid = repo.get_classroom(cid).home_room_id
        cam_id = repo.add_camera(rid, "Old", "rtsp://x")
        assert cam_id > 0

        room = repo.get_classroom(cid)
        assert room.camera_count == 1  # home_room bo'yicha sanaladi

    def test_list_cameras(self, repo):
        cid = repo.add_classroom("7-A")
        rid = repo.get_classroom(cid).home_room_id
        repo.add_camera(rid, "A", "rtsp://a")
        repo.add_camera(rid, "B", "rtsp://b")
        cams = repo.list_cameras(rid)
        assert len(cams) == 2
        assert all(isinstance(c, Camera) for c in cams)
        assert all(c.room_id == rid for c in cams)

    def test_update_delete_camera(self, repo):
        cid = repo.add_classroom("7-A")
        rid = repo.get_classroom(cid).home_room_id
        cam_id = repo.add_camera(rid, "Old", "rtsp://x")
        assert repo.update_camera(cam_id, "New", "rtsp://y") is True
        assert repo.list_cameras(rid)[0].name == "New"
        assert repo.delete_camera(cam_id) is True
        assert repo.list_cameras(rid) == []

    def test_get_camera(self, repo):
        cid = repo.add_classroom("7-A")
        rid = repo.get_classroom(cid).home_room_id
        cam_id = repo.add_camera(rid, "Old", "rtsp://x")
        cam = repo.get_camera(cam_id)
        assert cam is not None
        assert cam.id == cam_id
        assert cam.rtsp == "rtsp://x"
        assert cam.room_id == rid

    def test_get_camera_missing(self, repo):
        assert repo.get_camera(9999) is None

    def test_stream_missing_camera_404(self, client):
        # Mavjud bo'lmagan kamera - cv2 chaqirilmaydi, 404
        r = client.get("/api/cameras/9999/stream")
        assert r.status_code == 404


# =====================================================
# SchoolRepository - O'quvchi
# =====================================================

class TestStudentCRUD:

    def test_add_student_counts(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Aliyev Ali")
        assert sid > 0
        assert repo.get_classroom(cid).student_count == 1

    def test_flags(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Aliyev Ali")

        s = repo.list_students(cid)[0]
        assert s.has_photo is False
        assert s.has_vector is False

        repo.set_student_flags(sid, has_photo=True, has_vector=True)
        s = repo.list_students(cid)[0]
        assert s.has_photo is True
        assert s.has_vector is True

    def test_list_sorted_by_name(self, repo):
        cid = repo.add_classroom("7-A")
        repo.add_student(cid, "Bobur")
        repo.add_student(cid, "Akmal")
        names = [s.full_name for s in repo.list_students(cid)]
        assert names == ["Akmal", "Bobur"]

    def test_phone_optional_default_empty(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        assert repo.get_student(sid).phone == ""

    def test_phone_saved(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali", phone="+998901234567")
        assert repo.get_student(sid).phone == "+998901234567"

    def test_phone_updated(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        s = repo.get_student(sid)
        repo.update_student(sid, s.student_code, "Ali Updated", "+998900000000")
        s2 = repo.get_student(sid)
        assert s2.phone == "+998900000000"
        assert s2.full_name == "Ali Updated"

    def test_phone_in_list(self, repo):
        cid = repo.add_classroom("7-A")
        repo.add_student(cid, "Ali", phone="+998911112233")
        assert repo.list_students(cid)[0].phone == "+998911112233"

    def test_phone_api_optional(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        # telefon yubormaymiz - baribir ishlaydi
        r = client.post(f"/api/classrooms/{cid}/students",
                        json={"full_name": "Ali"})
        assert r.status_code == 200

    def test_phone_api_saved(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        r = client.post(f"/api/classrooms/{cid}/students",
                        json={"full_name": "Ali", "phone": "+998901112233"})
        sid = r.get_json()["data"]["id"]
        repo = client.application.config["REPO"]
        assert repo.get_student(sid).phone == "+998901112233"


class TestMahalla:
    """Mahalla CRUD va tuman bo'yicha filtr."""

    def test_add_and_list(self, repo):
        repo.add_mahalla("Urganch", "Gulobod MFY")
        repo.add_mahalla("Urganch", "Bog'obod MFY")
        items = repo.list_mahallas("Urganch")
        assert len(items) == 2
        assert all(isinstance(m, Mahalla) for m in items)
        # alifbo tartibida
        assert items[0].name == "Bog'obod MFY"

    def test_district_filter(self, repo):
        repo.add_mahalla("Urganch", "A MFY")
        repo.add_mahalla("Xiva", "B MFY")
        assert len(repo.list_mahallas("Urganch")) == 1
        assert len(repo.list_mahallas("Xiva")) == 1
        assert len(repo.list_mahallas()) == 2  # barchasi

    def test_duplicate_rejected(self, repo):
        assert repo.add_mahalla("Urganch", "Bir MFY") > 0
        assert repo.add_mahalla("Urganch", "Bir MFY") < 0  # UNIQUE

    def test_same_name_different_district_ok(self, repo):
        assert repo.add_mahalla("Urganch", "Markaz") > 0
        assert repo.add_mahalla("Xiva", "Markaz") > 0

    def test_delete(self, repo):
        mid = repo.add_mahalla("Urganch", "O'chiriladi")
        assert repo.delete_mahalla(mid) is True
        assert repo.list_mahallas("Urganch") == []

    def test_student_mahalla_saved(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali", mahalla="Gulobod MFY")
        assert repo.get_student(sid).mahalla == "Gulobod MFY"

    def test_student_mahalla_in_list(self, repo):
        cid = repo.add_classroom("7-A")
        repo.add_student(cid, "Ali", mahalla="Bog'obod MFY")
        assert repo.list_students(cid)[0].mahalla == "Bog'obod MFY"

    def test_student_mahalla_updated(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        s = repo.get_student(sid)
        repo.update_student(sid, s.student_code, "Ali", "", "Yangi MFY")
        assert repo.get_student(sid).mahalla == "Yangi MFY"

    def test_api_list_uses_settings_district(self, client):
        client.put("/api/settings", json={
            "school_name": "T", "school_code": "X", "district": "Urganch"
        })
        client.post("/api/mahallas", json={"name": "Gulobod MFY"})
        r = client.get("/api/mahallas")
        body = r.get_json()
        assert body["success"] is True
        assert body["district"] == "Urganch"
        assert len(body["data"]) == 1

    def test_api_add_requires_district(self, client):
        # Tuman sozlanmagan - mahalla qo'shilmaydi
        r = client.post("/api/mahallas", json={"name": "X MFY"})
        assert r.status_code == 400

    def test_api_delete(self, client):
        client.put("/api/settings", json={
            "school_name": "T", "school_code": "X", "district": "Xiva"
        })
        mid = client.post("/api/mahallas", json={"name": "A MFY"}) \
            .get_json()["data"]["id"]
        r = client.delete(f"/api/mahallas/{mid}")
        assert r.get_json()["success"] is True


class TestTeacher:
    """O'qituvchi CRUD va sinf rahbari bog'lanishi."""

    def test_add_and_get(self, repo):
        tid = repo.add_teacher("Karimov Karim", subject="Matematika",
                                gender="male", birth_date="1985-03-12")
        t = repo.get_teacher(tid)
        assert isinstance(t, Teacher)
        assert t.full_name == "Karimov Karim"
        assert t.subject == "Matematika"
        assert t.gender == "male"
        assert t.birth_date == "1985-03-12"

    def test_list_sorted(self, repo):
        repo.add_teacher("Bobur")
        repo.add_teacher("Akmal")
        names = [t.full_name for t in repo.list_teachers()]
        assert names == ["Akmal", "Bobur"]

    def test_update(self, repo):
        tid = repo.add_teacher("Eski")
        assert repo.update_teacher(tid, "Yangi", subject="Fizika") is True
        t = repo.get_teacher(tid)
        assert t.full_name == "Yangi"
        assert t.subject == "Fizika"

    def test_delete(self, repo):
        tid = repo.add_teacher("O'chiriladi")
        assert repo.delete_teacher(tid) is True
        assert repo.get_teacher(tid) is None

    def test_classroom_homeroom_teacher(self, repo):
        tid = repo.add_teacher("Sinf Rahbar")
        cid = repo.add_classroom("7-A", teacher_id=tid)
        c = repo.get_classroom(cid)
        assert c.teacher_id == tid
        assert c.teacher_name == "Sinf Rahbar"

    def test_classroom_no_teacher(self, repo):
        cid = repo.add_classroom("7-A")
        c = repo.get_classroom(cid)
        assert c.teacher_id is None
        assert c.teacher_name == ""

    def test_update_classroom_teacher(self, repo):
        cid = repo.add_classroom("7-A")
        tid = repo.add_teacher("Rahbar")
        assert repo.update_classroom(cid, "7-A", 1, 30, tid) is True
        assert repo.get_classroom(cid).teacher_name == "Rahbar"

    def test_delete_teacher_nulls_classroom(self, repo):
        tid = repo.add_teacher("Rahbar")
        cid = repo.add_classroom("7-A", teacher_id=tid)
        assert repo.get_classroom(cid).teacher_id == tid

        repo.delete_teacher(tid)
        c = repo.get_classroom(cid)
        assert c.teacher_id is None
        assert c.teacher_name == ""
        # sinfxona o'zi saqlanadi
        assert c.name == "7-A"

    def test_empty_teacher_id_is_none(self, repo):
        cid = repo.add_classroom("7-A", teacher_id="")
        assert repo.get_classroom(cid).teacher_id is None
        cid2 = repo.add_classroom("7-B", teacher_id="0")
        assert repo.get_classroom(cid2).teacher_id is None

    def test_list_classrooms_includes_teacher(self, repo):
        tid = repo.add_teacher("Rahbar")
        repo.add_classroom("7-A", teacher_id=tid)
        rooms = repo.list_classrooms()
        assert rooms[0].teacher_name == "Rahbar"

    def test_stats_teachers(self, repo):
        repo.add_teacher("A")
        repo.add_teacher("B")
        assert repo.get_stats()["teachers"] == 2

    # ---- API ----

    def test_api_teacher_lifecycle(self, client):
        r = client.post("/api/teachers", json={
            "full_name": "Karimov", "subject": "Matematika"
        })
        assert r.status_code == 200
        tid = r.get_json()["data"]["id"]

        r = client.get("/api/teachers")
        assert len(r.get_json()["data"]) == 1

        r = client.put(f"/api/teachers/{tid}", json={"full_name": "Yangi"})
        assert r.get_json()["success"] is True

        r = client.delete(f"/api/teachers/{tid}")
        assert r.get_json()["success"] is True

    def test_api_teacher_requires_name(self, client):
        r = client.post("/api/teachers", json={"subject": "X"})
        assert r.status_code == 400

    def test_api_classroom_with_teacher(self, client):
        tid = client.post("/api/teachers", json={"full_name": "Rahbar"}) \
            .get_json()["data"]["id"]
        r = client.post("/api/classrooms", json={
            "name": "7-A", "teacher_id": tid
        })
        assert r.status_code == 200

    def test_teachers_page(self, client):
        r = client.get("/teachers")
        assert r.status_code == 200
        assert "qituvchilar".encode() in r.data


class TestStudentExtraFields:
    """O'quvchi jinsi va tug'ilgan sana."""

    def test_gender_birthdate_saved(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali", gender="male",
                               birth_date="2012-09-01")
        s = repo.get_student(sid)
        assert s.gender == "male"
        assert s.birth_date == "2012-09-01"

    def test_defaults_empty(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        s = repo.get_student(sid)
        assert s.gender == ""
        assert s.birth_date == ""

    def test_update_gender_birthdate(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        s = repo.get_student(sid)
        repo.update_student(sid, s.student_code, "Ali", "", "",
                            "female", "2013-01-15")
        s2 = repo.get_student(sid)
        assert s2.gender == "female"
        assert s2.birth_date == "2013-01-15"

    def test_in_list(self, repo):
        cid = repo.add_classroom("7-A")
        repo.add_student(cid, "Ali", gender="male", birth_date="2012-01-01")
        s = repo.list_students(cid)[0]
        assert s.gender == "male"
        assert s.birth_date == "2012-01-01"

    def test_api_student_gender_birthdate(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        r = client.post(f"/api/classrooms/{cid}/students", json={
            "full_name": "Ali", "gender": "male", "birth_date": "2012-05-05"
        })
        sid = r.get_json()["data"]["id"]
        repo = client.application.config["REPO"]
        s = repo.get_student(sid)
        assert s.gender == "male"
        assert s.birth_date == "2012-05-05"


class TestSchedule:
    """Dars jadvali (lessons) CRUD va agent recording-windows."""

    def test_add_and_list(self, repo):
        cid = repo.add_classroom("7-A")
        repo.add_lesson(cid, 1, 1, "08:00", "08:45", "Matematika")
        repo.add_lesson(cid, 1, 2, "08:55", "09:40", "Fizika")
        repo.add_lesson(cid, 3, 1, "08:00", "08:45", "Tarix")
        ls = repo.list_lessons(cid)
        assert len(ls) == 3
        assert all(isinstance(x, Lesson) for x in ls)
        # weekday, period bo'yicha tartib
        assert ls[0].weekday == 1 and ls[0].period == 1
        assert ls[0].weekday_name == "Dushanba"

    def test_update_delete(self, repo):
        cid = repo.add_classroom("7-A")
        lid = repo.add_lesson(cid, 1, 1, "08:00", "08:45", "Eski")
        assert repo.update_lesson(lid, 2, 3, "10:00", "10:45", "Yangi") is True
        l = repo.get_lesson(lid)
        assert l.weekday == 2 and l.period == 3 and l.subject == "Yangi"
        assert repo.delete_lesson(lid) is True
        assert repo.get_lesson(lid) is None

    def test_cascade_on_classroom_delete(self, repo):
        cid = repo.add_classroom("7-A")
        repo.add_lesson(cid, 1, 1, "08:00", "08:45")
        repo.delete_classroom(cid)
        assert repo.list_lessons(cid) == []

    def test_recording_windows(self, repo):
        cid = repo.add_classroom("7-A")
        repo.add_lesson(cid, 1, 2, "08:55", "09:40", "Fizika")
        repo.add_lesson(cid, 1, 1, "08:00", "08:45", "Matematika")
        repo.add_lesson(cid, 2, 1, "08:00", "08:45", "Tarix")

        win = repo.get_recording_windows(cid, 1)
        assert len(win) == 2
        # start_time bo'yicha tartiblangan
        assert win[0]["start"] == "08:00"
        assert win[1]["start"] == "08:55"
        # boshqa kun
        assert len(repo.get_recording_windows(cid, 2)) == 1
        assert len(repo.get_recording_windows(cid, 5)) == 0

    def test_schedule_period(self, repo):
        cid = repo.add_classroom("7-A")
        assert repo.set_schedule_period(cid, "2026-01-01", "2026-06-30") is True
        c = repo.get_classroom(cid)
        assert c.schedule_from == "2026-01-01"
        assert c.schedule_to == "2026-06-30"

    # ---- API ----

    def test_api_lesson_lifecycle(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        r = client.post(f"/api/classrooms/{cid}/lessons", json={
            "weekday": 1, "period": 1,
            "start_time": "08:00", "end_time": "08:45",
            "subject": "Matematika"
        })
        assert r.status_code == 200
        lid = r.get_json()["data"]["id"]

        r = client.put(f"/api/lessons/{lid}", json={
            "weekday": 2, "period": 2,
            "start_time": "09:00", "end_time": "09:45"
        })
        assert r.get_json()["success"] is True

        r = client.delete(f"/api/lessons/{lid}")
        assert r.get_json()["success"] is True

    def test_api_lesson_requires_fields(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        r = client.post(f"/api/classrooms/{cid}/lessons",
                        json={"weekday": 1})
        assert r.status_code == 400

    def test_api_recording_windows(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        client.post(f"/api/classrooms/{cid}/lessons", json={
            "weekday": 3, "period": 1,
            "start_time": "08:00", "end_time": "08:45"
        })
        r = client.get(f"/api/classrooms/{cid}/recording-windows?weekday=3")
        body = r.get_json()
        assert body["success"] is True
        assert body["count"] == 1
        assert body["data"][0]["start"] == "08:00"

    def test_api_schedule_period(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        r = client.put(f"/api/classrooms/{cid}/schedule-period", json={
            "valid_from": "2026-01-01", "valid_to": "2026-06-30"
        })
        assert r.get_json()["success"] is True

    def test_schedule_page(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        r = client.get(f"/classroom/{cid}/schedule")
        assert r.status_code == 200
        assert "Dushanba".encode() in r.data
        assert "jadval".encode() in r.data

    def test_lesson_with_teacher(self, repo):
        cid = repo.add_classroom("7-A")
        tid = repo.add_teacher("Karimov", subject="Matematika")
        lid = repo.add_lesson(cid, 1, 1, "08:00", "08:45",
                              "Matematika", teacher_id=tid)
        l = repo.get_lesson(lid)
        assert l.teacher_id == tid
        assert l.teacher_name == "Karimov"
        # ro'yxatda ham nom keladi
        assert repo.list_lessons(cid)[0].teacher_name == "Karimov"

    def test_lesson_teacher_optional(self, repo):
        cid = repo.add_classroom("7-A")
        lid = repo.add_lesson(cid, 1, 1, "08:00", "08:45", "Tarix")
        l = repo.get_lesson(lid)
        assert l.teacher_id is None
        assert l.teacher_name == ""

    def test_delete_teacher_nulls_lesson(self, repo):
        cid = repo.add_classroom("7-A")
        tid = repo.add_teacher("Karimov")
        lid = repo.add_lesson(cid, 1, 1, "08:00", "08:45",
                              "Fan", teacher_id=tid)
        repo.delete_teacher(tid)
        l = repo.get_lesson(lid)
        # dars saqlanadi, o'qituvchi bo'shaydi
        assert l is not None
        assert l.teacher_id is None
        assert l.teacher_name == ""

    def test_recording_windows_has_teacher(self, repo):
        cid = repo.add_classroom("7-A")
        tid = repo.add_teacher("Karimov")
        repo.add_lesson(cid, 1, 1, "08:00", "08:45", "Mat", teacher_id=tid)
        win = repo.get_recording_windows(cid, 1)
        assert win[0]["teacher"] == "Karimov"

    def test_schedule_summaries(self, repo):
        c1 = repo.add_classroom("7-A")
        repo.add_classroom("8-B")
        repo.add_lesson(c1, 1, 1, "08:00", "08:45")
        repo.add_lesson(c1, 2, 1, "08:00", "08:45")
        repo.set_schedule_period(c1, "2026-01-01", "2026-06-30")

        s = repo.get_schedule_summaries()
        assert len(s) == 2
        a = next(x for x in s if x["name"] == "7-A")
        assert a["lesson_count"] == 2
        assert a["day_count"] == 2
        assert a["schedule_from"] == "2026-01-01"
        b = next(x for x in s if x["name"] == "8-B")
        assert b["lesson_count"] == 0

    def test_api_lesson_with_teacher(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        tid = client.post("/api/teachers", json={"full_name": "Karimov"}) \
            .get_json()["data"]["id"]
        r = client.post(f"/api/classrooms/{cid}/lessons", json={
            "weekday": 1, "period": 1,
            "start_time": "08:00", "end_time": "08:45",
            "subject": "Matematika", "teacher_id": tid
        })
        assert r.status_code == 200
        repo = client.application.config["REPO"]
        lid = r.get_json()["data"]["id"]
        assert repo.get_lesson(lid).teacher_id == tid

    def test_schedules_overview_page(self, client):
        client.post("/api/classrooms", json={"name": "7-A"})
        r = client.get("/schedules")
        assert r.status_code == 200
        assert "Dars jadvali".encode() in r.data
        assert "7-A".encode() in r.data


class TestPagesWithTeachers:
    """
    Regressiya: o'qituvchi mavjud bo'lganda sahifalar render bo'lishi.

    Ilgari teachers|map(attribute='to_dict') metod obyektini qaytarib,
    tojson xato berardi (500). Endi route dict ro'yxatini uzatadi.
    """

    def test_dashboard_with_teacher(self, client):
        client.post("/api/teachers", json={
            "full_name": "Karimov Karim", "subject": "Matematika"
        })
        r = client.get("/")
        assert r.status_code == 200
        assert "Karimov".encode() in r.data  # TEACHERS JS const'da

    def test_classrooms_page_with_teacher(self, client):
        client.post("/api/teachers", json={"full_name": "Aliyev Ali"})
        client.post("/api/classrooms", json={"name": "7-A"})
        r = client.get("/classrooms")
        assert r.status_code == 200
        assert "Aliyev".encode() in r.data

    def test_schedule_page_with_teacher(self, client):
        client.post("/api/teachers", json={"full_name": "Valiyev Vali"})
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        r = client.get(f"/classroom/{cid}/schedule")
        assert r.status_code == 200
        assert "Valiyev".encode() in r.data

    def test_teachers_page_with_teacher(self, client):
        client.post("/api/teachers", json={
            "full_name": "Rustamov Rustam", "subject": "Fizika"
        })
        r = client.get("/teachers")
        assert r.status_code == 200
        assert "Rustamov Rustam".encode() in r.data
        assert "Fizika".encode() in r.data


class TestMigration:
    """Eski bazaga phone ustuni migratsiyasi."""

    def test_phone_migration_preserves_data(self):
        import sqlite3
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name

        # Eski sxema (phone YO'Q) + bir yozuv
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE classrooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL, floor INTEGER, capacity INTEGER,
                created_at TEXT NOT NULL);
            CREATE TABLE students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                classroom_id INTEGER NOT NULL,
                student_code TEXT NOT NULL, full_name TEXT NOT NULL,
                has_photo INTEGER DEFAULT 0, has_vector INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL);
            INSERT INTO classrooms (name, floor, capacity, created_at)
                VALUES ('Eski', 1, 30, '2026-01-01');
            INSERT INTO students
                (classroom_id, student_code, full_name, updated_at)
                VALUES (1, 'OLD-1', 'Eski O''quvchi', '2026-01-01');
        """)
        conn.commit()
        conn.close()

        # SchoolRepository ochilganda migratsiya ishlaydi
        repo = SchoolRepository(db_path)
        try:
            students = repo.list_students(1)
            assert len(students) == 1
            assert students[0].full_name == "Eski O'quvchi"
            assert students[0].phone == ""  # migratsiya default

            # Yangi telefon yozish ham ishlaydi
            sid = students[0].id
            repo.update_student(sid, "OLD-1", "Yangilangan", "+998901234567")
            assert repo.get_student(sid).phone == "+998901234567"
        finally:
            repo.close()
            for s in ("", "-wal", "-shm"):
                try:
                    Path(db_path + s).unlink(missing_ok=True)
                except PermissionError:
                    pass


class TestStudentCode:
    """O'quvchi kodi avtomatik generatsiyasi."""

    def test_auto_code_format(self, repo):
        repo.save_settings({
            "school_name": "Test", "school_code": "XOR-042",
            "district": "Urganch",
        })
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Aliyev Ali")
        s = repo.get_student(sid)
        # URG (tuman3) + XOR042 (maktab) + -NNNN (id)
        assert s.student_code == f"URGXOR042-{sid:04d}"

    def test_auto_code_no_district(self, repo):
        repo.save_settings({
            "school_name": "Test", "school_code": "XOR-042",
        })
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        s = repo.get_student(sid)
        assert s.student_code == f"XOR042-{sid:04d}"

    def test_auto_code_fallback(self, repo):
        # Sozlama yo'q - MKT prefiks
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        s = repo.get_student(sid)
        assert s.student_code.startswith("MKT-")

    def test_codes_unique(self, repo):
        cid = repo.add_classroom("7-A")
        s1 = repo.get_student(repo.add_student(cid, "A"))
        s2 = repo.get_student(repo.add_student(cid, "B"))
        assert s1.student_code != s2.student_code

    def test_explicit_code_preserved(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali", student_code="CUSTOM-1")
        assert repo.get_student(sid).student_code == "CUSTOM-1"

    def test_api_returns_generated_code(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        r = client.post(f"/api/classrooms/{cid}/students",
                         json={"full_name": "Aliyev Ali"})
        body = r.get_json()
        assert body["success"] is True
        assert body["data"]["student_code"]  # bo'sh emas

    def test_api_no_code_required(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        # student_code yubormaymiz - faqat full_name
        r = client.post(f"/api/classrooms/{cid}/students",
                         json={"full_name": "Bobur"})
        assert r.status_code == 200


class TestStudentPhoto:
    """O'quvchi rasmini yuklash."""

    def test_upload_photo(self, client, tmp_path):
        import io
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        sid = client.post(f"/api/classrooms/{cid}/students",
                          json={"full_name": "Ali"}).get_json()["data"]["id"]

        # Kichik JPEG bayt
        import numpy as np, cv2
        img = np.zeros((50, 50, 3), np.uint8)
        ok, buf = cv2.imencode(".jpg", img)
        data = {"photo": (io.BytesIO(buf.tobytes()), "test.jpg")}

        r = client.post(f"/api/students/{sid}/photo",
                        data=data, content_type="multipart/form-data")
        assert r.status_code == 200
        assert r.get_json()["success"] is True

        # has_photo True bo'ldi
        r2 = client.get(f"/api/students/{sid}/photo")
        assert r2.status_code == 200

    def test_upload_no_file(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        sid = client.post(f"/api/classrooms/{cid}/students",
                          json={"full_name": "Ali"}).get_json()["data"]["id"]
        r = client.post(f"/api/students/{sid}/photo",
                        data={}, content_type="multipart/form-data")
        assert r.status_code == 400

    def test_photo_missing_student(self, client):
        r = client.get("/api/students/9999/photo")
        assert r.status_code == 404


# =====================================================
# Foreign key CASCADE
# =====================================================

class TestCascade:

    def test_delete_classroom_cascades_students(self, repo):
        cid = repo.add_classroom("7-A")
        repo.add_student(cid, "Ali")

        assert repo.delete_classroom(cid) is True
        # O'quvchilar cascade o'chadi (FK classrooms)
        assert repo.list_students(cid) == []

    def test_delete_classroom_keeps_room_and_cameras(self, repo):
        # Xona SINF'dan ALOHIDA - sinf o'chsa ham xona/kamera qoladi
        # (yil almashinuvi: kogorta o'zgaradi, fizik xona turaveradi)
        cid = repo.add_classroom("7-A")
        rid = repo.get_classroom(cid).home_room_id
        repo.add_camera(rid, "Cam", "rtsp://x")

        assert repo.delete_classroom(cid) is True
        assert repo.get_room(rid) is not None
        assert len(repo.list_cameras(rid)) == 1


# =====================================================
# Flask REST API
# =====================================================

class TestSettingsAndStats:

    def test_default_settings(self, repo):
        s = repo.get_settings()
        assert s["region"] == "Xorazm viloyati"
        assert s["school_name"] == ""

    def test_save_and_get_settings(self, repo):
        assert repo.save_settings({
            "school_name": "42-maktab",
            "school_code": "XOR-042",
            "district": "Urganch",
        }) is True
        s = repo.get_settings()
        assert s["school_name"] == "42-maktab"
        assert s["school_code"] == "XOR-042"
        assert s["district"] == "Urganch"

    def test_settings_ignores_unknown_keys(self, repo):
        repo.save_settings({"school_name": "X", "hacker_key": "evil"})
        s = repo.get_settings()
        assert "hacker_key" not in s

    def test_settings_upsert(self, repo):
        repo.save_settings({"school_name": "Eski"})
        repo.save_settings({"school_name": "Yangi"})
        assert repo.get_settings()["school_name"] == "Yangi"

    def test_stats_aggregate(self, repo):
        cid = repo.add_classroom("7-A")
        rid = repo.get_classroom(cid).home_room_id
        repo.add_camera(rid, "C", "rtsp://x")
        sid = repo.add_student(cid, "Ali")
        repo.set_student_flags(sid, has_photo=True, has_vector=True)

        st = repo.get_stats()
        assert st["classrooms"] == 1
        assert st["rooms"] == 1  # sinf uchun avto uy xonasi
        assert st["cameras"] == 1
        assert st["students"] == 1
        assert st["students_with_vector"] == 1
        assert st["students_with_photo"] == 1

    def test_stats_empty(self, repo):
        st = repo.get_stats()
        assert st["classrooms"] == 0
        assert st["students_with_vector"] == 0


class TestAttendance:

    def test_default_attendance_none(self, repo):
        cid = repo.add_classroom("7-A")
        repo.add_student(cid, "Ali")
        s = repo.list_students(cid)[0]
        assert s.attendance == ATTENDANCE_NONE

    def test_set_present(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        assert repo.set_attendance(sid, ATTENDANCE_PRESENT) is True
        assert repo.list_students(cid)[0].attendance == ATTENDANCE_PRESENT

    def test_toggle_to_none_removes(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        repo.set_attendance(sid, ATTENDANCE_PRESENT)
        repo.set_attendance(sid, ATTENDANCE_NONE)
        assert repo.list_students(cid)[0].attendance == ATTENDANCE_NONE

    def test_invalid_status_rejected(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        assert repo.set_attendance(sid, "hacked") is False

    def test_upsert_same_day(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        repo.set_attendance(sid, ATTENDANCE_PRESENT)
        repo.set_attendance(sid, ATTENDANCE_ABSENT)
        assert repo.list_students(cid)[0].attendance == ATTENDANCE_ABSENT

    def test_summary(self, repo):
        cid = repo.add_classroom("7-A")
        s1 = repo.add_student(cid, "A")
        s2 = repo.add_student(cid, "B")
        repo.add_student(cid, "C")
        repo.set_attendance(s1, ATTENDANCE_PRESENT)
        repo.set_attendance(s2, ATTENDANCE_ABSENT)

        summary = repo.get_attendance_summary(cid)
        assert summary["present"] == 1
        assert summary["absent"] == 1
        assert summary["unmarked"] == 1
        assert summary["total"] == 3

    def test_stats_present_today(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        repo.set_attendance(sid, ATTENDANCE_PRESENT)
        assert repo.get_stats()["present_today"] == 1

    def test_cascade_deletes_attendance(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        repo.set_attendance(sid, ATTENDANCE_PRESENT)
        repo.delete_classroom(cid)
        # attendance ham CASCADE bilan o'chgan
        row = repo.fetch_one(
            "SELECT COUNT(*) AS c FROM attendance WHERE student_id = ?", (sid,)
        )
        assert row["c"] == 0

    def test_attendance_api(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        sid = client.post(f"/api/classrooms/{cid}/students", json={
            "student_code": "S1", "full_name": "Ali"
        }).get_json()["data"]["id"]

        r = client.put(f"/api/students/{sid}/attendance",
                        json={"status": "present"})
        assert r.get_json()["success"] is True

        r = client.put(f"/api/students/{sid}/attendance",
                        json={"status": "invalid"})
        assert r.status_code == 400


class TestWebAPI:

    def test_dashboard_page(self, client):
        r = client.get("/")
        assert r.status_code == 200
        assert "Dashboard".encode() in r.data

    def test_classrooms_page(self, client):
        r = client.get("/classrooms")
        assert r.status_code == 200
        assert "Sinfxonalar".encode() in r.data

    def test_stats_api(self, client):
        r = client.get("/api/stats")
        assert r.status_code == 200
        assert r.get_json()["data"]["classrooms"] == 0

    def test_settings_api_get_put(self, client):
        r = client.put("/api/settings", json={
            "school_name": "Test maktab", "school_code": "XOR-001"
        })
        assert r.get_json()["success"] is True

        r = client.get("/api/settings")
        assert r.get_json()["data"]["school_name"] == "Test maktab"

    def test_settings_api_requires_name(self, client):
        r = client.put("/api/settings", json={"school_code": "X"})
        assert r.status_code == 400

    def test_create_classroom_api(self, client):
        r = client.post("/api/classrooms", json={
            "name": "7-A", "floor": 2, "capacity": 30
        })
        assert r.status_code == 200
        body = r.get_json()
        assert body["success"] is True
        assert body["data"]["id"] > 0

    def test_create_classroom_missing_field(self, client):
        r = client.post("/api/classrooms", json={"floor": 1})
        assert r.status_code == 400
        assert r.get_json()["success"] is False

    def test_classroom_detail_page(self, client):
        cr = client.post("/api/classrooms", json={"name": "7-A"})
        cid = cr.get_json()["data"]["id"]
        r = client.get(f"/classroom/{cid}")
        assert r.status_code == 200
        assert "7-A".encode() in r.data

    def test_classroom_detail_with_date(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        sid = client.post(f"/api/classrooms/{cid}/students",
                          json={"full_name": "Ali"}).get_json()["data"]["id"]
        # O'tgan sana uchun davomat belgilash
        client.put(f"/api/students/{sid}/attendance",
                   json={"status": "present", "day": "2026-01-15"})
        # O'sha sana sahifasi - 1 ta keldi
        r = client.get(f"/classroom/{cid}?date=2026-01-15")
        assert r.status_code == 200
        # Bugungi sahifa - 0 keldi (boshqa kun)
        r2 = client.get(f"/classroom/{cid}")
        assert r2.status_code == 200

    def test_student_profile_page(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        sid = client.post(f"/api/classrooms/{cid}/students",
                          json={"full_name": "Aliyev Ali"}) \
            .get_json()["data"]["id"]
        r = client.get(f"/student/{sid}")
        assert r.status_code == 200
        assert "Aliyev Ali".encode() in r.data

    def test_student_profile_missing_redirects(self, client):
        r = client.get("/student/9999")
        assert r.status_code == 302

    def test_student_profile_with_history_renders(self, client):
        # Davomat tarixi bo'lganda Jinja selectattr yo'li ishlashi
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        sid = client.post(f"/api/classrooms/{cid}/students",
                          json={"full_name": "Ali"}).get_json()["data"]["id"]
        repo = client.application.config["REPO"]
        import datetime as _dt
        today = _dt.date.today().isoformat()
        repo.set_attendance(sid, ATTENDANCE_PRESENT, today)
        repo.set_attendance(sid, ATTENDANCE_ABSENT, "2026-01-10")
        r = client.get(f"/student/{sid}")
        assert r.status_code == 200
        # bugungi davomat 'Keldi' (today_status selectattr orqali)
        assert "Keldi".encode() in r.data

    def test_student_attendance_history(self, repo):
        cid = repo.add_classroom("7-A")
        sid = repo.add_student(cid, "Ali")
        repo.set_attendance(sid, ATTENDANCE_PRESENT, "2026-01-10")
        repo.set_attendance(sid, ATTENDANCE_ABSENT, "2026-01-11")
        hist = repo.get_student_attendance(sid, 10)
        assert len(hist) == 2
        # yangi -> eski
        assert hist[0]["day"] == "2026-01-11"
        stats = repo.get_student_attendance_stats(sid)
        assert stats["present"] == 1
        assert stats["absent"] == 1

    def test_classroom_detail_bad_date_fallback(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        # Noto'g'ri sana - bugunga tushadi (xato bermaydi)
        r = client.get(f"/classroom/{cid}?date=not-a-date")
        assert r.status_code == 200

    def test_camera_lifecycle_api(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]

        # Qo'shish
        r = client.post(f"/api/classrooms/{cid}/cameras", json={
            "name": "Old", "rtsp": "rtsp://x"
        })
        assert r.status_code == 200
        cam_id = r.get_json()["data"]["id"]

        # Yangilash
        r = client.put(f"/api/cameras/{cam_id}", json={
            "name": "Yangi", "rtsp": "rtsp://y"
        })
        assert r.get_json()["success"] is True

        # O'chirish
        r = client.delete(f"/api/cameras/{cam_id}")
        assert r.get_json()["success"] is True

    def test_student_lifecycle_api(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]

        r = client.post(f"/api/classrooms/{cid}/students", json={
            "student_code": "STU001", "full_name": "Aliyev Ali"
        })
        assert r.status_code == 200
        sid = r.get_json()["data"]["id"]

        r = client.delete(f"/api/students/{sid}")
        assert r.get_json()["success"] is True

    def test_add_camera_to_missing_classroom(self, client):
        r = client.post("/api/classrooms/9999/cameras", json={
            "name": "X", "rtsp": "rtsp://x"
        })
        assert r.status_code == 404

    def test_delete_classroom_api(self, client):
        cid = client.post("/api/classrooms", json={"name": "7-A"}) \
            .get_json()["data"]["id"]
        r = client.delete(f"/api/classrooms/{cid}")
        assert r.get_json()["success"] is True
        # Endi topilmaydi
        r = client.get(f"/classroom/{cid}")
        assert r.status_code == 302  # index'ga redirect
