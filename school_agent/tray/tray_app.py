"""
System tray ilovasi - holat indikatori.

Bu modul quyidagi vazifalarni bajaradi:
- Windows system tray'da ikona ko'rsatish
- Holat bo'yicha rang o'zgartirish (yashil/sariq/qizil)
- O'ng tugma menyusi (Holat, Loglar, Versiya, Chiqish)
- Tooltip (maktab kodi, online/offline, navbat hajmi)

Kutubxona: pystray + Pillow

Ikonalar:
- Yashil: Online, ishlayapti
- Sariq: Offline, navbat to'lmoqda
- Qizil: Xato, e'tibor kerak

Example:
    tray = TrayApp(
        school_code="XOR-042",
        version="1.0.0"
    )

    tray.set_status(TrayStatus.ONLINE)
    tray.set_queue_size(42)
    tray.run()  # Blokirovchi

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import pystray
from PIL import Image

from utils.logger import get_logger


class TrayStatus(Enum):
    """Tray holatlari."""
    STARTING = "starting"  # Ishga tushmoqda
    ONLINE = "online"      # Internet bor, ishlayapti
    OFFLINE = "offline"    # Internet yo'q, offline rejim
    ERROR = "error"        # Xato yuz berdi
    STOPPED = "stopped"    # To'xtatilgan


@dataclass
class TrayState:
    """
    Tray holat ma'lumotlari.

    Attributes:
        status: Joriy holat
        school_code: Maktab kodi
        queue_size: Navbatdagi yuzlar soni
        cameras_online: Online kameralar soni
        cameras_total: Jami kameralar soni
        last_error: Oxirgi xato xabari
    """
    status: TrayStatus = TrayStatus.STARTING
    school_code: str = ""
    queue_size: int = 0
    cameras_online: int = 0
    cameras_total: int = 0
    last_error: str | None = None


class TrayApp:
    """
    System tray ilovasi.

    Windows system tray'da agent holatini ko'rsatadi.
    Foydalanuvchiga qisqa ma'lumot va nazorat imkonini beradi.

    Attributes:
        state: Joriy holat ma'lumotlari
        version: Agent versiyasi
        _icon: pystray.Icon obyekti
        _icons: Holat bo'yicha ikonalar
        _on_exit: Chiqish callback'i
        _admin_password: Admin parol (chiqish uchun)

    Menyu elementlari:
        - Holat: Joriy holat ko'rsatiladi
        - Loglarni ochish: Log papkasini ochadi
        - Versiya: Agent versiyasi
        - Chiqish: Admin parol bilan dasturdan chiqish

    Tooltip formati:
        "Maktab Agent - XOR-042
        Holat: Online
        Navbat: 42 ta yuz"

    Example:
        tray = TrayApp(school_code="XOR-042", version="1.0.0")
        tray.on_exit(shutdown_callback)
        tray.start()  # Non-blocking (alohida thread)

        # Holat yangilash
        tray.set_status(TrayStatus.OFFLINE)
        tray.set_queue_size(100)
    """

    # Ikon fayllari
    ICON_PATH = Path(__file__).parent.parent / "assets" / "icons"

    def __init__(
        self,
        school_code: str,
        version: str,
        admin_password: str | None = None,
        data_dir: str | None = None,
    ):
        """
        Tray ilovasini yaratish.

        Parol manbai (priority bo'yicha):
            1. `admin_password` argument (explicit, masalan, sozlamalar UI orqali)
            2. `AGENT_ADMIN_PASSWORD` env variable
            3. `data_dir/auth.dat` (web SessionAuth bilan SHARED — yagona parol)
            4. None — chiqish parol siz (faqat ogohlantirish bilan)

        Args:
            school_code: Maktab kodi
            version: Agent versiyasi
            admin_password: Chiqish uchun admin parol (RAM da plaintext qoladi —
                tavsiya etilmaydi). None bo'lsa, env/auth.dat dan o'qiladi.
            data_dir: SessionAuth uchun katalog (auth.dat o'qish).
                None bo'lsa, default `data/`.
        """
        import os as _os
        self.state = TrayState(school_code=school_code)
        self.version = version
        # SessionAuth orqali web bilan SHARED parol (RAM da plaintext yo'q,
        # PBKDF2 600k bilan hash, Fernet bilan shifrlangan).
        self._auth = None
        self._fallback_password = None

        if admin_password:
            # Explicit arg — eski API uchun (RAM da plaintext, ogohlantiramiz)
            self._fallback_password = admin_password
        else:
            env_pw = _os.environ.get("AGENT_ADMIN_PASSWORD")
            if env_pw:
                self._fallback_password = env_pw
            else:
                # SessionAuth dan o'qish (web bilan shared)
                try:
                    from web.security import SessionAuth
                    _dd = data_dir or str(
                        Path(__file__).parent.parent / "data"
                    )
                    self._auth = SessionAuth(_dd)
                except Exception as e:
                    # Web modul ulanmadi — parol siz rejim (xavfsiz emas)
                    self._fallback_password = None
                    # Log warning — operator bilishi kerak
                    import logging
                    logging.getLogger(__name__).warning(
                        "SessionAuth yuklanmadi (%s) — tray exit parol siz", e
                    )

        self._icon: pystray.Icon | None = None
        self._icons: dict = {}
        self._thread: threading.Thread | None = None
        self._on_exit: Callable | None = None
        self._running = False
        self.logger = get_logger(__name__)

        self._load_icons()

    def start(self) -> None:
        """Tray ilovasini ishga tushirish (non-blocking)."""
        if self._running:
            return

        self._running = True
        self._thread = threading.Thread(
            target=self.run,
            name="TrayApp",
            daemon=True
        )
        self._thread.start()
        self.logger.info("Tray ilovasi ishga tushdi")

    def stop(self) -> None:
        """Tray ilovasini to'xtatish."""
        if not self._running:
            return

        self._running = False
        if self._icon:
            self._icon.stop()
        self.logger.info("Tray ilovasi to'xtatildi")

    def run(self) -> None:
        """Tray ilovasini ishga tushirish (blocking)."""
        self._icon = pystray.Icon(
            name="SchoolAgent",
            icon=self._icons.get(TrayStatus.STARTING),
            title=self._get_tooltip(),
            menu=self._create_menu()
        )
        self._icon.run()

    def set_status(self, status: TrayStatus) -> None:
        """
        Holat yangilash va ikona o'zgartirish.

        Args:
            status: Yangi holat
        """
        self.state.status = status
        self._update_icon()

    def set_queue_size(self, size: int) -> None:
        """
        Navbat hajmini yangilash.

        Args:
            size: Navbatdagi yuzlar soni
        """
        self.state.queue_size = size
        self._update_icon()

    def set_cameras(self, online: int, total: int) -> None:
        """
        Kameralar holatini yangilash.

        Args:
            online: Online kameralar soni
            total: Jami kameralar soni
        """
        self.state.cameras_online = online
        self.state.cameras_total = total
        self._update_icon()

    def set_error(self, error_message: str) -> None:
        """
        Xato holatini o'rnatish.

        Args:
            error_message: Xato xabari
        """
        self.state.status = TrayStatus.ERROR
        self.state.last_error = error_message
        self._update_icon()

    def on_exit(self, callback: Callable) -> None:
        """
        Chiqish callback'ini o'rnatish.

        Args:
            callback: Chiqish funksiyasi
        """
        self._on_exit = callback

    def _load_icons(self) -> None:
        """Holat ikonalarini yuklash."""
        # Rangli ikonalar yaratish (har holat uchun)
        colors = {
            TrayStatus.STARTING: (128, 128, 128),  # Kulrang
            TrayStatus.ONLINE: (0, 200, 0),        # Yashil
            TrayStatus.OFFLINE: (255, 200, 0),     # Sariq
            TrayStatus.ERROR: (255, 50, 50),       # Qizil
            TrayStatus.STOPPED: (100, 100, 100),   # To'q kulrang
        }

        for status, color in colors.items():
            # 64x64 rasm yaratish
            img = Image.new('RGBA', (64, 64), (0, 0, 0, 0))

            # Doira chizish
            from PIL import ImageDraw
            draw = ImageDraw.Draw(img)
            draw.ellipse([8, 8, 56, 56], fill=color, outline=(255, 255, 255))

            self._icons[status] = img

    def _create_menu(self) -> pystray.Menu:
        """Kontekst menyusini yaratish."""
        return pystray.Menu(
            pystray.MenuItem(
                lambda text: f"Holat: {self._get_status_text()}",
                self._on_status_click
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Loglarni ochish",
                self._on_logs_click
            ),
            pystray.MenuItem(
                f"Versiya: {self.version}",
                None,
                enabled=False
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Chiqish",
                self._on_exit_click
            )
        )

    def _get_tooltip(self) -> str:
        """Joriy tooltip matnini yaratish."""
        lines = [
            f"Maktab Agent - {self.state.school_code}",
            f"Holat: {self._get_status_text()}",
        ]

        if self.state.queue_size > 0:
            lines.append(f"Navbat: {self.state.queue_size} ta yuz")

        if self.state.cameras_total > 0:
            lines.append(
                f"Kameralar: {self.state.cameras_online}/{self.state.cameras_total}"
            )

        return "\n".join(lines)

    def _get_status_text(self) -> str:
        """Holat matnini olish (o'zbek tilida)."""
        status_texts = {
            TrayStatus.STARTING: "Ishga tushmoqda...",
            TrayStatus.ONLINE: "Online",
            TrayStatus.OFFLINE: "Offline",
            TrayStatus.ERROR: "Xato!",
            TrayStatus.STOPPED: "To'xtatilgan",
        }
        return status_texts.get(self.state.status, "Noma'lum")

    def _on_status_click(self, icon, item) -> None:
        """Holat menyusi bosilganda."""
        # Hech narsa qilmaydi - faqat ko'rsatish uchun
        pass

    def _on_logs_click(self, icon, item) -> None:
        """Loglar menyusi bosilganda."""
        import subprocess

        log_dir = Path(__file__).parent.parent / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)

        # Windows Explorer da ochish
        subprocess.Popen(['explorer', str(log_dir)])

    def _on_exit_click(self, icon, item) -> None:
        """Chiqish menyusi bosilganda (parol so'raydi)."""
        if self._ask_password():
            self.logger.info("Foydalanuvchi chiqishni tasdiqladi")
            if self._on_exit:
                self._on_exit()
            self.stop()

    def _ask_password(self) -> bool:
        """Admin parolini so'rash (dialog)."""
        import tkinter as tk
        from tkinter import simpledialog

        # Yashirin root oyna
        root = tk.Tk()
        root.withdraw()

        # Parol so'rash
        password = simpledialog.askstring(
            "Admin paroli",
            "Chiqish uchun admin parolini kiriting:",
            show='*',
            parent=root
        )

        root.destroy()

        # Parol tekshirish — SessionAuth (PBKDF2 600k, RAM da hash siz)
        # yoki fallback (env/explicit, kam xavfsiz).
        is_valid = False
        if password is None:
            return False
        if self._auth is not None:
            is_valid = self._auth.verify_password(password)
        elif self._fallback_password is not None:
            # Constant-time compare
            import hmac
            is_valid = hmac.compare_digest(
                str(password), str(self._fallback_password)
            )
        else:
            # Hech qanday parol manbai yo'q — chiqish ruxsat berilmaydi
            import tkinter.messagebox as messagebox
            messagebox.showerror(
                "Xato",
                "Admin parol sozlanmagan. "
                "Sozlamalar UI orqali parol o'rnating yoki "
                "AGENT_ADMIN_PASSWORD env o'rnating.",
            )
            return False

        if is_valid:
            return True

        # Noto'g'ri parol
        import tkinter.messagebox as messagebox
        messagebox.showerror("Xato", "Parol noto'g'ri!")
        return False

    def _update_icon(self) -> None:
        """Ikonani holat bo'yicha yangilash."""
        if self._icon:
            new_icon = self._icons.get(self.state.status)
            if new_icon:
                self._icon.icon = new_icon
            self._icon.title = self._get_tooltip()

    @property
    def is_running(self) -> bool:
        """Tray ishlayotgan holatda mi."""
        return self._running
