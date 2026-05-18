#!/usr/bin/env python
"""
ONNX modellarni TAYYOR holda yuklab olish (OpenCV Zoo).

Modellar o'qitilmaydi - OpenCV Zoo repozitoriysidan tayyor olinadi.
Bu skript build dan OLDIN bajariladi; yuklangan fayllar agent.spec
orqali EXE ichiga qadoqlanadi (maktab kompyuterida internet shart emas).

Ishlatish:
    python download_models.py

Xususiyatlar:
    - Fayl allaqachon mavjud va to'g'ri bo'lsa - qayta yuklamaydi
    - YuNet uchun SHA-256 majburiy tekshiruv (rasmiy qiymat)
    - Xatolikda aniq xabar va exit(1)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import hashlib
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Modellar assets/models/ ga yuklanadi (bu skript loyiha ildizida)
MODELS_DIR = Path(__file__).resolve().parent / "assets" / "models"

# OpenCV Zoo - tayyor modellar (o'qitilmaydi)
_RAW = "https://github.com/opencv/opencv_zoo/raw/main/models"

MODELS = [
    {
        "name": "face_detection_yunet_2023mar.onnx",
        "url": f"{_RAW}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        # Rasmiy SHA-256 (yuz topish modeli) - majburiy tekshiriladi
        "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        "min_bytes": 100 * 1024,          # ~230 KB
    },
    {
        "name": "face_recognition_sface_2021dec.onnx",
        "url": f"{_RAW}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        # Rasmiy SHA-256 berilmagan - hajm bo'yicha minimal tekshiruv
        "sha256": None,
        "min_bytes": 30 * 1024 * 1024,    # ~37 MB
    },
]


def _sha256(path: Path) -> str:
    """Faylning SHA-256 hex digesti (bo'laklab, xotira tejamkor)."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _fail(message: str) -> None:
    """Aniq xato xabari chiqarib, exit(1) bilan to'xtatish."""
    print(f"\n[XATO] {message}", file=sys.stderr)
    print("Modellarni tayyorlash bajarilmadi.", file=sys.stderr)
    sys.exit(1)


def _verify(path: Path, model: dict) -> bool:
    """Mavjud fayl to'g'rimi (hajm + agar bor bo'lsa SHA-256)."""
    if not path.exists():
        return False
    size = path.stat().st_size
    if size < model["min_bytes"]:
        return False
    expected = model["sha256"]
    if expected and _sha256(path) != expected:
        return False
    return True


def _download(model: dict) -> None:
    """Bitta modelni yuklash, tekshirish va saqlash."""
    name = model["name"]
    dest = MODELS_DIR / name

    # Allaqachon to'g'ri bo'lsa - o'tkazib yuborish
    if _verify(dest, model):
        print(f"  [O'TDI] {name} - allaqachon mavjud va to'g'ri")
        return

    # Eski/buzilgan faylni olib tashlash
    if dest.exists():
        print(f"  [QAYTA] {name} - mavjud fayl noto'g'ri, qayta yuklanadi")
        dest.unlink()

    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"  [YUKLASH] {name} ...")
    try:
        req = urllib.request.Request(
            model["url"], headers={"User-Agent": "maktab-agent-downloader/1.0"}
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            if resp.status != 200:
                _fail(f"{name}: HTTP {resp.status} ({model['url']})")
            with tmp.open("wb") as out:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    out.write(chunk)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        if tmp.exists():
            tmp.unlink()
        _fail(f"{name}: yuklab bo'lmadi - {e}")

    # Hajm tekshiruvi
    size = tmp.stat().st_size
    if size < model["min_bytes"]:
        tmp.unlink()
        _fail(
            f"{name}: fayl juda kichik ({size} bayt, "
            f"kutilgan >= {model['min_bytes']}). To'liq yuklanmagan."
        )

    # SHA-256 majburiy tekshiruv (mavjud bo'lsa)
    expected = model["sha256"]
    if expected:
        actual = _sha256(tmp)
        if actual != expected:
            tmp.unlink()
            _fail(
                f"{name}: SHA-256 mos kelmadi!\n"
                f"  Kutilgan: {expected}\n"
                f"  Olingan : {actual}\n"
                f"  Fayl ishonchsiz - o'rnatilmadi."
            )
        print(f"  [SHA-256 OK] {name}")

    tmp.replace(dest)
    print(f"  [TAYYOR] {name} ({size / (1024 * 1024):.1f} MB)")


def main() -> int:
    """Barcha modellarni yuklash."""
    print("=" * 60)
    print("ONNX modellarni tayyorlash (OpenCV Zoo)")
    print(f"Papka: {MODELS_DIR}")
    print("=" * 60)

    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    for model in MODELS:
        _download(model)

    print("=" * 60)
    print("Barcha modellar tayyor. Endi build qilish mumkin.")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
