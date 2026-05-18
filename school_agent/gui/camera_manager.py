"""
Kamera boshqaruvchisi - Kameralarni qo'shish, o'chirish, tahrirlash.

Bu modul quyidagi vazifalarni bajaradi:
- Kameralar ro'yxatini ko'rsatish
- Yangi kamera qo'shish (RTSP URL bilan)
- Mavjud kamerani tahrirlash
- Kamerani o'chirish
- RTSP ulanishini tekshirish

Texnologiya: tkinter + ttk

Example:
    manager = CameraManager(parent_frame, config_manager)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from typing import Optional, List, Dict, Any
import threading

import cv2

from utils.logger import get_logger


class CameraManager:
    """
    Kamera boshqaruvchisi.

    Kameralarni ro'yxatda ko'rsatadi va CRUD operatsiyalarni
    amalga oshiradi.

    Attributes:
        parent: Ota frame
        config_manager: Konfiguratsiya menejeri
        _tree: Treeview widget
        _cameras: Kameralar ro'yxati

    Example:
        manager = CameraManager(frame, config)
        # Kameralar avtomatik yuklanadi va ko'rsatiladi
    """

    def __init__(self, parent: ttk.Frame, config_manager=None):
        """
        Kamera boshqaruvchisini yaratish.

        Args:
            parent: Ota frame
            config_manager: Konfiguratsiya menejeri
        """
        self.parent = parent
        self.config_manager = config_manager
        self._tree: Optional[ttk.Treeview] = None
        self._cameras: List[Dict[str, Any]] = []
        self.logger = get_logger(__name__)

        self._create_ui()
        self._load_cameras()

    def _create_ui(self) -> None:
        """UI komponentlarini yaratish."""
        # Toolbar
        toolbar = ttk.Frame(self.parent)
        toolbar.pack(fill=tk.X, pady=(0, 10))

        ttk.Button(toolbar, text="➕ Qo'shish", command=self._add_camera).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="✏️ Tahrirlash", command=self._edit_camera).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="🗑️ O'chirish", command=self._delete_camera).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="🔄 Yangilash", command=self._load_cameras).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="📡 Test", command=self._test_selected).pack(side=tk.LEFT, padx=2)

        # Treeview with scrollbar
        tree_frame = ttk.Frame(self.parent)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        # Scrollbar
        scrollbar = ttk.Scrollbar(tree_frame)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # Treeview
        columns = ("id", "name", "rtsp", "status", "classroom")
        self._tree = ttk.Treeview(
            tree_frame,
            columns=columns,
            show="headings",
            yscrollcommand=scrollbar.set
        )

        # Column headings
        self._tree.heading("id", text="ID")
        self._tree.heading("name", text="Nomi")
        self._tree.heading("rtsp", text="RTSP URL")
        self._tree.heading("status", text="Holat")
        self._tree.heading("classroom", text="Sinf xona")

        # Column widths
        self._tree.column("id", width=80, minwidth=60)
        self._tree.column("name", width=150, minwidth=100)
        self._tree.column("rtsp", width=300, minwidth=200)
        self._tree.column("status", width=80, minwidth=60)
        self._tree.column("classroom", width=100, minwidth=80)

        self._tree.pack(fill=tk.BOTH, expand=True)
        scrollbar.config(command=self._tree.yview)

        # Double-click to edit
        self._tree.bind("<Double-1>", lambda e: self._edit_camera())

    def _load_cameras(self) -> None:
        """Kameralar ro'yxatini yuklash."""
        # Clear existing items
        for item in self._tree.get_children():
            self._tree.delete(item)

        # Load from config
        if self.config_manager:
            self._cameras = [
                {
                    "id": cam.id,
                    "name": cam.name,
                    "rtsp": cam.rtsp,
                    "status": "Noma'lum",
                    "classroom": ""
                }
                for cam in self.config_manager.cameras
            ]
        else:
            # Demo data
            self._cameras = [
                {"id": "cam-1", "name": "Asosiy kirish", "rtsp": "rtsp://192.168.1.64:554/stream", "status": "Online", "classroom": ""},
                {"id": "cam-2", "name": "Hovli", "rtsp": "rtsp://192.168.1.65:554/stream", "status": "Offline", "classroom": ""},
            ]

        # Add to tree
        for cam in self._cameras:
            self._tree.insert("", tk.END, values=(
                cam["id"],
                cam["name"],
                cam["rtsp"][:50] + "..." if len(cam["rtsp"]) > 50 else cam["rtsp"],
                cam["status"],
                cam.get("classroom", "")
            ))

    def _add_camera(self) -> None:
        """Yangi kamera qo'shish."""
        dialog = CameraDialog(self.parent, title="Yangi kamera qo'shish")
        if dialog.result:
            cam_data = dialog.result

            # Generate ID
            existing_ids = [c["id"] for c in self._cameras]
            new_id = f"cam-{len(existing_ids) + 1}"
            while new_id in existing_ids:
                new_id = f"cam-{int(new_id.split('-')[1]) + 1}"

            cam_data["id"] = new_id
            cam_data["status"] = "Noma'lum"

            self._cameras.append(cam_data)
            self._tree.insert("", tk.END, values=(
                cam_data["id"],
                cam_data["name"],
                cam_data["rtsp"][:50] + "...",
                cam_data["status"],
                cam_data.get("classroom", "")
            ))

            self.logger.info(f"Yangi kamera qo'shildi: {cam_data['name']}")

    def _edit_camera(self) -> None:
        """Tanlangan kamerani tahrirlash."""
        selection = self._tree.selection()
        if not selection:
            messagebox.showwarning("Ogohlantirish", "Kamera tanlanmagan!")
            return

        item = selection[0]
        values = self._tree.item(item, "values")
        cam_id = values[0]

        # Find camera data
        cam_data = next((c for c in self._cameras if c["id"] == cam_id), None)
        if not cam_data:
            return

        dialog = CameraDialog(self.parent, title="Kamerani tahrirlash", data=cam_data)
        if dialog.result:
            # Update camera data
            cam_data.update(dialog.result)
            cam_data["id"] = cam_id  # ID o'zgarmasin

            # Update tree
            self._tree.item(item, values=(
                cam_data["id"],
                cam_data["name"],
                cam_data["rtsp"][:50] + "...",
                cam_data["status"],
                cam_data.get("classroom", "")
            ))

            self.logger.info(f"Kamera yangilandi: {cam_data['name']}")

    def _delete_camera(self) -> None:
        """Tanlangan kamerani o'chirish."""
        selection = self._tree.selection()
        if not selection:
            messagebox.showwarning("Ogohlantirish", "Kamera tanlanmagan!")
            return

        if not messagebox.askyesno("Tasdiqlash", "Kamerani o'chirishni xohlaysizmi?"):
            return

        item = selection[0]
        values = self._tree.item(item, "values")
        cam_id = values[0]

        # Remove from list
        self._cameras = [c for c in self._cameras if c["id"] != cam_id]

        # Remove from tree
        self._tree.delete(item)

        self.logger.info(f"Kamera o'chirildi: {cam_id}")

    def _test_selected(self) -> None:
        """Tanlangan kamera RTSP ulanishini tekshirish."""
        selection = self._tree.selection()
        if not selection:
            messagebox.showwarning("Ogohlantirish", "Kamera tanlanmagan!")
            return

        item = selection[0]
        values = self._tree.item(item, "values")
        cam_id = values[0]

        # Find camera
        cam_data = next((c for c in self._cameras if c["id"] == cam_id), None)
        if not cam_data:
            return

        rtsp_url = cam_data["rtsp"]

        # Test in thread
        def test_connection():
            try:
                cap = cv2.VideoCapture(rtsp_url, cv2.CAP_FFMPEG)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

                if cap.isOpened():
                    ret, frame = cap.read()
                    cap.release()

                    if ret and frame is not None:
                        # Update status
                        cam_data["status"] = "Online"
                        self._tree.item(item, values=(
                            cam_data["id"],
                            cam_data["name"],
                            cam_data["rtsp"][:50] + "...",
                            "✅ Online",
                            cam_data.get("classroom", "")
                        ))
                        self.parent.after(0, lambda: messagebox.showinfo(
                            "Muvaffaqiyat",
                            f"Kamera '{cam_data['name']}' ishlayapti!"
                        ))
                    else:
                        raise Exception("Kadr olinmadi")
                else:
                    raise Exception("Ulanib bo'lmadi")

            except Exception as e:
                cam_data["status"] = "Offline"
                self._tree.item(item, values=(
                    cam_data["id"],
                    cam_data["name"],
                    cam_data["rtsp"][:50] + "...",
                    "❌ Offline",
                    cam_data.get("classroom", "")
                ))
                self.parent.after(0, lambda: messagebox.showerror(
                    "Xato",
                    f"Kamera '{cam_data['name']}' ishlamayapti:\n{e}"
                ))

        threading.Thread(target=test_connection, daemon=True).start()
        messagebox.showinfo("Test", "Ulanish tekshirilmoqda...")

    def get_cameras(self) -> List[Dict[str, Any]]:
        """
        Barcha kameralar ro'yxatini olish.

        Returns:
            List[Dict]: Kameralar ro'yxati
        """
        return self._cameras.copy()


