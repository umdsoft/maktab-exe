"""
Jonli davomat (keldi-ketdi) testlari.

Qamrov:
    - record_recognition: birinchi (keldi) + keyingi (ketdi) yangilanish
    - noma'lum kod rad qilinadi
    - get_attendance_live snapshot
    - /api/classrooms/<cid>/attendance/live endpoint
    - SyncManager._record_attendance hook (offline/online/yo'q)
"""

import tempfile
from pathlib import Path
from unittest.mock import Mock

import pytest

from school.school_repository import SchoolRepository
from web.app import create_app

T1 = "2026-05-29T09:05:00+00:00"
T2 = "2026-05-29T14:30:00+00:00"


@pytest.fixture
def repo():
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
    app = create_app(str(repo.db_path), enable_security=False)
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def _make_student(repo):
    cid = repo.add_classroom("7-A")
    sid = repo.add_student(cid, "Aliyev Ali")
    code = repo.get_student(sid).student_code
    return cid, sid, code


# ---------------- record_recognition ----------------

def test_record_recognition_first_marks_arrival(repo):
    cid, sid, code = _make_student(repo)
    res = repo.record_recognition(code, ts=T1)
    assert res["success"] is True
    assert res["is_new"] is True
    assert res["student_id"] == sid
    assert res["arrived_at"] == T1
    assert res["left_at"] == T1

    # list_students endi 'present' + vaqtlarni ko'rsatadi
    students = repo.list_students(cid)
    s = next(x for x in students if x.id == sid)
    assert s.attendance == "present"
    assert s.arrived_at == T1
    assert s.left_at == T1


def test_record_recognition_second_updates_departure_only(repo):
    cid, sid, code = _make_student(repo)
    repo.record_recognition(code, ts=T1)
    res2 = repo.record_recognition(code, ts=T2)

    assert res2["is_new"] is False
    # arrived (keldi) o'zgarmaydi, left (ketdi) yangilanadi
    assert res2["arrived_at"] == T1
    assert res2["left_at"] == T2

    s = next(x for x in repo.list_students(cid) if x.id == sid)
    assert s.arrived_at == T1
    assert s.left_at == T2
    assert s.attendance == "present"


def test_record_recognition_unknown_code(repo):
    _make_student(repo)
    res = repo.record_recognition("NOSUCH-CODE-999")
    assert res["success"] is False
    assert "topilmadi" in res["error"].lower()


def test_record_recognition_empty_code(repo):
    res = repo.record_recognition("")
    assert res["success"] is False


# ---------------- get_attendance_live ----------------

def test_get_attendance_live_snapshot(repo):
    cid, sid, code = _make_student(repo)
    repo.record_recognition(code, ts=T1)
    snap = repo.get_attendance_live(cid)
    assert snap["summary"]["present"] == 1
    assert snap["server_time"]
    st = next(x for x in snap["students"] if x["id"] == sid)
    assert st["status"] == "present"
    assert st["arrived_at"] == T1


# ---------------- live endpoint ----------------

def test_live_endpoint_reflects_recognition(client, repo):
    cid, sid, code = _make_student(repo)
    repo.record_recognition(code, ts=T1)
    r = client.get(f"/api/classrooms/{cid}/attendance/live")
    assert r.status_code == 200
    body = r.get_json()
    assert body["success"] is True
    data = body["data"]
    assert data["summary"]["present"] == 1
    st = next(x for x in data["students"] if x["id"] == sid)
    assert st["status"] == "present"
    assert st["arrived_at"] == T1


def test_live_endpoint_missing_classroom(client):
    r = client.get("/api/classrooms/9999/attendance/live")
    assert r.status_code == 404


# ---------------- SyncManager hook ----------------

def _sync_manager(school_repo):
    from network.sync_manager import SyncManager
    return SyncManager(
        Mock(), Mock(), Mock(), Mock(), Mock(), school_repo=school_repo
    )


def test_sync_records_attendance_offline():
    from network.sync_manager import ProcessResult, SyncMode
    from recognition.offline_sface import RecognitionResult

    repo_mock = Mock()
    sm = _sync_manager(repo_mock)
    result = ProcessResult(
        uuid="u1", mode=SyncMode.OFFLINE,
        offline_result=RecognitionResult(person_id="XOR-042-001", confidence=0.9),
    )
    sm._record_attendance(result)
    repo_mock.record_recognition.assert_called_once_with("XOR-042-001")


def test_sync_records_attendance_online():
    from network.api_client import UploadResult
    from network.sync_manager import ProcessResult, SyncMode

    repo_mock = Mock()
    sm = _sync_manager(repo_mock)
    result = ProcessResult(
        uuid="u2", mode=SyncMode.ONLINE,
        server_result=UploadResult(uuid="u2", success=True, person_id="XOR-042-002"),
    )
    sm._record_attendance(result)
    repo_mock.record_recognition.assert_called_once_with("XOR-042-002")


def test_sync_no_person_id_no_record():
    from network.sync_manager import ProcessResult, SyncMode

    repo_mock = Mock()
    sm = _sync_manager(repo_mock)
    sm._record_attendance(ProcessResult(uuid="u3", mode=SyncMode.OFFLINE))
    repo_mock.record_recognition.assert_not_called()


def test_sync_no_repo_is_safe():
    from network.sync_manager import ProcessResult, SyncMode
    from recognition.offline_sface import RecognitionResult

    sm = _sync_manager(None)  # school_repo yo'q — xato bermasligi kerak
    sm._record_attendance(ProcessResult(
        uuid="u4", mode=SyncMode.OFFLINE,
        offline_result=RecognitionResult(person_id="X", confidence=0.5),
    ))  # exception bo'lmasligi kerak


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
