#!/usr/bin/env python
"""
GUI Test Launcher — DEPRECATED (v2.0 dan).

Bu fayl **eski tkinter UI**'ni test qilish uchun edi (v1.0).
Production'da `run_app.py` (web UI) ishlatiladi.

Saqlanish sababi: dev tool sifatida tezda local GUI debug
qilish kerak bo'lganda foydali (lekin product'da YO'Q).

Production uchun:
    python run_app.py     # Web UI (Flask + pywebview)
    python main.py        # Agent
"""

import sys
from pathlib import Path

print("=" * 60)
print("OGOHLANTIRISH: run_gui.py DEPRECATED!")
print("Production uchun: python run_app.py (web UI)")
print("=" * 60)

# Loyiha yo'lini qo'shish
sys.path.insert(0, str(Path(__file__).parent))


def main():
    """Eski GUI — dev tool sifatida."""
    from gui.settings_dialog import SettingsDialog

    # Config manager yo'q - faqat GUI test
    dialog = SettingsDialog(parent=None, config_manager=None)
    dialog.show()


if __name__ == "__main__":
    main()