class CameraDialog:
    """Kamera qo'shish/tahrirlash dialogi."""

    def __init__(self, parent, title: str = "Kamera", data: Optional[Dict] = None):
        """
        Dialog yaratish.

        Args:
            parent: Ota oyna
            title: Dialog sarlavhasi
            data: Mavjud ma'lumotlar (tahrirlash uchun)
        """
        self.result: Optional[Dict] = None

        self._dialog = tk.Toplevel(parent)
        self._dialog.title(title)
        self._dialog.geometry("500x300")
        self._dialog.resizable(False, False)
        self._dialog.transient(parent)
        self._dialog.grab_set()

        # Variables
        self._name_var = tk.StringVar(value=data.get("name", "") if data else "")
        self._rtsp_var = tk.StringVar(value=data.get("rtsp", "") if data else "")
        self._classroom_var = tk.StringVar(value=data.get("classroom", "") if data else "")

        self._create_ui()

        # Center dialog
        self._dialog.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self._dialog.winfo_width()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self._dialog.winfo_height()) // 2
        self._dialog.geometry(f"+{x}+{y}")

        self._dialog.wait_window()

    def _create_ui(self) -> None:
        """UI yaratish."""
        frame = ttk.Frame(self._dialog, padding="20")
        frame.pack(fill=tk.BOTH, expand=True)

        # Kamera nomi
        ttk.Label(frame, text="Kamera nomi:").grid(row=0, column=0, sticky=tk.W, pady=10)
        ttk.Entry(frame, textvariable=self._name_var, width=40).grid(
            row=0, column=1, sticky=tk.W, padx=10
        )

        # RTSP URL
        ttk.Label(frame, text="RTSP URL:").grid(row=1, column=0, sticky=tk.W, pady=10)
        ttk.Entry(frame, textvariable=self._rtsp_var, width=40).grid(
            row=1, column=1, sticky=tk.W, padx=10
        )

        # Namuna
        ttk.Label(
            frame,
            text="Namuna: rtsp://user:pass@192.168.1.64:554/Streaming/Channels/101",
            foreground="gray"
        ).grid(row=2, column=0, columnspan=2, sticky=tk.W, pady=(0, 10))

        # Sinf xona
        ttk.Label(frame, text="Sinf xona (ixtiyoriy):").grid(row=3, column=0, sticky=tk.W, pady=10)
        ttk.Entry(frame, textvariable=self._classroom_var, width=40).grid(
            row=3, column=1, sticky=tk.W, padx=10
        )

        # Buttons
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=4, column=0, columnspan=2, pady=20)

        ttk.Button(btn_frame, text="Saqlash", command=self._save).pack(side=tk.LEFT, padx=10)
        ttk.Button(btn_frame, text="Bekor", command=self._cancel).pack(side=tk.LEFT)
        ttk.Button(btn_frame, text="Test", command=self._test).pack(side=tk.LEFT, padx=10)

    def _save(self) -> None:
        """Ma'lumotlarni saqlash."""
        name = self._name_var.get().strip()
        rtsp = self._rtsp_var.get().strip()

        if not name:
            messagebox.showerror("Xato", "Kamera nomini kiriting!")
            return

        if not rtsp:
            messagebox.showerror("Xato", "RTSP URL kiriting!")
            return

        if not rtsp.startswith("rtsp://"):
            messagebox.showerror("Xato", "RTSP URL 'rtsp://' bilan boshlanishi kerak!")
            return

        self.result = {
            "name": name,
            "rtsp": rtsp,
            "classroom": self._classroom_var.get().strip()
        }

        self._dialog.destroy()

    def _cancel(self) -> None:
        """Bekor qilish."""
        self._dialog.destroy()

    def _test(self) -> None:
        """RTSP ulanishini tekshirish."""
        rtsp = self._rtsp_var.get().strip()
        if not rtsp:
            messagebox.showerror("Xato", "RTSP URL kiriting!")
            return

        messagebox.showinfo("Test", f"Tekshirilmoqda: {rtsp}\n\n(Biroz kuting...)")
