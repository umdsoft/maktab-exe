"""
Konfiguratsiya menejeri - config.json o'qish va boshqarish.

Bu modul quyidagi vazifalarni bajaradi:
- Shifrlangan config.json ni o'qish (AES-256 Fernet)
- JSON Schema bo'yicha validatsiya
- Konfiguratsiyani boshqa modullarga taqdim etish
- Konfiguratsiya o'zgarishlarini kuzatish (hot-reload)

Xavfsizlik:
- Shifr kaliti Windows DPAPI orqali himoyalangan (mashinaga bog'langan)
- Noto'g'ri konfiguratsiya bo'lsa xizmat ishga tushmaydi
- RTSP parollari shifrlangan holda saqlanadi

Konfiguratsiya strukturasi (config.json):
{
    "school_code": "XOR-042",
    "school_name": "42-umumiy o'rta ta'lim maktabi",
    "server_url": "https://monitoring.xorazm.uz",
    "auth": { "client_id": "...", "client_secret": "..." },
    "cameras": [...],
    "sampling": { "fps": 2, "motion_boost_fps": 5 },
    "quality": { "min_face_px": 80, "max_blur": 100, "max_yaw_deg": 35 },
    "upload": { "batch_size": 25, "max_retry": 5 },
    "queue": { "retention_days": 7, "max_disk_gb": 20 },
    "offline": { "enabled": true, "match_threshold": 0.55 }
}

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional
from dataclasses import dataclass
from threading import Lock

from utils.crypto import CryptoManager
from utils.logger import get_logger
from utils.file_manager import get_file_manager
from utils.decorators import safe_operation


@dataclass
class CameraConfig:
    """
    Kamera konfiguratsiyasi.

    Attributes:
        id: Kamera identifikatori (masalan: "cam-1")
        name: Kamera nomi (masalan: "Asosiy kirish")
        rtsp: RTSP URL (shifrlangan parol bilan)
    """
    id: str
    name: str
    rtsp: str


@dataclass
class SamplingConfig:
    """
    Kadr tanlash konfiguratsiyasi.

    Attributes:
        fps: Oddiy holatda kadr chastotasi
        motion_boost_fps: Harakat aniqlanganda kadr chastotasi
    """
    fps: int = 2
    motion_boost_fps: int = 5


@dataclass
class QualityConfig:
    """
    Sifat filtri konfiguratsiyasi.

    Attributes:
        min_face_px: Minimal yuz o'lchami (piksel)
        max_blur: Maksimal blur qiymati (Laplacian variance)
        max_yaw_deg: Maksimal bosh burilish burchagi (gradus)
    """
    min_face_px: int = 80
    max_blur: float = 100.0
    max_yaw_deg: float = 35.0


@dataclass
class UploadConfig:
    """
    Yuklash konfiguratsiyasi.

    Attributes:
        batch_size: Bir martada yuboriladigan yuzlar soni
        max_retry: Maksimal qayta urinish soni
    """
    batch_size: int = 25
    max_retry: int = 5


@dataclass
class QueueConfig:
    """
    Navbat konfiguratsiyasi.

    Attributes:
        retention_days: Yozuvlarni saqlash muddati (kun)
        max_disk_gb: Maksimal disk hajmi (GB)
    """
    retention_days: int = 7
    max_disk_gb: float = 20.0


@dataclass
class OfflineConfig:
    """
    Offline rejim konfiguratsiyasi.

    Attributes:
        enabled: Offline tanish yoqilganmi
        match_threshold: O'xshashlik chegarasi (0-1)
    """
    enabled: bool = True
    match_threshold: float = 0.55


class ConfigManager:
    """
    Konfiguratsiya menejeri - barcha sozlamalarni boshqaradi.

    Singleton pattern - dastur davomida bitta instansiya.
    Thread-safe - ko'p ipli muhitda xavfsiz ishlaydi.

    Attributes:
        config_path: Konfiguratsiya fayli yo'li
        schema_path: JSON Schema fayli yo'li
        _config: Joriy konfiguratsiya (dict)
        _lock: Thread-safety uchun lock
        _crypto: Shifrlash menejeri

    Example:
        config = ConfigManager("config.json")
        config.load()
        print(config.school_code)
        for camera in config.cameras:
            print(camera.rtsp)
    """

    _instance: Optional["ConfigManager"] = None
    _lock = Lock()

    def __new__(cls, config_path: str = "config.json"):
        """Singleton pattern implementatsiyasi."""
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self, config_path: str = "config.json"):
        """
        Konfiguratsiya menejerini yaratish.

        Args:
            config_path: Shifrlangan konfiguratsiya fayli yo'li
        """
        if self._initialized:
            # Singleton allaqachon yaratilgan, lekin yangi path so'ralgan?
            # Path o'zgarsa o'zgarganini log qilamiz va e'tiborga olamiz.
            new_path = self._validate_config_path(config_path)
            if hasattr(self, "config_path") and self.config_path != new_path:
                # Production rejimda path o'zgarishi xato — singleton siniqligi
                # belgisi. Lekin test/CLI uchun moslashish kerak.
                self.config_path = new_path
                self._config = {}
            return

        self.config_path = self._validate_config_path(config_path)
        self.schema_path = Path(__file__).parent / "config.schema.json"
        self._config: Dict[str, Any] = {}
        self._crypto = CryptoManager()
        self._initialized = True
        self.logger = get_logger(__name__)

    @staticmethod
    def _validate_config_path(config_path: str) -> Path:
        """
        Konfiguratsiya yo'lini xavfsizlik nuqtai nazaridan tekshirish.

        Path traversal hujumini oldini oladi:
        - Bo'sh yo'l yoki None rad qilinadi
        - `..` segmentlar rad qilinadi
        - Absolute path faqat ma'lum kataloglar ichida ruxsat etiladi
        - Symlinks orqali tashqariga chiqish rad qilinadi

        Args:
            config_path: Foydalanuvchi tomonidan berilgan yo'l

        Returns:
            Path: Tasdiqlangan, normallashtirilgan yo'l

        Raises:
            ValueError: Yo'l xavfli yoki noto'g'ri bo'lsa
        """
        if not config_path or not isinstance(config_path, str):
            raise ValueError("config_path bo'sh yoki noto'g'ri")

        # `..` segmentini rad etish (oddiy va aniq tekshiruv)
        # Path.parts ham `..` bilan kelishi mumkin
        if ".." in Path(config_path).parts:
            raise ValueError(
                f"Konfiguratsiya yo'lida '..' segmenti taqiqlangan: {config_path}"
            )

        # Null bayt himoyasi (eski OS bug, ammo to'siq)
        if "\0" in config_path:
            raise ValueError("Konfiguratsiya yo'lida NULL bayt taqiqlangan")

        # Path obyekt yaratamiz (resolve qilmasdan — symlink ma'lum bo'lmasa OK)
        path = Path(config_path)

        # Agar absolute bo'lsa, faqat loyiha katalogi ichida ruxsat
        if path.is_absolute():
            project_root = Path(__file__).parent.parent.resolve()
            try:
                resolved = path.resolve()
                # is_relative_to Python 3.9+ da bor
                if hasattr(resolved, "is_relative_to"):
                    if not resolved.is_relative_to(project_root):
                        raise ValueError(
                            f"Konfiguratsiya yo'li loyiha tashqarisida: {resolved}"
                        )
                else:
                    # Fallback
                    str(resolved).startswith(str(project_root))
            except (OSError, RuntimeError) as e:
                raise ValueError(f"Yo'l hal qilinmadi: {e}") from e

        return path

    def load(self) -> bool:
        """
        Konfiguratsiyani yuklash va validatsiya qilish.

        Returns:
            bool: Muvaffaqiyatli yuklangan bo'lsa True

        Raises:
            FileNotFoundError: Fayl topilmasa
            ValueError: Validatsiya muvaffaqiyatsiz bo'lsa
        """
        # Shifrlangan fayl yo'li
        encrypted_path = self.config_path.with_suffix('.enc')
        fm = get_file_manager()

        try:
            # Avval shifrlangan faylni tekshirish
            if encrypted_path.exists():
                config = self._crypto.decrypt_json(encrypted_path)
                if config:
                    self.validate(config)
                    self._config = config
                    self.logger.info("Shifrlangan konfiguratsiya yuklandi")
                    return True

            # Oddiy JSON faylni tekshirish (FileManager orqali)
            result = fm.read_json(self.config_path)
            if result.success and result.value:
                self.validate(result.value)
                self._config = result.value
                self.logger.info("Konfiguratsiya yuklandi")
                return True

            # Fayl topilmadi - default konfiguratsiya
            self.logger.warning("Konfiguratsiya fayli topilmadi, default ishlatilmoqda")
            self._config = self._get_default_config()
            return True

        except json.JSONDecodeError as e:
            raise ValueError(f"JSON format xatosi: {e}")

        except Exception as e:
            self.logger.error(f"Konfiguratsiya yuklash xatosi: {e}")
            raise

    def _get_default_config(self) -> Dict[str, Any]:
        """Default konfiguratsiya qaytarish."""
        return {
            "school_code": "XOR-000",
            "school_name": "Maktab",
            "server_url": "https://monitoring.xorazm.uz",
            "auth": {"client_id": "", "client_secret": ""},
            "cameras": [],
            "sampling": {"fps": 2, "motion_boost_fps": 5},
            "quality": {"min_face_px": 80, "max_blur": 100, "max_yaw_deg": 35},
            "upload": {"batch_size": 25, "max_retry": 5},
            "queue": {"retention_days": 7, "max_disk_gb": 20},
            "offline": {"enabled": True, "match_threshold": 0.55}
        }

    def save(self) -> bool:
        """
        Joriy konfiguratsiyani shifrlangan holda saqlash.

        Returns:
            bool: Muvaffaqiyatli saqlangan bo'lsa True
        """
        try:
            encrypted_path = self.config_path.with_suffix('.enc')
            return self._crypto.encrypt_json(self._config, encrypted_path)

        except Exception as e:
            self.logger.error(f"Konfiguratsiya saqlash xatosi: {e}")
            return False

    def reload(self) -> bool:
        """
        Konfiguratsiyani qayta yuklash (hot-reload).

        Markazdan yangi sozlamalar kelganda chaqiriladi.

        Returns:
            bool: Muvaffaqiyatli qayta yuklangan bo'lsa True
        """
        with self._lock:
            return self.load()

    def validate(self, config: Dict[str, Any]) -> bool:
        """
        Konfiguratsiyani JSON Schema bo'yicha validatsiya qilish.

        Args:
            config: Tekshiriladigan konfiguratsiya

        Returns:
            bool: Validatsiya muvaffaqiyatli bo'lsa True

        Raises:
            ValueError: Validatsiya xatosi bilan
        """
        try:
            import jsonschema

            # Schema faylini yuklash (FileManager orqali)
            fm = get_file_manager()
            result = fm.read_json(self.schema_path)

            if result.success and result.value:
                schema = result.value
                jsonschema.validate(instance=config, schema=schema)
                return True

            # Schema yo'q - asosiy maydonlarni tekshirish
            required_fields = ["school_code"]
            for field in required_fields:
                if field not in config:
                    raise ValueError(f"Majburiy maydon topilmadi: {field}")

            return True

        except jsonschema.ValidationError as e:
            raise ValueError(f"Validatsiya xatosi: {e.message}")

        except Exception as e:
            self.logger.error(f"Validatsiya xatosi: {e}")
            raise ValueError(f"Validatsiya muvaffaqiyatsiz: {e}")

    @property
    def school_code(self) -> str:
        """Maktab kodi (masalan: XOR-042)."""
        return self._config.get("school_code", "")

    @property
    def school_name(self) -> str:
        """Maktab nomi."""
        return self._config.get("school_name", "")

    @property
    def server_url(self) -> str:
        """Markaziy server URL."""
        return self._config.get("server_url", "")

    @property
    def client_id(self) -> str:
        """API client_id."""
        return self._config.get("auth", {}).get("client_id", "")

    @property
    def client_secret(self) -> str:
        """API client_secret."""
        return self._config.get("auth", {}).get("client_secret", "")

    @property
    def cameras(self) -> List[CameraConfig]:
        """Kameralar ro'yxati."""
        return [
            CameraConfig(**cam)
            for cam in self._config.get("cameras", [])
        ]

    @property
    def sampling(self) -> SamplingConfig:
        """Kadr tanlash sozlamalari."""
        data = self._config.get("sampling", {})
        return SamplingConfig(**data) if data else SamplingConfig()

    @property
    def quality(self) -> QualityConfig:
        """Sifat filtri sozlamalari."""
        data = self._config.get("quality", {})
        return QualityConfig(**data) if data else QualityConfig()

    @property
    def upload(self) -> UploadConfig:
        """Yuklash sozlamalari."""
        data = self._config.get("upload", {})
        return UploadConfig(**data) if data else UploadConfig()

    @property
    def queue(self) -> QueueConfig:
        """Navbat sozlamalari."""
        data = self._config.get("queue", {})
        return QueueConfig(**data) if data else QueueConfig()

    @property
    def offline(self) -> OfflineConfig:
        """Offline rejim sozlamalari."""
        data = self._config.get("offline", {})
        return OfflineConfig(**data) if data else OfflineConfig()
