"""
ClassroomGallery - sinfga cheklangan SFace galereya.

Nega sinfga cheklangan: butun maktab (yuzlab) o'rniga faqat
o'sha sinf o'quvchilari (25-35) bilan solishtirish - noto'g'ri
moslik ehtimoli keskin tushadi va matmul mikrosoniya bo'ladi.
Bu aniqlik va tezlikning eng katta yutug'i.

Solishtirish: XOM kosinus o'xshashlik ([-1, 1]). SFace uchun
"bir xil shaxs" standart chegarasi ~0.36 (OpenCV default ~0.363).
Eski (cos+1)/2 -> 0.55 shkalasi juda bo'sh edi (xom ~0.10).

local_db.get_embedding_matrix() allaqachon deshifrlangan +
L2-normalizatsiya qilingan (N,128) matritsa va keshli beradi -
biz shundan faqat sinf o'quvchilari qatorlarini ajratamiz.

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

from typing import List, Optional, Tuple, Iterable

import numpy as np

from utils.logger import get_logger

# SFace "bir xil shaxs" xom kosinus chegarasi (OpenCV tavsiyasi ~0.363)
DEFAULT_COSINE_THRESHOLD = 0.36


class ClassroomGallery:
    """
    Bitta sinf uchun SFace embedding galereyasi.

    Attributes:
        codes: galereyadagi student_code lar (N ta)
        matrix: (N, 128) L2-normalizatsiya qilingan float32
        threshold: xom kosinus chegarasi (>= -> moslik)
    """

    def __init__(
        self,
        codes: List[str],
        matrix: np.ndarray,
        threshold: float = DEFAULT_COSINE_THRESHOLD,
    ):
        self.codes = codes
        self.matrix = matrix
        self.threshold = threshold
        self.logger = get_logger(__name__)

    @property
    def size(self) -> int:
        """Galereyadagi shaxslar soni."""
        return len(self.codes)

    @classmethod
    def from_local_db(
        cls,
        local_db,
        roster_codes: Iterable[str],
        threshold: float = DEFAULT_COSINE_THRESHOLD,
    ) -> "ClassroomGallery":
        """
        local_vectors.db dan faqat sinf o'quvchilari galereyasini qurish.

        Args:
            local_db: LocalDatabase (get_embedding_matrix beradi)
            roster_codes: shu sinf o'quvchilarining student_code lari
            threshold: xom kosinus chegarasi

        Returns:
            ClassroomGallery (bo'sh bo'lishi mumkin - vektor yo'q bo'lsa)
        """
        wanted = set(roster_codes)
        all_ids, all_matrix = local_db.get_embedding_matrix()

        if not wanted or all_matrix.size == 0 or not all_ids:
            return cls([], np.empty((0, 0), dtype=np.float32), threshold)

        sel_idx = [i for i, pid in enumerate(all_ids) if pid in wanted]
        if not sel_idx:
            return cls([], np.empty((0, 0), dtype=np.float32), threshold)

        codes = [all_ids[i] for i in sel_idx]
        matrix = all_matrix[sel_idx].astype(np.float32, copy=True)
        return cls(codes, matrix, threshold)

    def match(
        self,
        embedding: np.ndarray
    ) -> Optional[Tuple[str, float]]:
        """
        Embedding uchun sinfdagi eng yaqin o'quvchini topish.

        Args:
            embedding: SFace embedding (128,). L2-normalizatsiya
                qilinmagan bo'lsa - bu yerda qilinadi.

        Returns:
            (student_code, cosine) yoki None (chegaradan past / bo'sh)
        """
        if self.matrix.size == 0 or not self.codes:
            return None

        q = np.asarray(embedding, dtype=np.float32).ravel()
        q_norm = np.linalg.norm(q)
        if q_norm < 1e-10:
            return None
        q = q / q_norm

        # Galereya qatorlari oldindan L2-normalizatsiya qilingan ->
        # kosinus = oddiy matritsa-vektor skalyar ko'paytma.
        cosine = self.matrix @ q  # (N,), [-1, 1]
        best_idx = int(np.argmax(cosine))
        best_cos = float(cosine[best_idx])

        if best_cos >= self.threshold:
            return self.codes[best_idx], best_cos
        return None

    def best(
        self,
        embedding: np.ndarray
    ) -> Optional[Tuple[str, float]]:
        """
        Eng yaqin nomzod (chegaradan QAT'IY NAZAR) - diagnostika uchun.

        match() None qaytarganda "qanchalik yaqin edi?" ni bilish
        uchun (0.30 -> chegarani sozlash; 0.05 -> enrollment yomon).

        Returns:
            (student_code, cosine) yoki None (galereya bo'sh)
        """
        if self.matrix.size == 0 or not self.codes:
            return None
        q = np.asarray(embedding, dtype=np.float32).ravel()
        n = np.linalg.norm(q)
        if n < 1e-10:
            return None
        cosine = self.matrix @ (q / n)
        i = int(np.argmax(cosine))
        return self.codes[i], float(cosine[i])
