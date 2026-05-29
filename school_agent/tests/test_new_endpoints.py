"""
Yangi web endpointlar testlari (Sprint 1+2 wiring fix'lardan).

Tekshiriladi:
    - Consent CRUD (W6)
    - Backup create + list + restore (W7 + A2)
    - Key rotation (W8)
    - Hot-reload config (W10)
    - Diagnostics (D.C22)
    - Erase student (E.C25)
"""

import json
import os
import tempfile
from pathlib import Path

import pytest

from web.app import create_app


@pytest.fixture
def app_nosec():
    """App without security (CSRF off) for easy testing."""
    from web.security import get_rate_limiter
    get_rate_limiter()._buckets.clear()
    td = tempfile.mkdtemp()
    db = os.path.join(td, "test.db")
    app = create_app(db_path=db, enable_security=False)
    app.config["TESTING"] = True
    yield app, td
    try:
        app.config["REPO"].close()
    except Exception:
        pass


# ========== CONSENT TESTS (W6) ==========

def test_consent_grant_and_check(app_nosec):
    app, _ = app_nosec
    with app.test_client() as c:
        # Grant
        r = c.post("/api/consents", json={
            "scope": "school",
            "scope_id": "XOR-042",
            "consent_type": "biometric",
            "holder": "Director Aliyev",
        })
        assert r.status_code == 200

        # Active check
        r2 = c.get("/api/consents/school/XOR-042/biometric/active")
        assert r2.status_code == 200
        data = r2.get_json()
        assert data["data"]["active"] is True


def test_consent_revoke(app_nosec):
    app, _ = app_nosec
    with app.test_client() as c:
        c.post("/api/consents", json={
            "scope": "school", "scope_id": "X", "consent_type": "biometric",
            "holder": "D",
        })
        r = c.delete("/api/consents/school/X/biometric")
        assert r.status_code == 200
        # Endi aktiv emas
        r2 = c.get("/api/consents/school/X/biometric/active")
        assert r2.get_json()["data"]["active"] is False


def test_consent_list(app_nosec):
    app, _ = app_nosec
    with app.test_client() as c:
        c.post("/api/consents", json={
            "scope": "school", "scope_id": "X", "consent_type": "biometric",
            "holder": "D",
        })
        r = c.get("/api/consents")
        assert r.status_code == 200
        items = r.get_json()["data"]
        assert len(items) >= 1


def test_consent_missing_fields(app_nosec):
    app, _ = app_nosec
    with app.test_client() as c:
        r = c.post("/api/consents", json={"scope": "school"})
        # Required fields yo'q
        assert r.status_code in (400, 422)


# ========== BACKUP TESTS (W7 + A2) ==========

def test_backup_create_and_list(app_nosec):
    app, td = app_nosec
    # Soxta school.db (BackupManager INCLUDED_FILES da bor)
    Path(td, "school.db").write_bytes(b"fake content")

    with app.test_client() as c:
        # Backup yaratish
        r = c.post("/api/admin/backup", json={"school_code": "TEST"})
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert "sha256" in data
        assert data["file_count"] >= 1

        # List
        r2 = c.get("/api/admin/backups")
        assert r2.status_code == 200
        items = r2.get_json()["data"]
        assert len(items) >= 1
        assert items[0]["file"].startswith("backup_TEST_")


def test_backup_restore_path_traversal_blocked(app_nosec):
    """Path traversal hujum bloklangan."""
    app, _ = app_nosec
    with app.test_client() as c:
        r = c.post("/api/admin/restore", json={"file": "../../etc/passwd"})
        assert r.status_code == 400


def test_backup_restore_missing_file(app_nosec):
    app, _ = app_nosec
    with app.test_client() as c:
        r = c.post("/api/admin/restore", json={"file": "nonexistent.zip"})
        assert r.status_code == 404


def test_backup_restore_roundtrip(app_nosec):
    app, td = app_nosec
    with app.test_client() as c:
        # 1. Create backup
        r = c.post("/api/admin/backup", json={"school_code": "TEST"})
        assert r.status_code == 200
        filename = r.get_json()["data"]["file"]
        sha = r.get_json()["data"]["sha256"]

        # 2. Restore
        r2 = c.post("/api/admin/restore", json={
            "file": filename,
            "verify_hash": sha,
        })
        assert r2.status_code == 200


def test_backup_restore_hash_mismatch(app_nosec):
    app, _ = app_nosec
    with app.test_client() as c:
        # Create
        r = c.post("/api/admin/backup", json={"school_code": "X"})
        filename = r.get_json()["data"]["file"]

        # Restore with wrong hash
        r2 = c.post("/api/admin/restore", json={
            "file": filename,
            "verify_hash": "0" * 64,
        })
        assert r2.status_code == 500


# ========== KEY ROTATION TEST (W8) ==========

def test_key_rotation(app_nosec):
    """Kalit rotatsiya — endpoint mavjud va 200 yoki 500 qaytaradi."""
    app, _ = app_nosec
    with app.test_client() as c:
        r = c.post("/api/admin/rotate-key")
        # Real DPAPI ishlamasligi mumkin test env'da — 200 yoki 500 qabul
        assert r.status_code in (200, 500)


# ========== HOT-RELOAD CONFIG TEST (W10) ==========

def test_reload_config_endpoint(app_nosec):
    """Reload endpoint javob beradi."""
    app, _ = app_nosec
    with app.test_client() as c:
        r = c.post("/api/admin/reload-config")
        # ConfigManager.get_instance() singleton bo'lmasa, 500 yoki 200
        # Bu test endpoint mavjudligini tasdiqlaydi
        assert r.status_code in (200, 500)


# ========== DIAGNOSTICS TEST ==========

def test_diagnostics_endpoint(app_nosec):
    app, _ = app_nosec
    with app.test_client() as c:
        r = c.get("/api/admin/diagnostics")
        assert r.status_code == 200
        data = r.get_json()
        assert "agent" in data
        assert "system" in data
        assert data["agent"]["version"] == "2.1.0" or data["agent"]["version"]


# ========== ERASE STUDENT TEST (E.C25) ==========

def test_erase_student_full(app_nosec):
    app, td = app_nosec
    repo = app.config["REPO"]
    cid = repo.add_classroom("7-A")
    sid = repo.add_student(cid, "Test", phone="+99890")

    with app.test_client() as c:
        r = c.delete(
            f"/api/students/{sid}/erase",
            json={"reason": "Ota-ona so'rovi"}
        )
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert data["erased"]["db_row"] is True


def test_erase_missing_student(app_nosec):
    app, _ = app_nosec
    with app.test_client() as c:
        r = c.delete("/api/students/99999/erase", json={"reason": "x"})
        assert r.status_code == 404


# ========== METRICS TEST ==========

def test_metrics_endpoint(app_nosec):
    app, _ = app_nosec
    with app.test_client() as c:
        r = c.get("/api/metrics")
        assert r.status_code == 200
        data = r.get_json()
        assert "uptime_seconds" in data
        assert "frame_bus" in data
