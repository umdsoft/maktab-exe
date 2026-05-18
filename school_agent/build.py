#!/usr/bin/env python
"""
Build skripti - modellarni tayyorlab, keyin EXE quradi.

Tartib (CI/build qadami):
    1. python download_models.py   -> ONNX modellarni assets/models/ ga yuklaydi
    2. pyinstaller agent.spec      -> modellar EXE ichiga qadoqlanadi

Ishlatish:
    python build.py

Har qanday qadam muvaffaqiyatsiz bo'lsa - aniq xabar va exit(1).

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _step(title: str, args: list[str]) -> None:
    """Bitta build qadamini bajarish (xato bo'lsa to'xtatadi)."""
    print(f"\n{'=' * 60}\n[BUILD] {title}\n{'=' * 60}")
    result = subprocess.run(args, cwd=str(ROOT), check=False)
    if result.returncode != 0:
        print(
            f"\n[XATO] '{title}' muvaffaqiyatsiz "
            f"(exit {result.returncode}). Build to'xtatildi.",
            file=sys.stderr,
        )
        sys.exit(1)


def main() -> int:
    """Modellarni yuklab, EXE quradi."""
    # 1. Modellarni tayyorlash (build dan oldin)
    _step(
        "1/2 ONNX modellarni tayyorlash",
        [sys.executable, str(ROOT / "download_models.py")],
    )

    # 2. PyInstaller bilan EXE qurish
    _step(
        "2/2 PyInstaller bilan EXE qurish",
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "agent.spec"],
    )

    print(f"\n{'=' * 60}")
    print("Build tayyor: dist/school_agent/SchoolAgent.exe")
    print(f"{'=' * 60}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
