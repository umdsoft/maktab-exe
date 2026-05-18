"""
Sinf xona boshqaruvchisi - Sinf xonalarni qo'shish va boshqarish.

Bu modul quyidagi vazifalarni bajaradi:
- Sinf xonalar ro'yxatini ko'rsatish
- Yangi sinf xona qo'shish
- Sinf xonani tahrirlash
- Sinf xonani o'chirish
- Kamerani sinf xonaga bog'lash

Texnologiya: tkinter + ttk

Example:
    manager = ClassroomManager(parent_frame, config_manager)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import tkinter as tk
from tkinter import ttk, messagebox
from typing import Optional, List, Dict, Any

from utils.logger import get_logger


class ClassroomManager:
    """
    Sinf xona boshqaruvchisi.

    Sinf xonalarni ro'yxatda ko'rsatadi va CRUD operatsiyalarni
    amalga oshiradi.

    Attributes:
        parent: Ota frame
        config_manager: Konfiguratsiya menejeri
        _tree: Treeview widget
        _classrooms: Sinf xonalar ro'yxati

    Example:
        manager = ClassroomManager(frame, config)
    """

    def __init__(self, parent: ttk.Frame, config_manager=None):
        """
        Sinf xona boshqaruvchisini yaratish.

        Args:
            parent: Ota frame
            config_manager: Konfiguratsiya menejeri
        """
        self.parent = parent
        self.config_manager = config_manager
        self._tree: Optional[ttk.Treeview] = None
        self._classrooms: List[Dict[str, Any]] = []
        self.logger = get_logger(__name__)

        self._create_ui()
        self._load_classrooms()

    def _create_ui(self) -> None:
        """UI komponentlarini yaratish."""
        # Toolbar
        toolbar = ttk.Frame(self.parent)
        toolbar.pack(fill=tk.X, pady=(0, 10))

        ttk.Button(toolbar, text="➕ Qo'shish", command=self._add_classroom).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="✏️ Tahrirlash", command=self._edit_classroom).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="🗑️ O'chirish", command=self._delete_classroom).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="🔄 Yangilash", command=self._load_classrooms).pack(side=tk.LEFT, padx=2)

        # Treeview with scrollbar
        tree_frame = ttk.Frame(self.parent)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(tree_frame)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        columns = ("id", "name", "floor", "capacity", "cameras")
        self._tree = ttk.Treeview(
            tree_frame,
            columns=columns,
            show="headings",
            yscrollcommand=scrollbar.set
        )

        self._tree.heading("id", text="ID")
        self._tree.heading("name", text="Sinf nomi")
        self._tree.heading("floor", text="Qavat")
        self._tree.heading("capacity", text="Sig'imi")
        self._tree.heading("cameras", text="Kameralar")

        self._tree.column("id", width=80, minwidth=60)
        self._tree.column("name", width=150, minwidth=100)
        self._tree.column("floor", width=80, minwidth=60)
        self._tree.column("capacity", width=80, minwidth=60)
        self._tree.column("cameras", width=200, minwidth=150)

        self._tree.pack(fill=tk.BOTH, expand=True)
        scrollbar.config(command=self._tree.yview)

        self._tree.bind("<Double-1>", lambda e: self._edit_classroom())

    def _load_classrooms(self) -> None:
        """Sinf xonalar ro'yxatini yuklash."""
        for item in self._tree.get_children():
            self._tree.delete(item)

        # Demo data (real loyihada config/DB dan o'qiladi)
        self._classrooms = [
            {"id": "room-1", "name": "1-A sinf", "floor": "1", "capacity": "30", "cameras": "cam-1"},
            {"id": "room-2", "name": "1-B sinf", "floor": "1", "capacity": "28", "cameras": ""},
            {"id": "room-3", "name": "2-A sinf", "floor": "2", "capacity": "32", "cameras": "cam-2"},
            {"id": "room-4", "name": "Kutubxona", "floor": "1", "capacity": "50", "cameras": ""},
            {"id": "room-5", "name": "Sport zal", "floor": "1", "capacity": "100", "cameras": ""},
        ]

        for room in self._classrooms:
            self._tree.insert("", tk.END, values=(
                room["id"],
                room["name"],
                room["floor"],
                room["capacity"],
                room["cameras"]
            ))

    def _add_classroom(self) -> None:
        """Yangi sinf xona qo'shish."""
        dialog = ClassroomDialog(self.parent, title="Yangi sinf xona qo'shish")
        if dialog.result:
            room_data = dialog.result

            # Generate ID
            existing_ids = [c["id"] for c in self._classrooms]
            new_id = f"room-{len(existing_ids) + 1}"
            while new_id in existing_ids:
                new_id = f"room-{int(new_id.split('-')[1]) + 1}"

            room_data["id"] = new_id

            self._classrooms.append(room_data)
            self._tree.insert("", tk.END, values=(
                room_data["id"],
                room_data["name"],
                room_data["floor"],
                room_data["capacity"],
                room_data["cameras"]
            ))

            self.logger.info(f"Yangi sinf xona qo'shildi: {room_data['name']}")

    def _edit_classroom(self) -> None:
        """Tanlangan sinf xonani tahrirlash."""
        selection = self._tree.selection()
        if not selection:
            messagebox.showwarning("Ogohlantirish", "Sinf xona tanlanmagan!")
            return

        item = selection[0]
        values = self._tree.item(item, "values")
        room_id = values[0]

        room_data = next((c for c in self._classrooms if c["id"] == room_id), None)
        if not room_data:
            return

        dialog = ClassroomDialog(self.parent, title="Sinf xonani tahrirlash", data=room_data)
        if dialog.result:
            room_data.update(dialog.result)
            room_data["id"] = room_id

            self._tree.item(item, values=(
                room_data["id"],
                room_data["name"],
                room_data["floor"],
                room_data["capacity"],
                room_data["cameras"]
            ))

            self.logger.info(f"Sinf xona yangilandi: {room_data['name']}")

    def _delete_classroom(self) -> None:
        """Tanlangan sinf xonani o'chirish."""
        selection = self._tree.selection()
        if not selection:
            messagebox.showwarning("Ogohlantirish", "Sinf xona tanlanmagan!")
            return

        if not messagebox.askyesno("Tasdiqlash", "Sinf xonani o'chirishni xohlaysizmi?"):
            return

        item = selection[0]
        values = self._tree.item(item, "values")
        room_id = values[0]

        self._classrooms = [c for c in self._classrooms if c["id"] != room_id]
        self._tree.delete(item)

        self.logger.info(f"Sinf xona o'chirildi: {room_id}")

    def get_classrooms(self) -> List[Dict[str, Any]]:
        """Barcha sinf xonalar ro'yxatini olish."""
        return self._classrooms.copy()


