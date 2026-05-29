"""
AutoUpdater._extract_update — xavfsiz arxiv ochish testlari.

Tekshiriladi:
    - Normal ZIP to'g'ri ochiladi (fayllar joyida)
    - Zip Slip (path traversal) entry rad qilinadi
    - Decompression bomb (hajm limiti) rad qilinadi
    - Symlink entry rad qilinadi
"""

import zipfile

import pytest

from updater.auto_updater import AutoUpdater


def _make_updater(tmp_path):
    """_extract_update faqat temp_path/logger ishlatadi — api_client kerak emas."""
    up = AutoUpdater(
        api_client=None,
        current_version="1.0.0",
        install_path=str(tmp_path / "install"),
    )
    return up


def test_extract_normal_zip(tmp_path):
    """Oddiy ZIP — barcha fayllar xavfsiz ochiladi."""
    up = _make_updater(tmp_path)
    archive = tmp_path / "ok.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("agent.exe", b"binary-content")
        z.writestr("sub/dir/data.txt", b"hello")

    assert up._extract_update(archive) is True
    extracted = up.temp_path / "extracted"
    assert (extracted / "agent.exe").read_bytes() == b"binary-content"
    assert (extracted / "sub" / "dir" / "data.txt").read_bytes() == b"hello"


def test_extract_rejects_zip_slip(tmp_path):
    """`..` orqali papkadan chiqishga urinish — rad qilinadi."""
    up = _make_updater(tmp_path)
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("../escaped.txt", b"pwned")

    assert up._extract_update(archive) is False
    # Papkadan tashqarida hech narsa yaratilmaganini tasdiqlash
    assert not (up.temp_path.parent / "escaped.txt").exists()
    assert not (tmp_path / "escaped.txt").exists()


def test_extract_rejects_absolute_path(tmp_path):
    """Absolyut yo'lli entry — rad qilinadi."""
    up = _make_updater(tmp_path)
    archive = tmp_path / "abs.zip"
    # Absolyut yo'lni ZipInfo orqali majburlaymiz (writestr nomni tozalashi mumkin)
    info = zipfile.ZipInfo("/etc/cron.d/x")
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(info, b"x")

    assert up._extract_update(archive) is False


def test_extract_rejects_decompression_bomb(tmp_path, monkeypatch):
    """Ochilgan hajm limitdan oshsa — rad qilinadi va tozalanadi."""
    up = _make_updater(tmp_path)
    # Limitni kichik qilamiz (test tez bo'lsin)
    monkeypatch.setattr(up, "_MAX_EXTRACT_BYTES", 1024)
    archive = tmp_path / "bomb.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
        # 1 MB nol — yuqori siqilish, lekin ochilganda limitdan katta
        z.writestr("big.bin", b"\x00" * (1024 * 1024))

    assert up._extract_update(archive) is False
    # Yarim ochilgan fayllar qoldirilmaganini tasdiqlash
    assert not (up.temp_path / "extracted" / "big.bin").exists()


def test_extract_rejects_symlink(tmp_path):
    """Symlink entry (unix external_attr) — rad qilinadi."""
    import stat as _stat

    up = _make_updater(tmp_path)
    archive = tmp_path / "link.zip"
    info = zipfile.ZipInfo("link")
    # external_attr yuqori 16 bit = unix mode; S_IFLNK belgilaymiz
    info.external_attr = (_stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(info, b"/etc/passwd")

    assert up._extract_update(archive) is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
