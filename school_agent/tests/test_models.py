"""
ONNX model yo'llari va resource_path testlari.

Tekshiriladi:
    1. resource_path() dev va PyInstaller (_MEIPASS) rejimida to'g'ri ishlaydi
    2. assets/models/ dagi ONNX fayllar mavjud va to'g'ri
       (download_models.py bajarilmagan bo'lsa - aniq sabab bilan skip)
"""

import hashlib
import sys
from pathlib import Path

import pytest

import download_models
from utils.resource import resource_path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


# ============================================================
# resource_path() - mantiq (modeldan mustaqil, doim ishlaydi)
# ============================================================

def test_resource_path_absolute():
    """Qaytarilgan yo'l absolyut bo'lishi kerak."""
    p = resource_path("assets/models/x.onnx")
    assert Path(p).is_absolute()


def test_resource_path_dev_mode(monkeypatch):
    """_MEIPASS yo'q bo'lsa - loyiha ildizidan hisoblanadi."""
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    p = Path(resource_path("assets/models/face_detection_yunet_2023mar.onnx"))
    assert p == PROJECT_ROOT / "assets" / "models" / "face_detection_yunet_2023mar.onnx"


def test_resource_path_exe_mode(monkeypatch, tmp_path):
    """_MEIPASS o'rnatilganda - o'sha papkadan hisoblanadi (EXE rejim)."""
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    p = Path(resource_path("assets/models/sface.onnx"))
    assert p == tmp_path / "assets" / "models" / "sface.onnx"


def test_resource_path_join():
    """Nisbiy yo'l to'g'ri ulanadi."""
    p = resource_path("config/config.schema.json")
    assert p.endswith("config.schema.json")
    assert "config" in p


# ============================================================
# Model fayllari mavjudligi va to'g'riligi
# ============================================================

def _models_present() -> bool:
    """Barcha ONNX modellar yuklanganmi."""
    mdir = PROJECT_ROOT / "assets" / "models"
    return all((mdir / m["name"]).exists() for m in download_models.MODELS)


requires_models = pytest.mark.skipif(
    not _models_present(),
    reason="ONNX modellar yo'q - avval `python download_models.py` ni bajaring",
)


@requires_models
@pytest.mark.parametrize("model", download_models.MODELS, ids=lambda m: m["name"])
def test_model_file_present_and_valid(model):
    """Har bir model resource_path orqali topiladi, hajmi va SHA-256 to'g'ri."""
    path = Path(resource_path(f"assets/models/{model['name']}"))

    assert path.exists(), f"Model topilmadi: {path}"
    size = path.stat().st_size
    assert size >= model["min_bytes"], (
        f"{model['name']} juda kichik: {size} < {model['min_bytes']}"
    )

    expected = model["sha256"]
    if expected:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        assert h.hexdigest() == expected, (
            f"{model['name']} SHA-256 mos kelmadi (fayl ishonchsiz)"
        )
