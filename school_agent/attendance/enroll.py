"""
Enroll - rasmdan o'quvchi yuzini SFace vektorga yozish.

Web UI (rasm yuklash) ham shu mantiqdan foydalanishi mumkin, lekin
bu yerda CLI/test uchun mustaqil, qayta ishlatiladigan funksiya.
Eng katta (eng yaqin) yuz olinadi - enrollment rasmida bitta odam
bo'lishi kutiladi.

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

from pathlib import Path
from typing import Optional

import cv2

from detection.face_detector import FaceDetector
from recognition.offline_sface import OfflineSFace
from recognition.local_db import LocalDatabase
from utils.logger import get_logger

logger = get_logger(__name__)


def enroll_image(
    image_path: str,
    student_code: str,
    local_db: LocalDatabase,
    detector: FaceDetector,
    recognizer: OfflineSFace,
) -> bool:
    """
    Bitta rasmdan eng katta yuzni topib, embedding yozadi.

    Args:
        image_path: yuz rasmi yo'li (jpg/png)
        student_code: shaxs kodi (galereya kaliti)
        local_db: LocalDatabase (vektorlar bazasi)
        detector: yuklangan FaceDetector (YuNet)
        recognizer: yuklangan OfflineSFace (SFace)

    Returns:
        bool: vektor yozildi
    """
    p = Path(image_path)
    if not p.exists():
        logger.error(f"Rasm topilmadi: {image_path}")
        return False

    img = cv2.imread(str(p))
    if img is None:
        logger.error(f"Rasm o'qilmadi (format?): {image_path}")
        return False

    faces = detector.detect(img)
    if not faces:
        logger.error(f"Rasmda yuz topilmadi: {image_path}")
        return False

    # Eng katta yuz + alignCrop (runtime bilan AYNAN bir xil yo'l)
    face = max(faces, key=lambda f: f.bbox[2] * f.bbox[3])
    try:
        emb = recognizer.embed_face(
            img, face.bbox, face.landmarks, face.confidence
        )
    except (ValueError, RuntimeError) as e:
        logger.error(f"Embedding olinmadi: {e}")
        return False

    ok = local_db.upsert(student_code, emb)
    if ok:
        logger.info(f"Enroll OK: {student_code} <- {p.name}")
    return ok


def build_detector(yunet_path: Optional[str] = None) -> FaceDetector:
    """resource_path orqali YuNet yuklab FaceDetector qaytaradi."""
    from detection.face_detector import DEFAULT_YUNET_MODEL
    from utils.resource import resource_path
    return FaceDetector(resource_path(yunet_path or DEFAULT_YUNET_MODEL))


def build_recognizer(sface_path: Optional[str] = None) -> OfflineSFace:
    """resource_path orqali SFace yuklab OfflineSFace qaytaradi."""
    from recognition.offline_sface import DEFAULT_SFACE_MODEL
    from utils.resource import resource_path
    return OfflineSFace(resource_path(sface_path or DEFAULT_SFACE_MODEL))
