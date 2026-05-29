"""
Offline yuz tanuvchi - SFace ONNX model.

Bu modul quyidagi vazifalarni bajaradi:
- Yuzdan 128 o'lchamli embedding vektor hosil qilish
- Lokal bazadagi vektorlar bilan solishtirish
- Kosinus o'xshashlik hisoblash
- Taxminiy shaxs aniqlash (offline rejimda)

MUHIM: Bu modul faqat INTERNET YO'Q bo'lganda ishlaydi.
Natija VAQTINCHALIK - markaz keyin tasdiqlaydi/tuzatadi.
Markaz natijasi doimo ustuvor.

Model: face_recognition_sface_2021dec.onnx
Kutubxona: cv2.FaceRecognizerSF
Embedding: 128 o'lchamli vektor

Example:
    recognizer = OfflineSFace("models/face_recognition_sface_2021dec.onnx")

    # Embedding olish
    embedding = recognizer.get_embedding(face_image)

    # Tanish
    result = recognizer.recognize(face_image, local_db)
    if result:
        print(f"Taxminiy: {result.person_id}, ishonch: {result.confidence}")

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from recognition.local_db import LocalDatabase
from utils.logger import get_logger


@dataclass
class RecognitionResult:
    """
    Tanish natijasi.

    Attributes:
        person_id: Aniqlangan shaxs identifikatori
        confidence: Ishonch darajasi (0-1)
        source: Natija manbasi ("offline")
        is_temporary: Natija vaqtinchalik (markaz tasdiqlashi kerak)
    """
    person_id: str
    confidence: float
    source: str = "offline"
    is_temporary: bool = True


class OfflineSFace:
    """
    SFace model bilan offline yuz tanuvchi.

    Faqat internet yo'q bo'lganda ishga tushadi.
    128 o'lchamli embedding hosil qiladi va lokal
    bazadagi vektorlar bilan solishtiradi.

    Attributes:
        model_path: ONNX model fayli yo'li
        _recognizer: OpenCV FaceRecognizerSF obyekti
        _match_threshold: O'xshashlik chegarasi (0-1)

    Ishlash tartibi:
        1. Yuzdan embedding olish (128 o'lcham)
        2. Lokal bazadagi barcha vektorlar bilan solishtirish
        3. Eng yaqin o'xshashlik threshold dan katta bo'lsa - tanildi
        4. Natija navbatga yoziladi (markaz tasdiqlashi uchun)

    Example:
        sface = OfflineSFace(threshold=0.55)
        sface.load_model("models/face_recognition_sface_2021dec.onnx")

        result = sface.recognize(face_112x112, local_db)
    """

    # Default parametrlar
    DEFAULT_THRESHOLD = 0.55
    EMBEDDING_SIZE = 128

    def __init__(
        self,
        model_path: str | None = None,
        match_threshold: float = DEFAULT_THRESHOLD,
        executor: ThreadPoolExecutor | None = None,
    ):
        """
        Offline tanuvchini yaratish.

        Args:
            model_path: ONNX model fayli yo'li
            match_threshold: O'xshashlik chegarasi (0-1)
        """
        self.model_path = model_path
        self._match_threshold = match_threshold
        self._recognizer: cv2.FaceRecognizerSF | None = None
        # ONNX inference thread-safety + GIL relief — bitta dedicated thread
        # Shared executor (`executor` param) bo'lsa, face_detector bilan
        # bitta thread'da seriallashtiriladi (1 thread vs 2).
        self._inference_lock = threading.Lock()
        self._executor = executor or ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="onnx-sface"
        )
        self._owns_executor = executor is None
        self.logger = get_logger(__name__)

        if model_path:
            self.load_model(model_path)
            # Pre-warm
            try:
                self._executor.submit(lambda: None).result(timeout=2.0)
            except Exception:
                pass

    async def get_embedding_async(self, face_image: np.ndarray) -> np.ndarray:
        """
        Embedding hosil qilish — ONNX dedicated thread'da.

        OPTIMALLASHTIRISH: executor max_workers=1 serializatsiya qiladi,
        shuning uchun async path lock siz ishlaydi (`_get_embedding_unlocked`).

        Args:
            face_image: Yuz tasvir (BGR)

        Returns:
            128-d numpy embedding
        """
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._executor, self._get_embedding_unlocked, face_image
        )

    async def recognize_async(
        self,
        face_image: np.ndarray,
        local_db: LocalDatabase
    ) -> RecognitionResult | None:
        """
        Yuz tanish — ONNX dedicated thread'da.

        Args:
            face_image: Yuz tasvir
            local_db: Lokal vektor bazasi

        Returns:
            RecognitionResult yoki None
        """
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._executor, self.recognize, face_image, local_db
        )

    def close(self) -> None:
        """Executor'ni yopish (faqat shaxsiy bo'lsa)."""
        if not self._owns_executor:
            return
        try:
            self._executor.shutdown(wait=True, cancel_futures=False)
        except Exception:
            pass

    def load_model(self, model_path: str) -> bool:
        """
        ONNX modelni yuklash.

        Args:
            model_path: Model fayli yo'li

        Returns:
            bool: Model muvaffaqiyatli yuklandi

        Raises:
            FileNotFoundError: Model fayli topilmasa
            RuntimeError: Model yuklanmasa
        """
        path = Path(model_path)
        if not path.exists():
            raise FileNotFoundError(f"Model fayli topilmadi: {model_path}")

        try:
            self._recognizer = cv2.FaceRecognizerSF.create(
                str(path),
                ""
            )
            self.model_path = str(path)
            self.logger.info(f"SFace model yuklandi: {path.name}")
            return True

        except Exception as e:
            self.logger.error(f"SFace model yuklashda xato: {e}")
            raise RuntimeError(f"Model yuklanmadi: {e}")

    def get_embedding(self, face_image: np.ndarray) -> np.ndarray:
        """
        Yuzdan embedding vektor olish.

        Args:
            face_image: 112x112 o'lchamdagi yuz rasmi (BGR)

        Returns:
            np.ndarray: 128 o'lchamli embedding vektor

        Raises:
            ValueError: Tasvir o'lchami noto'g'ri bo'lsa
        """
        if not self.is_loaded:
            raise RuntimeError("Model yuklanmagan")

        if face_image is None or face_image.size == 0:
            raise ValueError("Bo'sh tasvir berildi")

        # Sync chaqiriqlar uchun lock (test/GUI). Async path
        # `_get_embedding_unlocked` ni to'g'ridan ishlatadi (executor seq).
        with self._inference_lock:
            return self._get_embedding_unlocked(face_image)

    def _get_embedding_unlocked(self, face_image: np.ndarray) -> np.ndarray:
        """Embedding olish lock siz (faqat executor thread'idan chaqiriladi)."""
        if not self.is_loaded:
            raise RuntimeError("Model yuklanmagan")
        if face_image is None or face_image.size == 0:
            raise ValueError("Bo'sh tasvir berildi")

        if face_image.shape[:2] != (112, 112):
            face_image = cv2.resize(face_image, (112, 112))

        try:
            embedding = self._recognizer.feature(face_image)
            norm = np.linalg.norm(embedding)
            if norm > 0:
                embedding = embedding / norm
            return embedding.flatten()
        except Exception as e:
            self.logger.error("Embedding olishda xato: %s", e)
            raise ValueError(f"Embedding hosil qilinmadi: {e}") from e

    def recognize(
        self,
        face_image: np.ndarray,
        local_db: LocalDatabase
    ) -> RecognitionResult | None:
        """
        Yuzni lokal bazada tanish (vektorlashtirilgan, tez).

        Bazani har safar deshifrlash o'rniga keshlangan
        (N, 128) normalizatsiya qilingan matritsadan foydalanadi
        va bitta matritsa-vektor ko'paytmasi bilan eng yaqin
        moslikni topadi - O(n) Python loop o'rniga.

        Args:
            face_image: 112x112 o'lchamdagi yuz rasmi
            local_db: Lokal vektor bazasi

        Returns:
            RecognitionResult yoki None (tanilmasa)
        """
        try:
            # Embedding olish (get_embedding allaqachon L2-normalizatsiya qiladi)
            query = self.get_embedding(face_image).astype(np.float32)

            # Keshlangan normalizatsiya qilingan matritsa (deshifrlash bir marta)
            ids, matrix = local_db.get_embedding_matrix()

            if matrix.size == 0 or not ids:
                self.logger.debug("Lokal baza bo'sh, tanish mumkin emas")
                return None

            match = self._match_against_matrix(query, ids, matrix)
            if match is None:
                return None

            person_id, confidence = match
            return RecognitionResult(
                person_id=person_id,
                confidence=confidence,
                source="offline",
                is_temporary=True
            )

        except Exception as e:
            self.logger.error(f"Tanishda xato: {e}")
            return None

    def _match_against_matrix(
        self,
        query: np.ndarray,
        ids: list[str],
        matrix: np.ndarray
    ) -> tuple[str, float] | None:
        """
        Vektorlashtirilgan moslik qidirish.

        Matritsa qatorlari oldindan L2-normalizatsiya qilingan,
        shuning uchun kosinus o'xshashlik = matritsa-vektor
        skalyar ko'paytmasi (bitta BLAS amaliyoti).

        Args:
            query: So'rov embedding (normalizatsiya qilingan)
            ids: person_id'lar ro'yxati
            matrix: (N, 128) normalizatsiya qilingan matritsa

        Returns:
            (person_id, o'xshashlik) yoki None
        """
        q = query.ravel()
        q_norm = np.linalg.norm(q)
        if q_norm < 1e-10:
            return None
        q = q / q_norm

        # Kosinus o'xshashlik: barcha shaxslar uchun bir amaliyotda
        cosine = matrix @ q  # shakli (N,), [-1, 1]
        best_idx = int(np.argmax(cosine))
        best_cosine = float(cosine[best_idx])

        # [-1, 1] -> [0, 1] (compare() bilan bir xil semantika)
        similarity = (best_cosine + 1.0) / 2.0

        if similarity >= self._match_threshold:
            return ids[best_idx], similarity
        return None

    def compare(
        self,
        embedding1: np.ndarray,
        embedding2: np.ndarray
    ) -> float:
        """
        Ikki embedding o'rtasidagi o'xshashlikni hisoblash.

        Kosinus o'xshashlik formulasi:
        similarity = dot(a, b) / (norm(a) * norm(b))

        Args:
            embedding1: Birinchi embedding
            embedding2: Ikkinchi embedding

        Returns:
            float: O'xshashlik (0-1, katta = o'xshashroq)
        """
        # Flatten qilish (agar kerak bo'lsa)
        e1 = embedding1.flatten()
        e2 = embedding2.flatten()

        # Normalarni hisoblash
        norm1 = np.linalg.norm(e1)
        norm2 = np.linalg.norm(e2)

        if norm1 < 1e-10 or norm2 < 1e-10:
            return 0.0

        # Kosinus o'xshashlik
        cosine_sim = np.dot(e1, e2) / (norm1 * norm2)

        # 0-1 oralig'iga keltirish (kosinus -1 dan 1 gacha bo'lishi mumkin)
        similarity = (cosine_sim + 1) / 2

        return float(similarity)

    def find_match(
        self,
        embedding: np.ndarray,
        embeddings: list[tuple[str, np.ndarray]]
    ) -> tuple[str, float] | None:
        """
        Embedding uchun eng yaqin moslikni topish.

        Args:
            embedding: Tekshiriladigan embedding
            embeddings: (person_id, embedding) juftliklari

        Returns:
            Tuple[str, float] yoki None: (person_id, o'xshashlik)
        """
        if not embeddings:
            return None

        # Vektorlashtirilgan: Python loop o'rniga matritsa amaliyoti
        ids = [pid for pid, _ in embeddings]
        matrix = np.vstack([
            np.asarray(vec, dtype=np.float32).ravel()
            for _, vec in embeddings
        ])

        # Qatorlarni L2-normalizatsiya qilish
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms[norms < 1e-10] = 1.0
        matrix = matrix / norms

        return self._match_against_matrix(
            np.asarray(embedding, dtype=np.float32), ids, matrix
        )

    @property
    def is_loaded(self) -> bool:
        """Model yuklangan holatda mi."""
        return self._recognizer is not None

    @property
    def threshold(self) -> float:
        """Joriy o'xshashlik chegarasi."""
        return self._match_threshold

    @threshold.setter
    def threshold(self, value: float) -> None:
        """O'xshashlik chegarasini o'rnatish."""
        if 0.0 < value < 1.0:
            self._match_threshold = value
