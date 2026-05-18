"""
O'quvchi boshqaruvchisi - O'quvchilarni qo'shish va boshqarish.

Bu modul quyidagi vazifalarni bajaradi:
- O'quvchilar ro'yxatini ko'rsatish
- Yangi o'quvchi qo'shish (rasm bilan)
- O'quvchini tahrirlash
- O'quvchini o'chirish
- O'quvchi yuz vektorini yaratish (offline tanish uchun)
- Markazdan sinxronlash

Texnologiya: tkinter + ttk + OpenCV (yuz vektor)

Example:
    manager = StudentManager(parent_frame, config_manager)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from typing import Optional, List, Dict, Any
from pathlib import Path
import threading

from PIL import Image, ImageTk

from utils.logger import get_logger


class StudentManager:
    """
    O'quvchi boshqaruvchisi.

    O'quvchilarni ro'yxatda ko'rsatadi va CRUD operatsiyalarni
    amalga oshiradi. Offline tanish uchun yuz vektorlarini
    yaratish imkoniyati mavjud.

    Attributes:
        parent: Ota frame
        config_manager: Konfiguratsiya menejeri
        _tree: Treeview widget
        _students: O'quvchilar ro'yxati

    Example:
        manager = StudentManager(frame, config)
    """

    def __init__(self, parent: ttk.Frame, config_manager=None):
        """
        O'quvchi boshqaruvchisini yaratish.

        Args:
            parent: Ota frame
            config_manager: Konfiguratsiya menejeri
        """
        self.parent = parent
        self.config_manager = config_manager
        self._tree: Optional[ttk.Treeview] = None
        self._students: List[Dict[str, Any]] = []
        self.logger = get_logger(__name__)

        self._create_ui()
        self._load_students()

    def _create_ui(self) -> None:
        """UI komponentlarini yaratish."""
        # Top frame with search
        top_frame = ttk.Frame(self.parent)
        top_frame.pack(fill=tk.X, pady=(0, 10))

        # Search
        ttk.Label(top_frame, text="Qidiruv:").pack(side=tk.LEFT)
        self._search_var = tk.StringVar()
        self._search_var.trace("w", self._on_search)
        ttk.Entry(top_frame, textvariable=self._search_var, width=30).pack(side=tk.LEFT, padx=10)

        # Toolbar
        toolbar = ttk.Frame(self.parent)
        toolbar.pack(fill=tk.X, pady=(0, 10))

        ttk.Button(toolbar, text="➕ Qo'shish", command=self._add_student).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="✏️ Tahrirlash", command=self._edit_student).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="🗑️ O'chirish", command=self._delete_student).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="📷 Rasm yuklash", command=self._upload_photo).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="🔄 Sinxronlash", command=self._sync_from_server).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="📤 Eksport", command=self._export_students).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="📥 Import", command=self._import_students).pack(side=tk.LEFT, padx=2)

        # Treeview
        tree_frame = ttk.Frame(self.parent)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(tree_frame)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        columns = ("id", "name", "class", "photo", "vector", "updated")
        self._tree = ttk.Treeview(
            tree_frame,
            columns=columns,
            show="headings",
            yscrollcommand=scrollbar.set
        )

        self._tree.heading("id", text="ID")
        self._tree.heading("name", text="F.I.O")
        self._tree.heading("class", text="Sinf")
        self._tree.heading("photo", text="Rasm")
        self._tree.heading("vector", text="Vektor")
        self._tree.heading("updated", text="Yangilangan")

        self._tree.column("id", width=100, minwidth=80)
        self._tree.column("name", width=200, minwidth=150)
        self._tree.column("class", width=80, minwidth=60)
        self._tree.column("photo", width=80, minwidth=60)
        self._tree.column("vector", width=80, minwidth=60)
        self._tree.column("updated", width=120, minwidth=100)

        self._tree.pack(fill=tk.BOTH, expand=True)
        scrollbar.config(command=self._tree.yview)

        self._tree.bind("<Double-1>", lambda e: self._edit_student())

        # Status bar
        self._status_var = tk.StringVar(value="Tayyor")
        status_bar = ttk.Label(self.parent, textvariable=self._status_var, relief=tk.SUNKEN)
        status_bar.pack(fill=tk.X, pady=(10, 0))

    def _load_students(self) -> None:
        """O'quvchilar ro'yxatini yuklash."""
        for item in self._tree.get_children():
            self._tree.delete(item)

        # Demo data (real loyihada local_db dan o'qiladi)
        self._students = [
            {"id": "STU001", "name": "Abdullayev Abdulla", "class": "9-A", "photo": "✅", "vector": "✅", "updated": "2024-01-15"},
            {"id": "STU002", "name": "Karimova Kamola", "class": "9-A", "photo": "✅", "vector": "✅", "updated": "2024-01-15"},
            {"id": "STU003", "name": "Rahimov Rahim", "class": "9-B", "photo": "✅", "vector": "❌", "updated": "2024-01-14"},
            {"id": "STU004", "name": "Saidova Saida", "class": "10-A", "photo": "❌", "vector": "❌", "updated": "2024-01-10"},
            {"id": "STU005", "name": "Toshmatov Toshmat", "class": "10-B", "photo": "✅", "vector": "✅", "updated": "2024-01-15"},
        ]

        for student in self._students:
            self._tree.insert("", tk.END, values=(
                student["id"],
                student["name"],
                student["class"],
                student["photo"],
                student["vector"],
                student["updated"]
            ))

        self._status_var.set(f"Jami: {len(self._students)} o'quvchi")

    def _on_search(self, *args) -> None:
        """Qidiruv maydonini kuzatish."""
        search_text = self._search_var.get().lower()

        for item in self._tree.get_children():
            self._tree.delete(item)

        for student in self._students:
            if search_text in student["name"].lower() or search_text in student["id"].lower():
                self._tree.insert("", tk.END, values=(
                    student["id"],
                    student["name"],
                    student["class"],
                    student["photo"],
                    student["vector"],
                    student["updated"]
                ))

    def _add_student(self) -> None:
        """Yangi o'quvchi qo'shish."""
        dialog = StudentDialog(self.parent, title="Yangi o'quvchi qo'shish")
        if dialog.result:
            student_data = dialog.result

            # Check duplicate ID
            if any(s["id"] == student_data["id"] for s in self._students):
                messagebox.showerror("Xato", f"ID '{student_data['id']}' allaqachon mavjud!")
                return

            student_data["photo"] = "❌"
            student_data["vector"] = "❌"
            student_data["updated"] = "Yangi"

            self._students.append(student_data)
            self._tree.insert("", tk.END, values=(
                student_data["id"],
                student_data["name"],
                student_data["class"],
                student_data["photo"],
                student_data["vector"],
                student_data["updated"]
            ))

            self._status_var.set(f"Jami: {len(self._students)} o'quvchi")
            self.logger.info(f"Yangi o'quvchi qo'shildi: {student_data['name']}")

    def _edit_student(self) -> None:
        """Tanlangan o'quvchini tahrirlash."""
        selection = self._tree.selection()
        if not selection:
            messagebox.showwarning("Ogohlantirish", "O'quvchi tanlanmagan!")
            return

        item = selection[0]
        values = self._tree.item(item, "values")
        student_id = values[0]

        student_data = next((s for s in self._students if s["id"] == student_id), None)
        if not student_data:
            return

        dialog = StudentDialog(self.parent, title="O'quvchini tahrirlash", data=student_data)
        if dialog.result:
            old_id = student_data["id"]
            student_data.update(dialog.result)

            self._tree.item(item, values=(
                student_data["id"],
                student_data["name"],
                student_data["class"],
                student_data["photo"],
                student_data["vector"],
                "Tahrirlandi"
            ))

            self.logger.info(f"O'quvchi yangilandi: {student_data['name']}")

    def _delete_student(self) -> None:
        """Tanlangan o'quvchini o'chirish."""
        selection = self._tree.selection()
        if not selection:
            messagebox.showwarning("Ogohlantirish", "O'quvchi tanlanmagan!")
            return

        if not messagebox.askyesno("Tasdiqlash", "O'quvchini o'chirishni xohlaysizmi?"):
            return

        item = selection[0]
        values = self._tree.item(item, "values")
        student_id = values[0]

        self._students = [s for s in self._students if s["id"] != student_id]
        self._tree.delete(item)

        self._status_var.set(f"Jami: {len(self._students)} o'quvchi")
        self.logger.info(f"O'quvchi o'chirildi: {student_id}")

    def _upload_photo(self) -> None:
        """Tanlangan o'quvchi uchun rasm yuklash."""
        selection = self._tree.selection()
        if not selection:
            messagebox.showwarning("Ogohlantirish", "O'quvchi tanlanmagan!")
            return

        item = selection[0]
        values = self._tree.item(item, "values")
        student_id = values[0]

        student_data = next((s for s in self._students if s["id"] == student_id), None)
        if not student_data:
            return

        # File dialog
        file_path = filedialog.askopenfilename(
            title="Rasm tanlang",
            filetypes=[
                ("Rasmlar", "*.jpg *.jpeg *.png *.bmp"),
                ("Barcha fayllar", "*.*")
            ]
        )

        if not file_path:
            return

        # TODO: Rasmni qayta ishlash va vektorni yaratish
        student_data["photo"] = "✅"
        student_data["updated"] = "Yangilandi"

        self._tree.item(item, values=(
            student_data["id"],
            student_data["name"],
            student_data["class"],
            student_data["photo"],
            student_data["vector"],
            student_data["updated"]
        ))

        messagebox.showinfo("Muvaffaqiyat", f"Rasm yuklandi: {Path(file_path).name}")
        self.logger.info(f"O'quvchi rasmi yuklandi: {student_id}")

        # Vektorni yaratish so'rovi
        if messagebox.askyesno("Vektor", "Yuz vektorini yaratishni xohlaysizmi?"):
            self._create_vector(item, student_data, file_path)

    def _create_vector(self, item, student_data: Dict, image_path: str) -> None:
        """Yuz vektorini yaratish."""
        def process():
            try:
                # TODO: Real SFace vektor yaratish
                import time
                time.sleep(1)  # Simulyatsiya

                student_data["vector"] = "✅"
                student_data["updated"] = "Vektor yaratildi"

                self.parent.after(0, lambda: self._tree.item(item, values=(
                    student_data["id"],
                    student_data["name"],
                    student_data["class"],
                    student_data["photo"],
                    student_data["vector"],
                    student_data["updated"]
                )))

                self.parent.after(0, lambda: messagebox.showinfo(
                    "Muvaffaqiyat",
                    f"Yuz vektori yaratildi: {student_data['name']}"
                ))

            except Exception as e:
                self.parent.after(0, lambda: messagebox.showerror(
                    "Xato",
                    f"Vektor yaratishda xato: {e}"
                ))

        self._status_var.set("Vektor yaratilmoqda...")
        threading.Thread(target=process, daemon=True).start()

    def _sync_from_server(self) -> None:
        """Markazdan o'quvchilarni sinxronlash."""
        if not messagebox.askyesno(
            "Sinxronlash",
            "Markazdan o'quvchilar ro'yxatini yuklashni xohlaysizmi?\n\n"
            "Bu jarayon mavjud ma'lumotlarni yangilaydi."
        ):
            return

        def sync():
            try:
                self._status_var.set("Sinxronlanmoqda...")

                # TODO: Real sinxronlash
                import time
                time.sleep(2)

                self.parent.after(0, lambda: self._load_students())
                self.parent.after(0, lambda: self._status_var.set("Sinxronlash tugadi"))
                self.parent.after(0, lambda: messagebox.showinfo(
                    "Muvaffaqiyat",
                    "O'quvchilar ro'yxati sinxronlandi!"
                ))

            except Exception as e:
                self.parent.after(0, lambda: self._status_var.set("Xato"))
                self.parent.after(0, lambda: messagebox.showerror(
                    "Xato",
                    f"Sinxronlashda xato: {e}"
                ))

        threading.Thread(target=sync, daemon=True).start()

    def _export_students(self) -> None:
        """O'quvchilarni CSV ga eksport qilish."""
        file_path = filedialog.asksaveasfilename(
            title="Eksport fayli",
            defaultextension=".csv",
            filetypes=[("CSV fayl", "*.csv")]
        )

        if not file_path:
            return

        try:
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write("ID,F.I.O,Sinf,Rasm,Vektor,Yangilangan\n")
                for s in self._students:
                    f.write(f"{s['id']},{s['name']},{s['class']},{s['photo']},{s['vector']},{s['updated']}\n")

            messagebox.showinfo("Muvaffaqiyat", f"Eksport qilindi: {file_path}")

        except Exception as e:
            messagebox.showerror("Xato", f"Eksport xatosi: {e}")

    def _import_students(self) -> None:
        """O'quvchilarni CSV dan import qilish."""
        file_path = filedialog.askopenfilename(
            title="Import fayli",
            filetypes=[("CSV fayl", "*.csv")]
        )

        if not file_path:
            return

        messagebox.showinfo("Import", f"Import fayli: {file_path}\n\n(Hali implement qilinmagan)")

    def get_students(self) -> List[Dict[str, Any]]:
        """Barcha o'quvchilar ro'yxatini olish."""
        return self._students.copy()


