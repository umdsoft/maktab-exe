"""
Avtomatik yangilovchi - agent versiyasini yangilash.

Bu modul quyidagi vazifalarni bajaradi:
- Markazdan yangi versiya borligini tekshirish
- Imzolangan yangilash paketini yuklash
- Imzo (signature) tekshirish
- Xizmatni to'xtatib fayllarni almashtirish
- Xizmatni qayta ishga tushirish
- Xatoda avtomatik rollback

Xavfsizlik:
- Yangilash paketi imzolangan bo'lishi shart
- Imzo tekshirilmasa yangilash bekor qilinadi
- Rollback imkoniyati (eski versiya saqlanadi)

Endpoint: GET /api/v1/agent/version

Example:
    updater = AutoUpdater(api_client, current_version="1.0.0")

    if await updater.check_update():
        success = await updater.apply_update()
        if not success:
            updater.rollback()

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import os
import shutil
import hashlib
from pathlib import Path
from typing import Optional, Tuple
from dataclasses import dataclass
from datetime import datetime, timezone

from network.api_client import APIClient
from utils.logger import get_logger


@dataclass
class UpdateInfo:
    """
    Yangilash ma'lumotlari.

    Attributes:
        version: Yangi versiya raqami
        download_url: Paket yuklab olish URL
        signature: Paket imzosi (SHA-256)
        release_notes: Yangiliklar tavsifi
        required: Majburiy yangilashmi
        size_bytes: Paket hajmi
    """
    version: str
    download_url: str
    signature: str
    release_notes: str = ""
    required: bool = False
    size_bytes: int = 0


class AutoUpdater:
    """
    Avtomatik yangilovchi.

    Markazdan yangi versiya borligini tekshiradi va
    xavfsiz yangilash jarayonini boshqaradi.

    Attributes:
        api_client: API klienti
        current_version: Joriy versiya
        install_path: O'rnatish papkasi
        backup_path: Zaxira papkasi
        _update_info: Yangilash ma'lumotlari

    Yangilash jarayoni:
        1. Versiya tekshirish (GET /api/v1/agent/version)
        2. Yangi versiya bo'lsa paketni yuklash
        3. Imzo tekshirish
        4. Joriy versiyani zaxiralash (backup)
        5. Xizmatni to'xtatish
        6. Fayllarni almashtirish
        7. Xizmatni qayta ishga tushirish
        8. Xatoda rollback

    Example:
        updater = AutoUpdater(api_client, "1.0.0")

        # Tekshirish
        update_available = await updater.check_update()
        if update_available:
            print(f"Yangi versiya: {updater.update_info.version}")

        # Yangilash
        if await updater.apply_update():
            print("Muvaffaqiyatli yangilandi!")
    """

    # Backup papkasi nomi
    BACKUP_DIR = "backup"

    # Vaqtinchalik papka
    TEMP_DIR = "temp_update"

    def __init__(
        self,
        api_client: APIClient,
        current_version: str,
        install_path: Optional[str] = None
    ):
        """
        Yangilovchini yaratish.

        Args:
            api_client: API klienti
            current_version: Joriy versiya raqami
            install_path: O'rnatish papkasi (None = exe papkasi)
        """
        self.api_client = api_client
        self.current_version = current_version
        self.install_path = Path(install_path) if install_path else self._get_install_path()
        self.backup_path = self.install_path / self.BACKUP_DIR
        self.temp_path = self.install_path / self.TEMP_DIR

        self._update_info: Optional[UpdateInfo] = None
        self.logger = get_logger(__name__)

    async def check_update(self) -> bool:
        """
        Yangi versiya borligini tekshirish.

        GET /api/v1/agent/version so'rovi yuborib
        joriy versiya bilan solishtiradi.

        Returns:
            bool: Yangi versiya mavjud
        """
        try:
            response = await self.api_client._request("GET", "/api/v1/agent/version")

            if response.status_code != 200:
                return False

            data = response.json()
            new_version = data.get("version", "")

            if not new_version:
                return False

            # Versiyalarni solishtirish
            if self._compare_versions(self.current_version, new_version) < 0:
                self._update_info = UpdateInfo(
                    version=new_version,
                    download_url=data.get("download_url", ""),
                    signature=data.get("signature", ""),
                    release_notes=data.get("release_notes", ""),
                    required=data.get("required", False),
                    size_bytes=data.get("size_bytes", 0)
                )
                self.logger.info(f"Yangi versiya mavjud: {new_version}")
                return True

            return False

        except Exception as e:
            self.logger.error(f"Versiya tekshirishda xato: {e}")
            return False

    async def download_update(self) -> Optional[Path]:
        """
        Yangilash paketini stream qilib yuklash va on-the-fly hash tekshirish.

        Xavfsizlik:
            - Hash on-the-fly hisoblanadi (download davomida)
            - Hash mos kelmasa, fayl darhol o'chiriladi (diskka qolmaydi)
            - Yomon ZIP kengaytirishga urinish bo'lmaydi

        Returns:
            Path yoki None: Imzo tasdiqlangan fayl yo'li (yoki None xato)
        """
        if not self._update_info:
            return None

        expected_sig = (self._update_info.signature or "").lower()
        if not expected_sig:
            self.logger.error("Imzo (SHA-256) topilmadi — yuklash to'xtatildi")
            return None

        try:
            # Vaqtinchalik papka yaratish
            self.temp_path.mkdir(parents=True, exist_ok=True)

            # Paketni yuklash
            download_url = self._update_info.download_url
            file_path = self.temp_path / f"update_{self._update_info.version}.zip"

            await self.api_client.open()

            # Stream rejimida yuklab, hash on-the-fly hisoblaymiz.
            # Bu yomon ZIP butun diskni egallamasligi uchun zarur.
            sha256 = hashlib.sha256()
            written = 0
            max_bytes = 200 * 1024 * 1024  # 200 MB limit

            async with self.api_client._client.stream("GET", download_url) as response:
                if response.status_code != 200:
                    self.logger.error(f"Paket yuklashda xato: {response.status_code}")
                    return None

                with open(file_path, 'wb') as f:
                    async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                        sha256.update(chunk)
                        f.write(chunk)
                        written += len(chunk)
                        if written > max_bytes:
                            self.logger.error(
                                f"Paket juda katta (>{max_bytes // (1024*1024)} MB) — to'xtatildi"
                            )
                            f.close()
                            file_path.unlink(missing_ok=True)
                            return None

            actual_sig = sha256.hexdigest().lower()
            if actual_sig != expected_sig:
                self.logger.error(
                    "Paket imzosi mos kelmadi (download paytida tekshirildi). "
                    f"Kutilgan: {expected_sig[:16]}…, Olingan: {actual_sig[:16]}…"
                )
                # Yomon faylni darhol o'chiramiz
                file_path.unlink(missing_ok=True)
                return None

            self.logger.info(f"Paket yuklandi va imzo tasdiqlandi: {file_path}")
            return file_path

        except Exception as e:
            self.logger.error(f"Paket yuklashda xato: {e}")
            return None

    def verify_signature(self, file_path: Path, expected_signature: str) -> bool:
        """
        Paket imzosini tekshirish.

        Args:
            file_path: Paket fayli yo'li
            expected_signature: Kutilgan SHA-256 imzo

        Returns:
            bool: Imzo to'g'ri
        """
        try:
            # SHA-256 hisoblash
            sha256_hash = hashlib.sha256()
            with open(file_path, 'rb') as f:
                for chunk in iter(lambda: f.read(4096), b""):
                    sha256_hash.update(chunk)

            actual_signature = sha256_hash.hexdigest()

            if actual_signature.lower() == expected_signature.lower():
                self.logger.info("Paket imzosi tasdiqlandi")
                return True

            self.logger.error(
                f"Paket imzosi mos kelmadi! "
                f"Kutilgan: {expected_signature}, Hisoblangan: {actual_signature}"
            )
            return False

        except Exception as e:
            self.logger.error(f"Imzo tekshirishda xato: {e}")
            return False

    async def apply_update(self) -> bool:
        """
        Yangilashni qo'llash.

        To'liq yangilash jarayonini boshqaradi:
        backup -> stop service -> replace -> start service

        Returns:
            bool: Yangilash muvaffaqiyatli
        """
        if not self._update_info:
            self.logger.error("Yangilash ma'lumotlari yo'q")
            return False

        try:
            # 1. Paketni yuklash
            archive_path = await self.download_update()
            if not archive_path:
                return False

            # 2. Imzo tekshirish
            if not self.verify_signature(archive_path, self._update_info.signature):
                self._cleanup()
                return False

            # 3. Backup yaratish
            if not self._create_backup():
                self._cleanup()
                return False

            # 4. Xizmatni to'xtatish
            self._stop_service()

            # 5. Arxivni ochish
            if not self._extract_update(archive_path):
                self.rollback()
                return False

            # 6. Fayllarni almashtirish
            if not self._replace_files():
                self.rollback()
                return False

            # 7. Xizmatni ishga tushirish
            self._start_service()

            # 8. Tozalash
            self._cleanup()

            self.logger.info(f"Yangilash muvaffaqiyatli: {self._update_info.version}")
            return True

        except Exception as e:
            self.logger.error(f"Yangilashda xato: {e}")
            self.rollback()
            return False

    def rollback(self) -> bool:
        """
        Eski versiyaga qaytish.

        Yangilash muvaffaqiyatsiz bo'lsa backup'dan tiklaydi.

        Returns:
            bool: Rollback muvaffaqiyatli
        """
        try:
            self.logger.info("Rollback boshlanmoqda...")

            if not self.backup_path.exists():
                self.logger.error("Backup papkasi topilmadi")
                return False

            # Xizmatni to'xtatish
            self._stop_service()

            # Backup'dan tiklash
            for item in self.backup_path.iterdir():
                dest = self.install_path / item.name
                if item.is_dir():
                    if dest.exists():
                        shutil.rmtree(dest)
                    shutil.copytree(item, dest)
                else:
                    shutil.copy2(item, dest)

            # Xizmatni ishga tushirish
            self._start_service()

            self.logger.info("Rollback muvaffaqiyatli")
            return True

        except Exception as e:
            self.logger.error(f"Rollback xatosi: {e}")
            return False

    def _create_backup(self) -> bool:
        """
        Joriy versiyani zaxiralash.

        Returns:
            bool: Backup muvaffaqiyatli yaratildi
        """
        try:
            # Eski backup'ni o'chirish
            if self.backup_path.exists():
                shutil.rmtree(self.backup_path)

            self.backup_path.mkdir(parents=True, exist_ok=True)

            # Muhim fayllarni nusxalash
            for item in self.install_path.iterdir():
                if item.name in [self.BACKUP_DIR, self.TEMP_DIR, 'logs', 'data']:
                    continue

                dest = self.backup_path / item.name
                if item.is_dir():
                    shutil.copytree(item, dest)
                else:
                    shutil.copy2(item, dest)

            self.logger.info("Backup yaratildi")
            return True

        except Exception as e:
            self.logger.error(f"Backup yaratishda xato: {e}")
            return False

    def _extract_update(self, archive_path: Path) -> bool:
        """
        Yangilash arxivini ochish.

        Args:
            archive_path: Arxiv fayli yo'li

        Returns:
            bool: Muvaffaqiyatli ochildi
        """
        import zipfile

        try:
            extract_dir = self.temp_path / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)

            with zipfile.ZipFile(archive_path, 'r') as zip_ref:
                zip_ref.extractall(extract_dir)

            self.logger.info("Arxiv ochildi")
            return True

        except Exception as e:
            self.logger.error(f"Arxiv ochishda xato: {e}")
            return False

    def _replace_files(self) -> bool:
        """
        Fayllarni almashtirish.

        Returns:
            bool: Muvaffaqiyatli almashtirildi
        """
        try:
            extract_dir = self.temp_path / "extracted"

            for item in extract_dir.iterdir():
                dest = self.install_path / item.name

                if dest.exists():
                    if dest.is_dir():
                        shutil.rmtree(dest)
                    else:
                        dest.unlink()

                if item.is_dir():
                    shutil.copytree(item, dest)
                else:
                    shutil.copy2(item, dest)

            self.logger.info("Fayllar almashtirildi")
            return True

        except Exception as e:
            self.logger.error(f"Fayllarni almashtirishda xato: {e}")
            return False

    def _stop_service(self) -> bool:
        """Windows xizmatini to'xtatish."""
        import subprocess

        try:
            result = subprocess.run(
                ["sc", "stop", "SchoolMonitoringAgent"],
                capture_output=True,
                text=True
            )
            self.logger.info("Xizmat to'xtatildi")
            return True

        except Exception as e:
            self.logger.error(f"Xizmat to'xtatishda xato: {e}")
            return False

    def _start_service(self) -> bool:
        """Windows xizmatini ishga tushirish."""
        import subprocess

        try:
            result = subprocess.run(
                ["sc", "start", "SchoolMonitoringAgent"],
                capture_output=True,
                text=True
            )
            self.logger.info("Xizmat ishga tushirildi")
            return True

        except Exception as e:
            self.logger.error(f"Xizmat ishga tushirishda xato: {e}")
            return False

    def _compare_versions(self, v1: str, v2: str) -> int:
        """
        Versiyalarni solishtirish.

        Args:
            v1: Birinchi versiya (masalan: "1.2.3")
            v2: Ikkinchi versiya

        Returns:
            int: -1 (v1<v2), 0 (v1=v2), 1 (v1>v2)
        """
        def parse_version(v):
            return [int(x) for x in v.split('.')]

        try:
            parts1 = parse_version(v1)
            parts2 = parse_version(v2)

            # Uzunliklarni teng qilish
            while len(parts1) < len(parts2):
                parts1.append(0)
            while len(parts2) < len(parts1):
                parts2.append(0)

            for p1, p2 in zip(parts1, parts2):
                if p1 < p2:
                    return -1
                if p1 > p2:
                    return 1

            return 0

        except Exception:
            return 0

    def _get_install_path(self) -> Path:
        """Joriy o'rnatish papkasini aniqlash."""
        return Path(__file__).parent.parent

    def _cleanup(self) -> None:
        """Vaqtinchalik fayllarni tozalash."""
        try:
            if self.temp_path.exists():
                shutil.rmtree(self.temp_path)
            self.logger.info("Vaqtinchalik fayllar tozalandi")
        except Exception as e:
            self.logger.error(f"Tozalashda xato: {e}")

    @property
    def update_info(self) -> Optional[UpdateInfo]:
        """Yangilash ma'lumotlari (agar mavjud)."""
        return self._update_info

    @property
    def update_available(self) -> bool:
        """Yangi versiya mavjudmi."""
        return self._update_info is not None