class ClassroomDialog:
    """Sinf xona qo'shish/tahrirlash dialogi."""

    def __init__(self, parent, title: str = "Sinf xona", data: Optional[Dict] = None):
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
        self._dialog.geometry("400x280")
        self._dialog.resizable(False, False)
        self._dialog.transient(parent)
        self._dialog.grab_set()

        # Variables
        self._name_var = tk.StringVar(value=data.get("name", "") if data else "")
        self._floor_var = tk.StringVar(value=data.get("floor", "1") if data else "1")
        self._capacity_var = tk.StringVar(value=data.get("capacity", "30") if data else "30")
        self._cameras_var = tk.StringVar(value=data.get("cameras", "") if data else "")

        self._create_ui()

        self._dialog.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self._dialog.winfo_width()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self._dialog.winfo_height()) // 2
        self._dialog.geometry(f"+{x}+{y}")

        self._dialog.wait_window()

    def _create_ui(self) -> None:
        """UI yaratish."""
        frame = ttk.Frame(self._dialog, padding="20")
        frame.pack(fill=tk.BOTH, expand=True)

        # Sinf nomi
        ttk.Label(frame, text="Sinf nomi:").grid(row=0, column=0, sticky=tk.W, pady=10)
        ttk.Entry(frame, textvariable=self._name_var, width=30).grid(
            row=0, column=1, sticky=tk.W, padx=10
        )

        # Qavat
        ttk.Label(frame, text="Qavat:").grid(row=1, column=0, sticky=tk.W, pady=10)
        ttk.Combobox(
            frame,
            textvariable=self._floor_var,
            values=["1", "2", "3", "4", "5"],
            width=10,
            state="readonly"
        ).grid(row=1, column=1, sticky=tk.W, padx=10)

        # Sig'imi
        ttk.Label(frame, text="Sig'imi (o'quvchi):").grid(row=2, column=0, sticky=tk.W, pady=10)
        ttk.Spinbox(frame, from_=10, to=200, textvariable=self._capacity_var, width=10).grid(
            row=2, column=1, sticky=tk.W, padx=10
        )

        # Kameralar
        ttk.Label(frame, text="Kameralar (vergul bilan):").grid(row=3, column=0, sticky=tk.W, pady=10)
        ttk.Entry(frame, textvariable=self._cameras_var, width=30).grid(
            row=3, column=1, sticky=tk.W, padx=10
        )
        ttk.Label(frame, text="Masalan: cam-1, cam-2", foreground="gray").grid(
            row=4, column=1, sticky=tk.W, padx=10
        )

        # Buttons
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=5, column=0, columnspan=2, pady=20)

        ttk.Button(btn_frame, text="Saqlash", command=self._save).pack(side=tk.LEFT, padx=10)
        ttk.Button(btn_frame, text="Bekor", command=self._cancel).pack(side=tk.LEFT)

    def _save(self) -> None:
        """Ma'lumotlarni saqlash."""
        name = self._name_var.get().strip()

        if not name:
            messagebox.showerror("Xato", "Sinf nomini kiriting!")
            return

        self.result = {
            "name": name,
            "floor": self._floor_var.get(),
            "capacity": self._capacity_var.get(),
            "cameras": self._cameras_var.get().strip()
        }

        self._dialog.destroy()

    def _cancel(self) -> None:
        """Bekor qilish."""
        self._dialog.destroy()
