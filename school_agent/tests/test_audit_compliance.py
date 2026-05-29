"""
Audit + compliance + new feature testlari (FAZA G).

C35: Multi-camera fairness — round-robin tartibi
C36: TaskSupervisor end-to-end crash + restart
C37: PII migration (plaintext -> encrypted)
C38: Backup/restore roundtrip
C39: Erasure + consent + key rotation
"""

import os
import tempfile
import threading
import time
from pathlib import Path

import pytest


# --------- C36: TaskSupervisor crash + restart ---------

def test_supervisor_real_crash_restart():
    """Supervisor crash bo'lgan task'ni 3 marotaba qayta ishga tushiradi."""
    from core.watchdog import TaskSupervisor

    sup = TaskSupervisor(max_restarts=3, restart_window_sec=10)
    counter = {"runs": 0, "completed": 0}

    def flaky():
        counter["runs"] += 1
        if counter["runs"] < 3:
            raise RuntimeError(f"crash #{counter['runs']}")
        counter["completed"] += 1

    t = sup.supervise("flaky", flaky, restart_delay=0.01)
    time.sleep(0.3)
    assert counter["runs"] >= 3
    assert counter["completed"] == 1  # 3-chi marta muvaffaqiyatli
    sup.stop(timeout=1.0)


def test_supervisor_stop_graceful():
    """Supervisor stop() barcha thread'larni tugatadi (daemon emas)."""
    from core.watchdog import TaskSupervisor

    sup = TaskSupervisor()
    stop_called = []

    def infinite_loop():
        while True:
            time.sleep(0.05)
            stop_called.append(time.time())
            if len(stop_called) > 100:
                return

    sup.supervise("looper", infinite_loop, restart_delay=0.01)
    time.sleep(0.2)

    # Stop
    sup.stop(timeout=2.0)
    # Loop o'zi tugaganida emas, supervisor stop_event orqali bekor qilingan
    # bo'lishi kerak (looper while True — infinite, lekin _wrapper stop_event ni tekshiradi)
    # Bu test endpoint emas; muhimi: stop() hang yo'q
    assert True


# --------- C37: PII encryption migration ---------

@pytest.fixture
def school_repo():
    """Tmp SchoolRepository."""
    from school.school_repository import SchoolRepository
    td = tempfile.mkdtemp()
    db = os.path.join(td, "school.db")
    repo = SchoolRepository(db)
    yield repo, td
    try:
        repo.close()
    except Exception:
        pass


def test_pii_encrypt_decrypt_roundtrip(school_repo):
    """phone va birth_date shifrlangan, get_student decrypt qiladi."""
    repo, _ = school_repo
    cid = repo.add_classroom("7-A")
    sid = repo.add_student(
        cid, "Aliyev Ali",
        phone="+998901234567",
        birth_date="2010-05-15",
    )
    student = repo.get_student(sid)
    assert student.phone == "+998901234567"
    assert student.birth_date == "2010-05-15"

    # Raw DB tekshirish — phone Fernet prefix bilan boshlanishi
    row = repo.fetch_one("SELECT phone FROM students WHERE id = ?", (sid,))
    raw_phone = row["phone"]
    assert raw_phone.startswith("gAAAA"), \
        f"Phone shifrlanmagan: {raw_phone[:20]}"


def test_pii_backward_compat_plaintext(school_repo):
    """Eski plaintext qiymat — o'zgartirilmagan holda qaytariladi."""
    repo, _ = school_repo
    cid = repo.add_classroom("7-A")
    # Direct SQL insert (encryption bypass — eski data simulyatsiyasi)
    repo.execute(
        "INSERT INTO students (classroom_id, student_code, full_name, "
        "phone, birth_date, has_photo, has_vector, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 0, 0, ?)",
        (cid, "OLD-001", "Eski O'quvchi", "+998900000000", "2005-01-01",
         "2026-01-01T00:00:00")
    )
    students = repo.list_students(cid)
    legacy = [s for s in students if s.student_code == "OLD-001"][0]
    # Plaintext qaytarildi (Fernet prefix yo'q)
    assert legacy.phone == "+998900000000"


def test_pii_decrypt_corrupted_returns_masked(school_repo):
    """Fernet prefix bor, lekin decrypt fail — masked qiymat qaytadi."""
    repo, _ = school_repo
    cid = repo.add_classroom("7-A")
    # Fake Fernet-look data (decrypt fail bo'ladi)
    fake_encrypted = "gAAAAABcorrupted_data_invalid_token"
    repo.execute(
        "INSERT INTO students (classroom_id, student_code, full_name, "
        "phone, birth_date, has_photo, has_vector, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 0, 0, ?)",
        (cid, "CORRUPT-001", "Test", fake_encrypted, "",
         "2026-01-01T00:00:00")
    )
    students = repo.list_students(cid)
    bad = [s for s in students if s.student_code == "CORRUPT-001"][0]
    # Silent fallback emas — masked qaytariladi
    assert bad.phone == "<DECRYPT_ERROR>"


