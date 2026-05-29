"""
Detection moduli - Yuz topish va sifat filtri.

Bu modul kadrlardan yuzlarni topish, sifatini tekshirish
va kesish uchun javobgar.

Komponentlar:
- FaceDetector: YuNet ONNX model bilan yuz topish
- QualityFilter: Blur, o'lcham, poza filtri
- FaceCropper: Yuzni kesish va JPEG formatiga aylantirish

Model: face_detection_yunet_2023mar.onnx
"""

from .cropper import FaceCropper
from .face_detector import FaceDetector
from .quality_filter import QualityFilter

__all__ = ["FaceDetector", "QualityFilter", "FaceCropper"]
