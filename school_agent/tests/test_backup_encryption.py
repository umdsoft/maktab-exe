"""
BackupManager — passphrase shifrlash va restore xavfsizligi testlari.

Tekshiriladi:
    - Shifrlanmagan backup (orqaga moslik) hali ishlaydi
    - Passphrase bilan: backup shifrlanadi, to'g'ri passphrase ochadi
    - Noto'g'ri passphrase rad qilinadi
    - Restore Zip Slip (path traversal) entry'ni o'tkazib yuboradi
"""

import io
import zipfile

import pytest

from utils.backup_manager import BackupManager


@pytest.fixture
def data_dir(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    (d / "school.db").write_bytes(b"SQLITE-PII-DATA")
    (d / "agent.key").write_bytes(b"dpapi-wrapped-key")
    photos = d / "photos"
    photos.mkdir()
    (photos / "1.jpg").write_bytes(b"face-image-bytes")
    return d


def test_plain_backup_roundtrip(data_dir, tmp_path):
    """Passphrase'siz backup — orqaga moslik (shifrlanmaydi)."""
    mgr = BackupManager(data_dir)
    out = tmp_path / "b.zip"
    res = mgr.create_backup(out, "XOR-001")
    assert res["success"] and res["encrypted"] is False
    assert not BackupManager.is_encrypted(out)
    # Oddiy ZIP sifatida o'qiladi
    with zipfile.ZipFile(out) as zf:
        assert "school.db" in zf.namelist()


def test_encrypted_backup_roundtrip(data_dir, tmp_path):
    """Passphrase bilan: shifrlanadi va to'g'ri passphrase tiklaydi."""
    mgr = BackupManager(data_dir)
    out = tmp_path / "enc.zip"
    res = mgr.create_backup(out, "XOR-001", passphrase="StrongPass123")
    assert res["success"] and res["encrypted"] is True
    assert BackupManager.is_encrypted(out)
    # Shifrlangan — oddiy ZIP sifatida ochilmaydi
    with pytest.raises(zipfile.BadZipFile):
        zipfile.ZipFile(out).namelist()
    # Plaintext PII shifrlangan artefaktda ko'rinmaydi
    assert b"SQLITE-PII-DATA" not in out.read_bytes()

    # To'g'ri passphrase bilan restore
    restore_dir = tmp_path / "restored"
    mgr2 = BackupManager(restore_dir)
    r = mgr2.restore_backup(out, passphrase="StrongPass123")
    assert r["success"]
    assert (restore_dir / "school.db").read_bytes() == b"SQLITE-PII-DATA"
    assert (restore_dir / "photos" / "1.jpg").read_bytes() == b"face-image-bytes"


def test_wrong_passphrase_rejected(data_dir, tmp_path):
    mgr = BackupManager(data_dir)
    out = tmp_path / "enc.zip"
    mgr.create_backup(out, "XOR-001", passphrase="correct-horse")
    r = BackupManager(tmp_path / "r").restore_backup(out, passphrase="wrong")
    assert r["success"] is False
    assert "passphrase" in r["error"].lower() or "buzilgan" in r["error"].lower()


def test_encrypted_requires_passphrase(data_dir, tmp_path):
    mgr = BackupManager(data_dir)
    out = tmp_path / "enc.zip"
    mgr.create_backup(out, "XOR-001", passphrase="pp")
    r = BackupManager(tmp_path / "r").restore_backup(out)  # passphrase yo'q
    assert r["success"] is False
    assert "passphrase" in r["error"].lower()


def test_restore_rejects_zip_slip(tmp_path):
    """Restore path traversal entry'ni o'tkazib yuboradi (yozmaydi)."""
    # Qo'lda Zip Slip backup yasaymiz
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("meta.json", "{}")
        zf.writestr("../escaped.db", b"evil")
        zf.writestr("school.db", b"ok")
    backup = tmp_path / "slip.zip"
    backup.write_bytes(buf.getvalue())

    restore_dir = tmp_path / "data"
    r = BackupManager(restore_dir).restore_backup(backup)
    assert r["success"]
    # Xavfli fayl data_dir'dan tashqarida yaratilmagan
    assert not (tmp_path / "escaped.db").exists()
    # Xavfsiz fayl tiklangan
    assert (restore_dir / "school.db").read_bytes() == b"ok"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
