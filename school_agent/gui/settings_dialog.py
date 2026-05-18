"""
Asosiy sozlash oynasi - Barcha sozlamalarni boshqarish.

Bu modul quyidagi vazifalarni bajaradi:
- Maktab ma'lumotlarini sozlash (kod, nom, server)
- Kameralar, sinf xonalar, o'quvchilarni boshqarish
- Konfiguratsiyani saqlash va yuklash
- Admin parol bilan himoyalash

Texnologiya: tkinter + ttk (modern widgets)

Example:
    dialog = SettingsDialog(parent=None, config_manager=config)
    dialog.show()

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from typing import Optional, Callable
from pathlib import Path

from gui.camera_manager import CameraManager
from gui.classroom_manager import ClassroomManager
from gui.student_manager import StudentManager
from utils.auth import verify_admin_password
from utils.logger import get_logger


class SettingsDialog:
    """
    Asosiy sozlash oynasi.

    Tab-based interfeys bilan barcha sozlamalarni
    bitta oynada boshqarish imkonini beradi.

    Attributes:
        parent: Ota oyna (None = mustaqil oyna)
        config_manager: Konfiguratsiya menejeri
        _window: Tkinter Toplevel oyna
        _notebook: Tab container
        _on_save: Saqlash callback'i

    Tabs:
        - Umumiy: Maktab ma'lumotlari, server sozlamalari
        - Kameralar: Kamera qo'shish/o'chirish/tahrirlash
        - Sinf xonalar: Xonalarni boshqarish
        - O'quvchilar: O'quvchilarni offline baza uchun boshqarish
        - Ilg'or: Texnik sozlamalar

    Example:
        dialog = SettingsDialog(config_manager=config)
        dialog.on_save(save_callback)
        dialog.show()
    """

    # Oyna o'lchamlari
    WINDOW_WIDTH = 800
    WINDOW_HEIGHT = 600
    MIN_WIDTH = 700
    MIN_HEIGHT = 500

    # Admin parol markazlashtirilgan: utils/auth.py
    # (AGENT_ADMIN_PASSWORD env var, constant-time tekshiruv)

    def __init__(self, parent: Optional[tk.Tk] = None, config_manager=None):
        """
        Sozlash oynasini yaratish.

        Args:
            parent: Ota oyna (None = yangi root yaratiladi)
            config_manager: Konfiguratsiya menejeri
        """
        self.parent = parent
        self.config_manager = config_manager
        self._window: Optional[tk.Toplevel] = None
        self._notebook: Optional[ttk.Notebook] = None
        self._on_save: Optional[Callable] = None
        self._authenticated = False
        self.logger = get_logger(__name__)

        # Sub-managers
        self._camera_manager: Optional[CameraManager] = None
        self._classroom_manager: Optional[ClassroomManager] = None
        self._student_manager: Optional[StudentManager] = None

        # Form variables
        self._vars = {}

    def show(self) -> None:
        """Sozlash oynasini ko'rsatish."""
        if not self._authenticate():
            return

        self._create_window()
        self._create_tabs()
        self._load_current_config()
        self._window.mainloop()

    def _authenticate(self) -> bool:
        """
        Admin parolini so'rash.

        Returns:
            bool: Autentifikatsiya muvaffaqiyatli
        """
        if self._authenticated:
            return True

        # Parol so'rash dialogini ko'rsatish
        root = tk.Tk()
        root.withdraw()

        password = simpledialog.askstring(
            "Admin kirish",
            "Admin parolini kiriting:",
            show='*',
            parent=root
        )

        root.destroy()

        if verify_admin_password(password):
            self._authenticated = True
            return True
        elif password is not None:
            messagebox.showerror("Xato", "Noto'g'ri parol!")

        return False

    def _create_window(self) -> None:
        """Asosiy oynani yaratish."""
        if self.parent:
            self._window = tk.Toplevel(self.parent)
        else:
            self._window = tk.Tk()

        self._window.title("Maktab Monitoring Agent - Sozlamalar")
        self._window.geometry(f"{self.WINDOW_WIDTH}x{self.WINDOW_HEIGHT}")
        self._window.minsize(self.MIN_WIDTH, self.MIN_HEIGHT)

        # Icon (agar mavjud bo'lsa)
        icon_path = Path(__file__).parent.parent / "assets" / "icons" / "app_icon.ico"
        if icon_path.exists():
            self._window.iconbitmap(str(icon_path))

        # Style
        style = ttk.Style()
        style.theme_use('clam')

        # Main frame
        main_frame = ttk.Frame(self._window, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Notebook (tabs)
        self._notebook = ttk.Notebook(main_frame)
        self._notebook.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        # Buttons frame
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X)

        ttk.Button(
            btn_frame,
            text="Saqlash",
            command=self._save_config
        ).pack(side=tk.RIGHT, padx=5)

        ttk.Button(
            btn_frame,
            text="Bekor qilish",
            command=self._cancel
        ).pack(side=tk.RIGHT)

    def _create_tabs(self) -> None:
        """Barcha tablarni yaratish."""
        # Tab 1: Umumiy sozlamalar
        general_frame = ttk.Frame(self._notebook, padding="10")
        self._notebook.add(general_frame, text="Umumiy")
        self._create_general_tab(general_frame)

        # Tab 2: Kameralar
        camera_frame = ttk.Frame(self._notebook, padding="10")
        self._notebook.add(camera_frame, text="Kameralar")
        self._camera_manager = CameraManager(camera_frame, self.config_manager)

        # Tab 3: Sinf xonalar
        classroom_frame = ttk.Frame(self._notebook, padding="10")
        self._notebook.add(classroom_frame, text="Sinf xonalar")
        self._classroom_manager = ClassroomManager(classroom_frame, self.config_manager)

        # Tab 4: O'quvchilar
        student_frame = ttk.Frame(self._notebook, padding="10")
        self._notebook.add(student_frame, text="O'quvchilar")
        self._student_manager = StudentManager(student_frame, self.config_manager)

        # Tab 5: Ilg'or sozlamalar
        advanced_frame = ttk.Frame(self._notebook, padding="10")
        self._notebook.add(advanced_frame, text="Ilg'or")
        self._create_advanced_tab(advanced_frame)

    def _create_general_tab(self, parent: ttk.Frame) -> None:
        """Umumiy sozlamalar tabini yaratish."""
        # Maktab ma'lumotlari
        school_frame = ttk.LabelFrame(parent, text="Maktab ma'lumotlari", padding="10")
        school_frame.pack(fill=tk.X, pady=(0, 10))

        # School code
        ttk.Label(school_frame, text="Maktab kodi:").grid(row=0, column=0, sticky=tk.W, pady=5)
        self._vars['school_code'] = tk.StringVar()
        ttk.Entry(school_frame, textvariable=self._vars['school_code'], width=20).grid(
            row=0, column=1, sticky=tk.W, padx=10
        )
        ttk.Label(school_frame, text="(masalan: XOR-042)", foreground="gray").grid(
            row=0, column=2, sticky=tk.W
        )

        # School name
        ttk.Label(school_frame, text="Maktab nomi:").grid(row=1, column=0, sticky=tk.W, pady=5)
        self._vars['school_name'] = tk.StringVar()
        ttk.Entry(school_frame, textvariable=self._vars['school_name'], width=50).grid(
            row=1, column=1, columnspan=2, sticky=tk.W, padx=10
        )

        # Server sozlamalari
        server_frame = ttk.LabelFrame(parent, text="Server sozlamalari", padding="10")
        server_frame.pack(fill=tk.X, pady=(0, 10))

        # Server URL
        ttk.Label(server_frame, text="Server URL:").grid(row=0, column=0, sticky=tk.W, pady=5)
        self._vars['server_url'] = tk.StringVar()
        ttk.Entry(server_frame, textvariable=self._vars['server_url'], width=50).grid(
            row=0, column=1, sticky=tk.W, padx=10
        )

        # Client ID
        ttk.Label(server_frame, text="Client ID:").grid(row=1, column=0, sticky=tk.W, pady=5)
        self._vars['client_id'] = tk.StringVar()
        ttk.Entry(server_frame, textvariable=self._vars['client_id'], width=40).grid(
            row=1, column=1, sticky=tk.W, padx=10
        )

        # Client Secret
        ttk.Label(server_frame, text="Client Secret:").grid(row=2, column=0, sticky=tk.W, pady=5)
        self._vars['client_secret'] = tk.StringVar()
        ttk.Entry(server_frame, textvariable=self._vars['client_secret'], width=40, show='*').grid(
            row=2, column=1, sticky=tk.W, padx=10
        )

        # Test connection button
        ttk.Button(
            server_frame,
            text="Ulanishni tekshirish",
            command=self._test_connection
        ).grid(row=3, column=1, sticky=tk.W, padx=10, pady=10)

    def _create_advanced_tab(self, parent: ttk.Frame) -> None:
        """Ilg'or sozlamalar tabini yaratish."""
        # Sampling sozlamalari
        sampling_frame = ttk.LabelFrame(parent, text="Kadr tanlash", padding="10")
        sampling_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(sampling_frame, text="Oddiy FPS:").grid(row=0, column=0, sticky=tk.W, pady=5)
        self._vars['fps'] = tk.IntVar(value=2)
        ttk.Spinbox(sampling_frame, from_=1, to=10, textvariable=self._vars['fps'], width=10).grid(
            row=0, column=1, sticky=tk.W, padx=10
        )

        ttk.Label(sampling_frame, text="Harakat FPS:").grid(row=1, column=0, sticky=tk.W, pady=5)
        self._vars['motion_fps'] = tk.IntVar(value=5)
        ttk.Spinbox(sampling_frame, from_=1, to=15, textvariable=self._vars['motion_fps'], width=10).grid(
            row=1, column=1, sticky=tk.W, padx=10
        )

        # Sifat filtri
        quality_frame = ttk.LabelFrame(parent, text="Sifat filtri", padding="10")
        quality_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(quality_frame, text="Min yuz o'lchami (px):").grid(row=0, column=0, sticky=tk.W, pady=5)
        self._vars['min_face_px'] = tk.IntVar(value=80)
        ttk.Spinbox(quality_frame, from_=40, to=200, textvariable=self._vars['min_face_px'], width=10).grid(
            row=0, column=1, sticky=tk.W, padx=10
        )

        ttk.Label(quality_frame, text="Max blur:").grid(row=1, column=0, sticky=tk.W, pady=5)
        self._vars['max_blur'] = tk.IntVar(value=100)
        ttk.Spinbox(quality_frame, from_=50, to=500, textvariable=self._vars['max_blur'], width=10).grid(
            row=1, column=1, sticky=tk.W, padx=10
        )

        ttk.Label(quality_frame, text="Max bosh burilish (°):").grid(row=2, column=0, sticky=tk.W, pady=5)
        self._vars['max_yaw'] = tk.IntVar(value=35)
        ttk.Spinbox(quality_frame, from_=15, to=60, textvariable=self._vars['max_yaw'], width=10).grid(
            row=2, column=1, sticky=tk.W, padx=10
        )

        # Offline sozlamalari
        offline_frame = ttk.LabelFrame(parent, text="Offline rejim", padding="10")
        offline_frame.pack(fill=tk.X, pady=(0, 10))

        self._vars['offline_enabled'] = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            offline_frame,
            text="Offline tanish yoqilgan",
            variable=self._vars['offline_enabled']
        ).grid(row=0, column=0, sticky=tk.W, pady=5)

        ttk.Label(offline_frame, text="O'xshashlik chegarasi:").grid(row=1, column=0, sticky=tk.W, pady=5)
        self._vars['match_threshold'] = tk.DoubleVar(value=0.55)
        ttk.Scale(
            offline_frame,
            from_=0.3,
            to=0.9,
            variable=self._vars['match_threshold'],
            orient=tk.HORIZONTAL,
            length=200
        ).grid(row=1, column=1, sticky=tk.W, padx=10)

        # Navbat sozlamalari
        queue_frame = ttk.LabelFrame(parent, text="Navbat", padding="10")
        queue_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(queue_frame, text="Saqlash muddati (kun):").grid(row=0, column=0, sticky=tk.W, pady=5)
        self._vars['retention_days'] = tk.IntVar(value=7)
        ttk.Spinbox(queue_frame, from_=1, to=30, textvariable=self._vars['retention_days'], width=10).grid(
            row=0, column=1, sticky=tk.W, padx=10
        )

        ttk.Label(queue_frame, text="Max disk hajmi (GB):").grid(row=1, column=0, sticky=tk.W, pady=5)
        self._vars['max_disk_gb'] = tk.IntVar(value=20)
        ttk.Spinbox(queue_frame, from_=1, to=100, textvariable=self._vars['max_disk_gb'], width=10).grid(
            row=1, column=1, sticky=tk.W, padx=10
        )

    def _load_current_config(self) -> None:
        """Joriy konfiguratsiyani yuklash."""
        if not self.config_manager:
            return

        try:
            self._vars['school_code'].set(self.config_manager.school_code)
            self._vars['school_name'].set(self.config_manager.school_name)
            self._vars['server_url'].set(self.config_manager.server_url)
            self._vars['client_id'].set(self.config_manager.client_id)
            self._vars['client_secret'].set(self.config_manager.client_secret)

            sampling = self.config_manager.sampling
            self._vars['fps'].set(sampling.fps)
            self._vars['motion_fps'].set(sampling.motion_boost_fps)

            quality = self.config_manager.quality
            self._vars['min_face_px'].set(quality.min_face_px)
            self._vars['max_blur'].set(int(quality.max_blur))
            self._vars['max_yaw'].set(int(quality.max_yaw_deg))

            offline = self.config_manager.offline
            self._vars['offline_enabled'].set(offline.enabled)
            self._vars['match_threshold'].set(offline.match_threshold)

            queue = self.config_manager.queue
            self._vars['retention_days'].set(queue.retention_days)
            self._vars['max_disk_gb'].set(int(queue.max_disk_gb))

        except Exception as e:
            self.logger.error(f"Config yuklashda xato: {e}")

    def _save_config(self) -> None:
        """Konfiguratsiyani saqlash."""
        try:
            # Validatsiya
            school_code = self._vars['school_code'].get().strip()
            if not school_code or len(school_code) < 7:
                messagebox.showerror("Xato", "Maktab kodi noto'g'ri formatda!")
                return

            # Config yangilash (hozircha faqat log)
            self.logger.info("Konfiguratsiya saqlanmoqda...")

            if self._on_save:
                self._on_save()

            messagebox.showinfo("Muvaffaqiyat", "Sozlamalar saqlandi!")
            self._window.destroy()

        except Exception as e:
            self.logger.error(f"Saqlashda xato: {e}")
            messagebox.showerror("Xato", f"Saqlashda xato: {e}")

    def _cancel(self) -> None:
        """Bekor qilish va oynani yopish."""
        self._window.destroy()

    def _test_connection(self) -> None:
        """Server ulanishini tekshirish."""
        server_url = self._vars['server_url'].get().strip()
        if not server_url:
            messagebox.showerror("Xato", "Server URL kiritilmagan!")
            return

        # TODO: Real ulanish testi
        messagebox.showinfo("Test", f"Ulanish tekshirilmoqda: {server_url}\n\n(Test hali implement qilinmagan)")

    def on_save(self, callback: Callable) -> None:
        """
        Saqlash callback'ini o'rnatish.

        Args:
            callback: Saqlash funksiyasi
        """
        self._on_save = callback
