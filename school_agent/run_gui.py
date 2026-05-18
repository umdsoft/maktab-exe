#!/usr/bin/env python
"""
GUI Test Launcher - Sozlash oynasini ishga tushirish.
"""

import sys
from pathlib import Path

# Loyiha yo'lini qo'shish
sys.path.insert(0, str(Path(__file__).parent))

from gui.settings_dialog import SettingsDialog


def main():
    """GUI ni ishga tushirish."""
    print("Maktab Monitoring Agent - Sozlamalar GUI")
    print("=" * 50)
    print("Admin parol: AGENT_ADMIN_PASSWORD env var (o'rnatilmagan")
    print("bo'lsa xavfsiz bo'lmagan standart - logga ogohlantirish).")
    print("=" * 50)

    # Config manager yo'q - faqat GUI test
    dialog = SettingsDialog(parent=None, config_manager=None)
    dialog.show()


if __name__ == "__main__":
    main()
