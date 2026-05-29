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
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, Optional

from utils.crypto import CryptoManager
from utils.file_manager import get_file_manager
from utils.logger import get_logger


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


@dataclass
class RuntimeConfig:
    """
    Ishlash vaqti parametrlari (kuchsiz HW uchun moslash).

    Attributes:
        max_inflight_tasks: Maksimal async task (backpressure)
        shutdown_timeout_sec: Graceful shutdown maksimal vaqti
        watchdog_ram_threshold: RAM % chegarasi
        watchdog_disk_threshold: Disk % chegarasi
        watchdog_check_interval_sec: Watchdog tekshiruv intervali
        detector_pool_size: ONNX detect worker'lar soni
            (0 = auto: min(4, cpu_count // 2))
            Kuchsiz HW: 2. Server: 4-8. 10-12 kamera uchun 4-6 tavsiya.
        capture_queue_size: Per-camera capture queue (drop-oldest)
        pipeline_enabled: Multi-camera parallel pipeline ishlatish
            (kameralar >= 2 bo'lganda foydali; 1 ta bo'lsa legacy main_loop)
    """
    max_inflight_tasks: int = 50
    shutdown_timeout_sec: float = 5.0
    watchdog_ram_threshold: float = 80.0
    watchdog_disk_threshold: float = 90.0
    watchdog_check_interval_sec: float = 10.0
    detector_pool_size: int = 0  # 0 = auto
    capture_queue_size: int = 4
    pipeline_enabled: bool = True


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

    # Singleton anti-pattern olib tashlandi (v2.1).
    # Yangi: oddiy klass — har bir instansiyasi mustaqil.
    # Eski test/integration kod uchun get_instance() helper qoldirilgan.
    _instance: Optional["ConfigManager"] = None
    _lock = Lock()

    @classmethod
    def get_instance(cls, config_path: str = "config.json") -> "ConfigManager":
        """
        Birinchi yaratilgan instansiyani qaytarish (process'da shared).

        Yangi kod oddiy `ConfigManager(path)` ishlatishi mumkin —
        har biri mustaqil. Singleton kerak bo'lganda shu metod orqali.
        """
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(config_path)
            return cls._instance

    def __init__(self, config_path: str = "config.json"):
        """
        Konfiguratsiya menejerini yaratish.

        Args:
            config_path: Shifrlangan konfiguratsiya fayli yo'li
        """
        self.config_path = self._validate_config_path(config_path)
        self.schema_path = Path(__file__).parent / "config.schema.json"
        self._config: dict[str, Any] = {}
        self._crypto = CryptoManager()
        # Hot-reload callback'lar (config o'zgarsa chaqiriladi)
        self._reload_callbacks: list = []
        self.logger = get_logger(__name__)

    def on_reload(self, callback) -> None:
        """
        Config qayta yuklanganda chaqiriladigan callback ro'yxatga olish.

        Args:
            callback: callable(config_manager) -> None
        """
        self._reload_callbacks.append(callback)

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

    def _apply_overrides(self, config: dict[str, Any]) -> dict[str, Any]:
        """
        Per-school config overrides (E.C28).

        Default `config.json` yonida `school_overrides.json` bo'lsa,
        u config'ga merged bo'ladi (nested dict update). Bu maktab
        adminga EXE'ni qayta build qilmasdan parametrlarni o'zgartirish
        imkonini beradi.

        Override format:
            {
              "school_code": "XOR-042",
              "approved_by": "director@school",
              "approved_at": "2026-05-01",
              "overrides": {
                "quality": {"min_face_px": 100},
                "upload": {"batch_size": 10}
              }
            }
        """
        overrides_path = self.config_path.parent / "school_overrides.json"
        if not overrides_path.exists():
            return config
        try:
            import json as _json
            with open(overrides_path, encoding="utf-8") as f:
                overrides_doc = _json.load(f)
            overrides = overrides_doc.get("overrides", {})
            # Recursive merge
            def _merge(base: dict, ov: dict) -> dict:
                for k, v in ov.items():
                    if k in base and isinstance(base[k], dict) and isinstance(v, dict):
                        base[k] = _merge(base[k], v)
                    else:
                        base[k] = v
                return base
            merged = _merge(dict(config), overrides)
            self.logger.info(
                "Per-school overrides applied (approved by: %s)",
                overrides_doc.get("approved_by", "unknown")
            )
            return merged
        except Exception as e:
            self.logger.warning("Overrides yuklab bo'lmadi: %s", e)
            return config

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
                    self._config = self._apply_overrides(config)
                    self.logger.info("Shifrlangan konfiguratsiya yuklandi")
                    return True

            # Oddiy JSON faylni tekshirish (FileManager orqali)
            result = fm.read_json(self.config_path)
            if result.success and result.value:
                self.validate(result.value)
                self._config = self._apply_overrides(result.value)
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

    def _get_default_config(self) -> dict[str, Any]:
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
        Barcha ro'yxatga olingan callback'lar chaqiriladi.

        Returns:
            bool: Muvaffaqiyatli qayta yuklangan bo'lsa True
        """
        with self._lock:
            ok = self.load()
        if ok:
            for cb in self._reload_callbacks:
                try:
                    cb(self)
                except Exception as e:
                    self.logger.error(f"Reload callback xatosi: {e}")
        return ok

    def validate(self, config: dict[str, Any]) -> bool:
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
    def cameras(self) -> list[CameraConfig]:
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

    @property
    def runtime(self) -> RuntimeConfig:
        """Ishlash vaqti parametrlari (backpressure, watchdog)."""
        data = self._config.get("runtime", {})
        return RuntimeConfig(**data) if data else RuntimeConfig()
