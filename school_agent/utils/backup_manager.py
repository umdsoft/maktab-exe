"""
Backup/restore manager (F.C30).

Disk fail bo'lsa, school.db + local_vectors.db backup'dan tiklash.
Queue ham backup qilish ixtiyoriy (katta hajm). Photos folder
alohida — shifrlangan, oddiy fayl-fayl backup.

Backup formati:
    backup_<school_code>_<timestamp>.zip
        meta.json — versiya, sana, fayllar ro'yxati, hashes
        school.db
        local_vectors.db
        agent.key (DPAPI shifrlangan)
        agent.keyring.json (rotation tarixi)
        photos/  (rasmlar, shifrlangan)

Restore:
    - Hash tekshirish
    - Mavjud DB'lar backup'ga ko'chiriladi (yana _pre_restore suffix)
    - Backup fayllar ko'chiriladi
    - Audit log

Tashqi USB / shared folder uchun (school operator manual upload).
"""

import base64
import hashlib
import io
import json
import os
import shutil
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from utils.logger import get_logger

logger = get_logger(__name__)


class BackupManager:
    """Backup va restore operatsiyalari.

    XAVFSIZLIK ESLATMASI: backup ichida BIOMETRIK PII bor — school.db
    (ism/telefon), local_vectors.db (yuz vektorlari), photos/ (yuz
    rasmlari). `agent.key` DPAPI bilan o'ralgan (boshqa mashinada
    foydasiz), lekin off-site backup uchun butun ZIP'ni passphrase bilan
    shifrlash TAVSIYA etiladi (`create_backup(..., passphrase=...)`).
    Shifrlanmagan backup faqat ishonchli/shifrlangan media'da saqlanishi
    kerak.
    """

    # Passphrase-shifrlangan backup formati:
    #   magic(10) || salt(16) || Fernet(token)
    # Kalit passphrase'dan PBKDF2-HMAC-SHA256 (600k) bilan hosil qilinadi.
    _ENC_MAGIC = b"SABKPENC1\n"
    _PBKDF2_ITERS = 600_000

    BACKUP_VERSION = "2.1"
    INCLUDED_FILES = [
        "school.db",
        "local_vectors.db",
        "agent.key",
        "agent.keyring.json",
        "auth.dat",
    ]
    INCLUDED_DIRS = [
        "photos",
    ]

    def __init__(self, data_dir: Path):
        self._data_dir = data_dir

    # ----------------------------------------------------------------
    # Passphrase-based ZIP shifrlash (off-site backup himoyasi)
    # ----------------------------------------------------------------
    @classmethod
    def _derive_key(cls, passphrase: str, salt: bytes) -> bytes:
        """Passphrase'dan Fernet kalit (PBKDF2-HMAC-SHA256, 600k)."""
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=cls._PBKDF2_ITERS,
        )
        return base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))

    @classmethod
    def _encrypt_bytes(cls, data: bytes, passphrase: str) -> bytes:
        """ZIP baytlarini passphrase bilan shifrlash (magic+salt+token)."""
        salt = os.urandom(16)
        token = Fernet(cls._derive_key(passphrase, salt)).encrypt(data)
        return cls._ENC_MAGIC + salt + token

    @classmethod
    def _decrypt_bytes(cls, blob: bytes, passphrase: str) -> bytes:
        """Shifrlangan backup baytlarini ochish."""
        if not blob.startswith(cls._ENC_MAGIC):
            raise ValueError("Backup shifrlanmagan yoki noma'lum format")
        body = blob[len(cls._ENC_MAGIC):]
        salt, token = body[:16], body[16:]
        return Fernet(cls._derive_key(passphrase, salt)).decrypt(token)

    @classmethod
    def is_encrypted(cls, backup_path: Path) -> bool:
        """Backup passphrase bilan shifrlanganmi (magic header bo'yicha)."""
        try:
            with open(backup_path, "rb") as f:
                return f.read(len(cls._ENC_MAGIC)) == cls._ENC_MAGIC
        except Exception:
            return False

    def create_backup(
        self,
        output_path: Path,
        school_code: str,
        include_queue: bool = False,
        passphrase: str | None = None,
    ) -> dict[str, Any]:
        """
        Backup ZIP yaratish.

        Args:
            output_path: ZIP fayl yo'li (yaratiladi)
            school_code: Maktab kodi (meta uchun)
            include_queue: queue.db ham backup qilinsinmi (default False — katta)
            passphrase: Berilsa — butun backup ZIP passphrase bilan
                shifrlanadi (off-site/USB uchun PII himoyasi). None bo'lsa
                shifrlanmaydi (orqaga moslik). Restore'da xuddi shu
                passphrase kerak bo'ladi.

        Returns:
            dict: {success, file_count, total_bytes, sha256, encrypted}
        """
        if not self._data_dir.exists():
            return {"success": False, "error": "Data dir topilmadi"}

        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            meta = {
                "version": self.BACKUP_VERSION,
                "school_code": school_code,
                "created_at": datetime.now(UTC).isoformat(),
                "warning": (
                    "Biometrik PII (yuz rasmlari/vektorlar, ism/telefon). "
                    "Ishonchli yoki shifrlangan media'da saqlang."
                ),
                "files": {},
            }

            file_count = 0
            total_bytes = 0

            with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
                # Asosiy fayllar
                included = list(self.INCLUDED_FILES)
                if include_queue:
                    included.append("queue.db")

                for fname in included:
                    fpath = self._data_dir / fname
                    if not fpath.exists():
                        continue
                    data = fpath.read_bytes()
                    file_hash = hashlib.sha256(data).hexdigest()
                    zf.writestr(fname, data)
                    meta["files"][fname] = {
                        "size": len(data),
                        "sha256": file_hash,
                    }
                    file_count += 1
                    total_bytes += len(data)

                # Kataloglar (photos/, queue_jpegs/ — ixtiyoriy)
                for dname in self.INCLUDED_DIRS:
                    dpath = self._data_dir / dname
                    if not dpath.exists():
                        continue
                    for f in dpath.rglob("*"):
                        if not f.is_file():
                            continue
                        rel = f.relative_to(self._data_dir)
                        data = f.read_bytes()
                        zf.writestr(str(rel).replace("\\", "/"), data)
                        meta["files"][str(rel).replace("\\", "/")] = {
                            "size": len(data),
                            "sha256": hashlib.sha256(data).hexdigest(),
                        }
                        file_count += 1
                        total_bytes += len(data)

                # Meta oxirgi yoziladi
                zf.writestr("meta.json", json.dumps(meta, indent=2))

            # Passphrase berilgan bo'lsa — butun ZIP'ni shifrlaymiz
            encrypted = False
            if passphrase:
                raw = output_path.read_bytes()
                output_path.write_bytes(self._encrypt_bytes(raw, passphrase))
                encrypted = True

            # Backup faylining (diskdagi yakuniy artefakt) hash'i
            backup_hash = hashlib.sha256(output_path.read_bytes()).hexdigest()

            logger.info(
                "Backup yaratildi: %s (%d ta fayl, %.1f MB, shifrlangan=%s)",
                output_path.name, file_count, total_bytes / 1024 / 1024,
                encrypted,
            )
            return {
                "success": True,
                "file_count": file_count,
                "total_bytes": total_bytes,
                "sha256": backup_hash,
                "encrypted": encrypted,
                "path": str(output_path),
            }
        except Exception as e:
            logger.error("Backup yaratishda xato: %s", e)
            return {"success": False, "error": str(e)}

    def restore_backup(
        self,
        backup_path: Path,
        verify_hash: str | None = None,
        keep_existing: bool = True,
        passphrase: str | None = None,
    ) -> dict[str, Any]:
        """
        Backup'dan tiklash.

        Mavjud fayllar `<name>.pre_restore_<ts>` qilib ko'chiriladi
        (keep_existing=True bo'lsa). Restore failsa, qaytarish mumkin.

        Args:
            backup_path: ZIP fayl yo'li
            verify_hash: SHA-256 fingerprint (diskdagi artefakt bo'yicha)
            keep_existing: Eski fayllarni saqlash (suffix bilan)
            passphrase: Backup shifrlangan bo'lsa — ochish uchun passphrase

        Returns:
            dict: {success, restored_files, backed_up_existing}
        """
        if not backup_path.exists():
            return {"success": False, "error": "Backup fayl topilmadi"}

        # 1. Hash verify (diskdagi yakuniy artefakt — shifrlangan bo'lsa ham)
        raw = backup_path.read_bytes()
        if verify_hash:
            actual = hashlib.sha256(raw).hexdigest()
            if actual.lower() != verify_hash.lower():
                return {
                    "success": False,
                    "error": f"Hash mos kelmadi: {actual[:16]}...",
                }

        # 1b. Shifrlangan bo'lsa — passphrase bilan ochamiz
        if raw.startswith(self._ENC_MAGIC):
            if not passphrase:
                return {
                    "success": False,
                    "error": "Backup shifrlangan — passphrase kerak",
                }
            try:
                raw = self._decrypt_bytes(raw, passphrase)
            except Exception:
                return {
                    "success": False,
                    "error": "Passphrase noto'g'ri yoki backup buzilgan",
                }

        # 2. Mavjud fayllarni saqlash
        ts = int(time.time())
        backed_up = []
        try:
            with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                # Meta o'qish
                try:
                    meta = json.loads(zf.read("meta.json"))
                except Exception:
                    return {"success": False, "error": "meta.json yo'q"}

                self._data_dir.mkdir(parents=True, exist_ok=True)

                # Restore har fayl
                data_root = self._data_dir.resolve()
                restored = []
                for name in zf.namelist():
                    if name == "meta.json":
                        continue
                    # Zip Slip himoyasi — yo'l data_dir ICHIDA bo'lishi shart
                    if name.startswith(("/", "\\")) or ".." in Path(name).parts:
                        logger.error("Restore: xavfli yo'l o'tkazib yuborildi: %r", name)
                        continue
                    target = (data_root / name).resolve()
                    if target != data_root and not target.is_relative_to(data_root):
                        logger.error("Restore: yo'l data_dir'dan chiqadi: %r", name)
                        continue
                    if target.exists() and keep_existing:
                        bak = target.with_name(f"{target.name}.pre_restore_{ts}")
                        try:
                            shutil.copy2(target, bak)
                            backed_up.append(str(bak))
                        except Exception:
                            pass
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(name))
                    restored.append(name)

            logger.info("Backup tiklandi: %d ta fayl", len(restored))
            return {
                "success": True,
                "restored_files": restored,
                "backed_up_existing": backed_up,
                "meta": meta,
            }
        except Exception as e:
            logger.error("Restore xato: %s", e)
            return {"success": False, "error": str(e)}
