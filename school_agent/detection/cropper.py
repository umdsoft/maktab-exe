"""
Yuz kesuvchi - yuzni kesish va JPEG formatiga aylantirish.

Bu modul quyidagi vazifalarni bajaradi:
- Yuzni bbox bo'yicha kesish (20% margin bilan)
- 112x112 pikselga keltirish (SFace kirish o'lchami)
- JPEG formatga aylantirish (sifat 85, ~10-20 KB)
- Metadata yaratish (school_code, camera_id, timestamp, bbox)
- Har yuz uchun UUID generatsiya (idempotentlik)

Chiqish formati:
- JPEG tasvir: 112x112 px, ~10-20 KB
- Metadata: JSON formatda

Example:
    cropper = FaceCropper(school_code="XOR-042")

    for face in quality_faces:
        result = cropper.crop(frame, face, camera_id="cam-1")
        print(f"UUID: {result.uuid}")
        print(f"JPEG hajmi: {len(result.jpeg_data)} bytes")

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import uuid
import hashlib
from datetime import datetime, timezone
from typing import Optional, Tuple
from dataclasses import dataclass, field

import cv2
import numpy as np

from detection.face_detector import FaceDetection
from utils.logger import get_logger


@dataclass
class CropMetadata:
    """
    Kesilgan yuz metadata'si.

    Attributes:
        uuid: Yuz uchun noyob identifikator
        school_code: Maktab kodi
        camera_id: Kamera identifikatori
        captured_at: Olingan vaqt (ISO-8601, UTC)
        bbox: Original kadrda yuz koordinatalari
        frame_hash: Kadr hash'i (SHA-256, qisqa)
    """
    uuid: str
    school_code: str
    camera_id: str
    captured_at: str
    bbox: Tuple[int, int, int, int]
    frame_hash: str


@dataclass
class CropResult:
    """
    Kesish natijasi.

    Attributes:
        uuid: Yuz UUID'si
        jpeg_data: JPEG formatdagi tasvir (bytes)
        metadata: Yuz metadata'si
        crop_image: Kesilgan tasvir (numpy array, agar kerak bo'lsa)
    """
    uuid: str
    jpeg_data: bytes
    metadata: CropMetadata
    crop_image: Optional[np.ndarray] = None


class FaceCropper:
    """
    Yuz kesuvchi va JPEG konvertor.

    Topilgan yuzlarni kadrdan kesib oladi, standart o'lchamga
    keltiradi va JPEG formatga aylantiradi.

    Attributes:
        school_code: Maktab kodi (metadata uchun)
        _output_size: Chiqish o'lchami (112x112)
        _margin_ratio: Chekka qo'shish nisbati (0.2 = 20%)
        _jpeg_quality: JPEG sifat darajasi (0-100)

    SFace talabi:
        - Kirish o'lchami: 112x112 piksel
        - Format: BGR (OpenCV standart)

    Example:
        cropper = FaceCropper(school_code="XOR-042")
        result = cropper.crop(frame, face, "cam-1")

        # Markazga yuborish uchun
        api_client.upload(result.jpeg_data, result.metadata)
    """

    # Konstant parametrlar
    OUTPUT_SIZE = (112, 112)
    MARGIN_RATIO = 0.2
    JPEG_QUALITY = 85

    def __init__(self, school_code: str):
        """
        Yuz kesuvchini yaratish.

        Args:
            school_code: Maktab kodi (metadata uchun)
        """
        self.school_code = school_code
        self._output_size = self.OUTPUT_SIZE
        self._margin_ratio = self.MARGIN_RATIO
        self._jpeg_quality = self.JPEG_QUALITY
        self.logger = get_logger(__name__)

    def crop(
        self,
        frame: np.ndarray,
        face: FaceDetection,
        camera_id: str,
        keep_image: bool = False
    ) -> CropResult:
        """
        Yuzni kesib JPEG ga aylantirish.

        Args:
            frame: Original kadr (BGR format)
            face: Aniqlangan yuz ma'lumotlari
            camera_id: Kamera identifikatori
            keep_image: Numpy array ham qaytarilsinmi

        Returns:
            CropResult: Kesish natijasi (JPEG + metadata)
        """
        # UUID generatsiya
        face_uuid = self._generate_uuid()

        # Yuzni kesish (margin bilan)
        cropped = self._crop_with_margin(frame, face.bbox)

        # 112x112 ga o'zgartirish
        resized = self._resize_to_output(cropped)

        # JPEG ga kodlash
        jpeg_data = self._encode_jpeg(resized)

        # Kadr hash'i
        frame_hash = self._calculate_frame_hash(frame)

        # Metadata yaratish
        metadata = self._create_metadata(
            face_uuid=face_uuid,
            camera_id=camera_id,
            bbox=face.bbox,
            frame_hash=frame_hash
        )

        return CropResult(
            uuid=face_uuid,
            jpeg_data=jpeg_data,
            metadata=metadata,
            crop_image=resized if keep_image else None
        )

    def _crop_with_margin(
        self,
        frame: np.ndarray,
        bbox: Tuple[int, int, int, int]
    ) -> np.ndarray:
        """
        Yuzni margin bilan kesish.

        Args:
            frame: Original kadr
            bbox: Yuz koordinatalari (x, y, w, h)

        Returns:
            np.ndarray: Kesilgan tasvir
        """
        x, y, w, h = bbox
        height, width = frame.shape[:2]

        # Margin hisoblash (20%)
        margin_x = int(w * self._margin_ratio)
        margin_y = int(h * self._margin_ratio)

        # Yangi koordinatalar (margin bilan)
        x1 = max(0, x - margin_x)
        y1 = max(0, y - margin_y)
        x2 = min(width, x + w + margin_x)
        y2 = min(height, y + h + margin_y)

        # Kesish
        cropped = frame[y1:y2, x1:x2]

        return cropped

    def _resize_to_output(self, image: np.ndarray) -> np.ndarray:
        """
        Tasvirni chiqish o'lchamiga keltirish.

        Args:
            image: Kesilgan tasvir

        Returns:
            np.ndarray: 112x112 o'lchamdagi tasvir
        """
        if image.size == 0:
            return np.zeros((self._output_size[1], self._output_size[0], 3), dtype=np.uint8)

        resized = cv2.resize(
            image,
            self._output_size,
            interpolation=cv2.INTER_AREA
        )

        return resized

    def _encode_jpeg(self, image: np.ndarray) -> bytes:
        """
        Tasvirni JPEG formatga aylantirish.

        Args:
            image: Numpy array tasvir

        Returns:
            bytes: JPEG formatdagi tasvir
        """
        encode_params = [cv2.IMWRITE_JPEG_QUALITY, self._jpeg_quality]
        success, encoded = cv2.imencode('.jpg', image, encode_params)

        if not success:
            self.logger.error("JPEG kodlashda xato")
            return b''

        return encoded.tobytes()

    def _generate_uuid(self) -> str:
        """
        Noyob UUID generatsiya qilish.

        Returns:
            str: UUID4 string
        """
        return str(uuid.uuid4())

    def _calculate_frame_hash(self, frame: np.ndarray) -> str:
        """
        Kadr hash'ini hisoblash.

        Args:
            frame: Original kadr

        Returns:
            str: SHA-256 hash (qisqa, 12 belgi)
        """
        # Kadr o'lchamini kichraytirish (tezlik uchun)
        # INTER_LINEAR — kichik kadrlar uchun INTER_AREA dan ~5x tez
        # (hash uchun sifat muhim emas)
        small = cv2.resize(frame, (32, 32), interpolation=cv2.INTER_LINEAR)

        # Hash hisoblash — BLAKE2b qisqa digest, kollyzion himoyasi yetarli.
        # Faqat 32x32 kadr — kichik input, hardware SHA256-NI bilan farq sezilmaydi.
        hash_obj = hashlib.blake2b(small.tobytes(), digest_size=6)
        return hash_obj.hexdigest()

    def _create_metadata(
        self,
        face_uuid: str,
        camera_id: str,
        bbox: Tuple[int, int, int, int],
        frame_hash: str
    ) -> CropMetadata:
        """
        Metadata yaratish.

        Args:
            face_uuid: Yuz UUID'si
            camera_id: Kamera identifikatori
            bbox: Yuz koordinatalari
            frame_hash: Kadr hash'i

        Returns:
            CropMetadata: To'ldirilgan metadata
        """
        captured_at = datetime.now(timezone.utc).isoformat()

        return CropMetadata(
            uuid=face_uuid,
            school_code=self.school_code,
            camera_id=camera_id,
            captured_at=captured_at,
            bbox=bbox,
            frame_hash=frame_hash
        )