class StudentDialog:
    """O'quvchi qo'shish/tahrirlash dialogi."""

    def __init__(self, parent, title: str = "O'quvchi", data: Optional[Dict] = None):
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
        self._dialog.geometry("400x250")
        self._dialog.resizable(False, False)
        self._dialog.transient(parent)
        self._dialog.grab_set()

        # Variables
        self._id_var = tk.StringVar(value=data.get("id", "") if data else "")
        self._name_var = tk.StringVar(value=data.get("name", "") if data else "")
        self._class_var = tk.StringVar(value=data.get("class", "9-A") if data else "9-A")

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

        # ID
        ttk.Label(frame, text="O'quvchi ID:").grid(row=0, column=0, sticky=tk.W, pady=10)
        ttk.Entry(frame, textvariable=self._id_var, width=20).grid(
            row=0, column=1, sticky=tk.W, padx=10
        )
        ttk.Label(frame, text="(masalan: STU001)", foreground="gray").grid(
            row=0, column=2, sticky=tk.W
        )

        # F.I.O
        ttk.Label(frame, text="F.I.O:").grid(row=1, column=0, sticky=tk.W, pady=10)
        ttk.Entry(frame, textvariable=self._name_var, width=30).grid(
            row=1, column=1, columnspan=2, sticky=tk.W, padx=10
        )

        # Sinf
        ttk.Label(frame, text="Sinf:").grid(row=2, column=0, sticky=tk.W, pady=10)
        classes = [f"{i}-{c}" for i in range(1, 12) for c in ['A', 'B', 'C', 'D']]
        ttk.Combobox(
            frame,
            textvariable=self._class_var,
            values=classes,
            width=10,
            state="readonly"
        ).grid(row=2, column=1, sticky=tk.W, padx=10)

        # Buttons
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=3, column=0, columnspan=3, pady=30)

        ttk.Button(btn_frame, text="Saqlash", command=self._save).pack(side=tk.LEFT, padx=10)
        ttk.Button(btn_frame, text="Bekor", command=self._cancel).pack(side=tk.LEFT)

    def _save(self) -> None:
        """Ma'lumotlarni saqlash."""
        student_id = self._id_var.get().strip()
        name = self._name_var.get().strip()

        if not student_id:
            messagebox.showerror("Xato", "O'quvchi ID kiriting!")
            return

        if not name:
            messagebox.showerror("Xato", "F.I.O kiriting!")
            return

        self.result = {
            "id": student_id,
            "name": name,
            "class": self._class_var.get()
        }

        self._dialog.destroy()

    def _cancel(self) -> None:
        """Bekor qilish."""
        self._dialog.destroy()