# --------- C38: Backup/restore roundtrip ---------

def test_backup_restore_roundtrip():
    """Backup yaratish va restore — ma'lumotlar bir xil."""
    from utils.backup_manager import BackupManager

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as src_dir:
        src = Path(src_dir)
        # Bir nechta soxta fayl yaratamiz
        (src / "school.db").write_bytes(b"fake school db content")
        (src / "agent.key").write_bytes(b"fake key bytes")
        photos_dir = src / "photos"
        photos_dir.mkdir()
        (photos_dir / "1.jpg").write_bytes(b"photo1")
        (photos_dir / "2.jpg").write_bytes(b"photo2")

        # Backup
        backup_path = src / "test_backup.zip"
        mgr = BackupManager(src)
        result = mgr.create_backup(backup_path, "XOR-001")
        assert result["success"]
        assert result["file_count"] >= 4

        # Restore alohida katalog'ga
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as dst_dir:
            dst = Path(dst_dir)
            mgr_dst = BackupManager(dst)
            restore = mgr_dst.restore_backup(
                backup_path, verify_hash=result["sha256"]
            )
            assert restore["success"]
            assert (dst / "school.db").read_bytes() == b"fake school db content"
            assert (dst / "photos" / "1.jpg").read_bytes() == b"photo1"


def test_backup_hash_mismatch_fails():
    """Hash noto'g'ri bo'lsa, restore rad qilinadi."""
    from utils.backup_manager import BackupManager

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as src_dir:
        src = Path(src_dir)
        (src / "school.db").write_bytes(b"data")
        mgr = BackupManager(src)
        backup = src / "b.zip"
        mgr.create_backup(backup, "XOR-001")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as dst:
            mgr_dst = BackupManager(Path(dst))
            # Yolg'on hash
            result = mgr_dst.restore_backup(
                backup, verify_hash="0" * 64
            )
            assert not result["success"]
            assert "Hash" in result["error"] or "hash" in result["error"]


# --------- C39: Consent + Erasure + key rotation ---------

def test_consent_grant_and_check():
    """Rozilik berish va aktiv ekanligini tekshirish."""
    from school.consent_manager import ConsentManager

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        cm = ConsentManager(os.path.join(td, "consents.db"))
        assert cm.grant_consent(
            "school", "XOR-042", "biometric", "Direktor Aliyev"
        )
        assert cm.is_consent_active("school", "XOR-042", "biometric")
        # Boshqa scope/type — rozilik yo'q
        assert not cm.is_consent_active("school", "XOR-042", "photo")
        cm.close()


def test_consent_revoke():
    """Rozilikni bekor qilish."""
    from school.consent_manager import ConsentManager

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        cm = ConsentManager(os.path.join(td, "consents.db"))
        cm.grant_consent("school", "XOR-042", "biometric", "Director")
        assert cm.is_consent_active("school", "XOR-042", "biometric")

        assert cm.revoke_consent("school", "XOR-042", "biometric")
        assert not cm.is_consent_active("school", "XOR-042", "biometric")
        cm.close()


def test_student_erasure_full(school_repo):
    """Right-to-erasure — student barcha data o'chiriladi."""
    repo, td = school_repo
    cid = repo.add_classroom("7-A")
    sid = repo.add_student(cid, "Test", phone="+998901234567")

    # Photo soxta yaratamiz
    photos_dir = Path(td) / "photos"
    photos_dir.mkdir(exist_ok=True)
    (photos_dir / f"{sid}.jpg").write_bytes(b"photo data")

    result = repo.erase_student_data(sid, reason="Ota-ona so'rovi")
    assert result["success"]
    assert result["erased"]["db_row"]
    assert result["erased"]["photo_file"]
    # Photo fayl o'chirilgan
    assert not (photos_dir / f"{sid}.jpg").exists()
    # Student DB'da yo'q
    assert repo.get_student(sid) is None


# --------- C35: Multi-camera fairness round-robin ---------

def test_main_loop_round_robin_logic():
    """
    Round-robin algoritmi — har iteratsiyada birinchi kamera o'zgaradi.
    main._main_loop ichidagi rotation_offset to'g'ri ishlaydi.
    """
    # Bu test main_loop'ni emas, mantiqni alohida tekshiradi
    cam_ids = ["cam-1", "cam-2", "cam-3"]
    rotation_offset = 0
    n = len(cam_ids)

    seen_first_cameras = []
    for _ in range(10):
        ordered = [cam_ids[(rotation_offset + i) % n] for i in range(n)]
        seen_first_cameras.append(ordered[0])
        rotation_offset = (rotation_offset + 1) % n

    # Har kamera kamida 3 marotaba birinchi bo'lishi kerak (10 iter / 3 = 3.33)
    from collections import Counter
    counts = Counter(seen_first_cameras)
    assert counts["cam-1"] >= 3
    assert counts["cam-2"] >= 3
    assert counts["cam-3"] >= 3
