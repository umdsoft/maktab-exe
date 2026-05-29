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

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path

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
        install_path: str | None = None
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

        self._update_info: UpdateInfo | None = None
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

    async def download_update(self) -> Path | None:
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
        Paket YAXLITLIGINI (integrity) tekshirish — SHA-256 checksum.

        DIQQAT: bu asimmetrik (public-key) IMZO emas, balki SHA-256
        xesh tekshiruvi. U faylning buzilmaganini kafolatlaydi, lekin
        AUTENTIKLIK (kim yuborgani) butunlay markaziy server + TLS'ga
        tayanadi — `expected_signature` aynan o'sha serverdan TLS orqali
        keladi. Kelajakda haqiqiy code-signing (Ed25519/RSA detached
        signature + ko'milgan public key) qo'shilsa, supply-chain himoya
        markaziy server buzilganda ham saqlanadi (yo'l xaritasi: README).

        Args:
            file_path: Paket fayli yo'li
            expected_signature: Kutilgan SHA-256 xesh (hex)

        Returns:
            bool: Xesh mos keldi (yaxlitlik tasdiqlandi)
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

    async def wait_queue_drain(
        self,
        queue,
        max_wait_sec: int = 30,
    ) -> int:
        """
        Update'dan oldin queue'dagi SENT items'ni ACK kutish (F.C31).

        Update mid-upload qilinmasin — pending items yo'qoladi.
        Wait dan keyin qoldiqlar PENDING'ga qaytariladi (retry).

        Args:
            queue: LocalQueue instance
            max_wait_sec: Maksimal kutish

        Returns:
            int: Qoldiq SENT items soni (0 ideal)
        """
        import asyncio as _asyncio
        start = _asyncio.get_event_loop().time()
        while _asyncio.get_event_loop().time() - start < max_wait_sec:
            try:
                stats = queue.get_stats()
                sent_count = stats.get("sent", 0)
                if sent_count == 0:
                    return 0
                self.logger.info("Queue drain: %d ta SENT ACK kutilmoqda", sent_count)
            except Exception:
                pass
            await _asyncio.sleep(1.0)

        # Wait timeout — qoldiq SENT'ni PENDING'ga (restart'da retry)
        try:
            queue.execute(
                "UPDATE queue SET status = 'pending' WHERE status = 'sent'"
            )
        except Exception as e:
            self.logger.error("SENT -> PENDING xato: %s", e)
        return -1  # Timeout

    async def apply_update(self, queue=None) -> bool:
        """
        Yangilashni qo'llash.

        To'liq yangilash jarayonini boshqaradi:
        wait_queue_drain (S1.W3) -> download -> verify -> backup ->
        stop service -> replace -> start service

        Args:
            queue: LocalQueue instance — pending uploads kutish uchun.
                None bo'lsa, queue drain bosqichi o'tkazib yuboriladi.

        Returns:
            bool: Yangilash muvaffaqiyatli
        """
        if not self._update_info:
            self.logger.error("Yangilash ma'lumotlari yo'q")
            return False

        try:
            # S1.W3 — Pending uploads tugashini kutish (mid-upload safety).
            # Bu queue'da SENT items qolib ketmasligi uchun. Timeout
            # bo'lsa, SENT items'lar PENDING ga qaytariladi (retry).
            if queue is not None:
                self.logger.info("Update oldidan queue drain kutilmoqda...")
                remaining = await self.wait_queue_drain(queue, max_wait_sec=30)
                if remaining == 0:
                    self.logger.info("Queue drain: barcha pending yakunlandi")
                elif remaining < 0:
                    self.logger.warning(
                        "Queue drain timeout — SENT items PENDING ga qaytarildi"
                    )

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

    # Arxiv ochish xavfsizlik limitlari
    _MAX_EXTRACT_BYTES = 500 * 1024 * 1024  # 500 MB (decompression bomb himoyasi)
    _MAX_EXTRACT_ENTRIES = 10_000           # fayllar soni cheklovi

    def _extract_update(self, archive_path: Path) -> bool:
        """
        Yangilash arxivini XAVFSIZ ochish.

        Himoyalar (defense-in-depth — download imzo/hash tasdiqlangan
        bo'lsa ham, markaziy server buzilsa ZIP zararli bo'lishi mumkin):
            1. Zip Slip / path traversal: har bir entry yo'li extract
               papkasi ICHIDA ekanligi tekshiriladi (absolyut yo'l, `..`,
               symlink — rad qilinadi).
            2. Decompression bomb: HAQIQIY yozilgan baytlar sanaladi
               (header'dagi yolg'on hajmga ishonmaymiz) — limitdan oshsa
               to'xtatiladi va ochilgan fayllar tozalanadi.
            3. Entries soni cheklovi (juda ko'p kichik fayl DoS'i).

        Args:
            archive_path: Arxiv fayli yo'li

        Returns:
            bool: Muvaffaqiyatli (va xavfsiz) ochildi
        """
        import stat
        import zipfile

        extract_dir = self.temp_path / "extracted"
        try:
            extract_dir.mkdir(parents=True, exist_ok=True)
            extract_root = extract_dir.resolve()
            total_written = 0

            with zipfile.ZipFile(archive_path, "r") as zip_ref:
                infos = zip_ref.infolist()
                if len(infos) > self._MAX_EXTRACT_ENTRIES:
                    self.logger.error(
                        "Arxivda juda ko'p entry (%d > %d) — rad qilindi",
                        len(infos), self._MAX_EXTRACT_ENTRIES,
                    )
                    return False

                for info in infos:
                    name = info.filename

                    # 1a. Absolyut yo'l yoki '..' segment — darhol rad
                    parts = Path(name).parts
                    if name.startswith(("/", "\\")) or ".." in parts:
                        self.logger.error(
                            "Xavfli arxiv yo'li (path traversal): %r", name
                        )
                        return False

                    # 1b. Symlink (unix external_attr yuqori 16 bit) — rad
                    if stat.S_ISLNK(info.external_attr >> 16):
                        self.logger.error("Arxivda symlink — rad: %r", name)
                        return False

                    # 1c. Yakuniy yo'l extract_root ICHIDA ekanligini tasdiq
                    target = (extract_root / name).resolve()
                    if target != extract_root and not target.is_relative_to(
                        extract_root
                    ):
                        self.logger.error(
                            "Arxiv yo'li papkadan chiqib ketadi: %r", name
                        )
                        return False

                    # Papka entry — yaratamiz va davom etamiz
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue

                    target.parent.mkdir(parents=True, exist_ok=True)

                    # 2. Entry'ni bo'lakma-bo'lak ochib, haqiqiy hajmni sanash
                    with zip_ref.open(info, "r") as src, open(target, "wb") as dst:
                        while True:
                            chunk = src.read(64 * 1024)
                            if not chunk:
                                break
                            total_written += len(chunk)
                            if total_written > self._MAX_EXTRACT_BYTES:
                                self.logger.error(
                                    "Arxiv juda katta ochiladi (>%d MB) — "
                                    "decompression bomb shubhasi, rad qilindi",
                                    self._MAX_EXTRACT_BYTES // (1024 * 1024),
                                )
                                # Yarim ochilgan faylni yopib, tozalaymiz
                                dst.close()
                                shutil.rmtree(extract_dir, ignore_errors=True)
                                return False
                            dst.write(chunk)

            self.logger.info(
                "Arxiv xavfsiz ochildi (%d entry, %.1f MB)",
                len(infos), total_written / (1024 * 1024),
            )
            return True

        except Exception as e:
            self.logger.error(f"Arxiv ochishda xato: {e}")
            # Xato holatida yarim ochilgan fayllarni qoldirmaymiz
            shutil.rmtree(extract_dir, ignore_errors=True)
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

    # A3 — Service restart helper'lar (Windows Service + script fallback)
    SERVICE_NAME = "SchoolMonitoringAgent"

    def _is_running_as_service(self) -> bool:
        """Agent Windows Service sifatida ishlayaptimi?"""
        import os
        # Service rejimda PARENT_PROCESS = services.exe
        try:
            import psutil
            parent = psutil.Process(os.getppid()).name().lower()
            return "services" in parent
        except Exception:
            return False

    def _stop_service(self) -> bool:
        """Windows xizmatini to'xtatish — sc.exe to'liq yo'l."""
        import os
        import subprocess
        sc = os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"), "System32", "sc.exe"
        )
        try:
            subprocess.run(
                [sc, "stop", self.SERVICE_NAME],
                capture_output=True, text=True, shell=False, timeout=30
            )
            self.logger.info("Xizmat to'xtatildi")
            return True
        except Exception as e:
            self.logger.error("Xizmat to'xtatishda xato: %s", e)
            return False

    def _start_service(self) -> bool:
        """Windows xizmatini ishga tushirish — sc.exe to'liq yo'l."""
        import os
        import subprocess
        sc = os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"), "System32", "sc.exe"
        )
        try:
            subprocess.run(
                [sc, "start", self.SERVICE_NAME],
                capture_output=True, text=True, shell=False, timeout=30
            )
            self.logger.info("Xizmat ishga tushirildi")
            return True
        except Exception as e:
            self.logger.error("Xizmat ishga tushirishda xato: %s", e)
            return False

    def trigger_self_restart(self) -> bool:
        """
        A3 — Update apply qilingandan keyin agent restart.

        Service rejimda: `sc restart` orqali (avval stop, keyin start).
        Script rejimda: `os.execv` orqali joriy process'ni yangi
        Python binary bilan almashtiradi (in-place restart).

        Returns:
            bool: Restart trigger qilindi (process bu nuqtadan keyin
            ishlamasligi mumkin)
        """
        import os
        import sys
        try:
            if self._is_running_as_service():
                # Service rejim — restart sc orqali
                self.logger.info("Service restart qilinmoqda...")
                self._stop_service()
                import time
                time.sleep(2)
                self._start_service()
                return True
            else:
                # Script rejim — os.execv (in-place restart)
                self.logger.info("Script restart qilinmoqda (os.execv)...")
                python = sys.executable
                argv = [python] + sys.argv
                # NB: bu nuqtadan keyin kod ishlamaydi
                os.execv(python, argv)
                return True
        except Exception as e:
            self.logger.error("Self-restart xatosi: %s", e)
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
    def update_info(self) -> UpdateInfo | None:
        """Yangilash ma'lumotlari (agar mavjud)."""
        return self._update_info

    @property
    def update_available(self) -> bool:
        """Yangi versiya mavjudmi."""
        return self._update_info is not None
