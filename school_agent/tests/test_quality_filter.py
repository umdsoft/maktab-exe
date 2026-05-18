"""
QualityFilter unit testlari (REAL mantiq - oldin stub edi).

Tekshiriladi:
- check(): umumiy zanjir (conf -> size -> blur -> pose)
- check_size / check_blur / check_pose alohida
- BLUR REZOLYUTSIYADAN MUSTAQIL (112x112 kanonik) - asosiy tuzatish
- chegaralar sozlanadi
- Laplacian variance / yaw burchak hisobi
"""

import numpy as np
import pytest
import cv2

from detection.quality_filter import QualityFilter, RejectReason
from detection.face_detector import FaceDetection
from config.config_manager import QualityConfig


def _sharp(h, w):
    """O'tkir tasvir - yuqori Laplacian variance."""
    rng = np.random.default_rng(42)
    return rng.integers(0, 255, (h, w, 3), dtype=np.uint8)


def _blurred(h, w):
    """Kuchli xira tasvir - past Laplacian variance (rad etilishi kerak)."""
    return cv2.GaussianBlur(_sharp(h, w), (31, 31), 0)


def _face(bbox, conf=0.95, landmarks=None):
    if landmarks is None:
        # Frontal: ko'zlar simmetrik, burun markazda
        landmarks = np.array([[30, 40], [80, 40], [55, 60],
                              [35, 85], [75, 85]], dtype=np.float32)
    return FaceDetection(bbox=bbox, confidence=conf,
                         landmarks=landmarks, frame_position=0)


class TestQualityFilter:

    @pytest.fixture
    def filter(self):
        return QualityFilter()

    @pytest.fixture
    def valid_face(self):
        return _face((100, 100, 120, 120))

    @pytest.fixture
    def small_face(self):
        return _face((100, 100, 50, 50))  # 50 < 80

    # ---- check() zanjiri ----

    def test_check_valid_face_passes(self, filter, valid_face):
        frame = _sharp(400, 400)
        r = filter.check(frame, valid_face)
        assert r.passed is True and r.reason == RejectReason.PASSED

    def test_check_small_face_rejected(self, filter, small_face):
        r = filter.check(_sharp(400, 400), small_face)
        assert r.passed is False and r.reason == RejectReason.TOO_SMALL

    def test_check_blurry_face_rejected(self, filter):
        frame = _blurred(400, 400)
        r = filter.check(frame, _face((100, 100, 120, 120)))
        assert r.passed is False and r.reason == RejectReason.TOO_BLURRY

    def test_check_side_face_rejected(self, filter):
        # Burun ko'zlardan keskin chetda -> katta yaw
        side = np.array([[30, 40], [80, 40], [120, 60],
                         [35, 85], [75, 85]], dtype=np.float32)
        r = filter.check(_sharp(400, 400),
                         _face((100, 100, 120, 120), landmarks=side))
        assert r.passed is False and r.reason == RejectReason.BAD_POSE

    def test_check_low_confidence_rejected(self, filter):
        r = filter.check(_sharp(400, 400),
                         _face((100, 100, 120, 120), conf=0.3))
        assert r.passed is False and r.reason == RejectReason.LOW_CONFIDENCE

    # ---- BLUR rezolyutsiyadan MUSTAQIL (asosiy tuzatish) ----

    def test_blur_scale_invariant(self, filter):
        """
        Bir xil kontent turli yuz O'LCHAMIDA ~bir xil blur_score
        berishi kerak (112x112 kanonik). Oldin xom Laplacian
        variance o'lchamga ~kvadratik bog'liq edi (336px ~9x 112px)
        - sobit chegara buzilardi. Endi kanonik -> mustaqil.

        Determenistik tik chiziqlar (resampling barqaror).
        """
        base = np.zeros((112, 112, 3), np.uint8)
        base[:, ::3] = 255  # har 3 px da tik oq chiziq (yuqori chastota)

        small = np.zeros((500, 500, 3), np.uint8)
        small[10:122, 10:122] = base
        big = np.zeros((500, 500, 3), np.uint8)
        big[10:346, 10:346] = cv2.resize(base, (336, 336),
                                         interpolation=cv2.INTER_NEAREST)

        _, s_small = filter.check_blur(small, _face((10, 10, 112, 112)))
        _, s_big = filter.check_blur(big, _face((10, 10, 336, 336)))

        # Ikkalasi ham o'tkir deb topiladi (o'tadi) va bir TARTIBDA
        # (xom variance bo'lsa ~9x farq bo'lardi - bu yo'q)
        assert s_small > filter._max_blur and s_big > filter._max_blur
        ratio = max(s_small, s_big) / min(s_small, s_big)
        assert ratio < 4.0, f"o'lchamga bog'liq qoldi (nisbat {ratio:.1f})"

    def test_blur_sharp_passes_blurred_fails(self, filter):
        ok, sv = filter.check_blur(_sharp(400, 400),
                                   _face((80, 80, 200, 200)))
        bad, bv = filter.check_blur(_blurred(400, 400),
                                    _face((80, 80, 200, 200)))
        assert ok is True and sv >= 30.0
        assert bad is False and bv < 30.0

    # ---- Sozlanish ----

    def test_size_threshold_configurable(self):
        f = QualityFilter(QualityConfig(min_face_px=40))
        ok, _ = f.check_size(_face((0, 0, 50, 50)))
        assert ok is True  # 50 >= 40

    def test_blur_threshold_configurable(self):
        # Juda yuqori chegara -> o'tkir tasvir ham rad etiladi
        f = QualityFilter(QualityConfig(max_blur=1e9))
        ok, _ = f.check_blur(_sharp(400, 400), _face((50, 50, 200, 200)))
        assert ok is False

    def test_pose_threshold_configurable(self):
        # nose offset 20 / eye_dist 50 -> yaw ~53° (clip saturatsiyasiz)
        side = np.array([[30, 40], [80, 40], [75, 60],
                         [35, 85], [75, 85]], dtype=np.float32)
        strict = QualityFilter(QualityConfig(max_yaw_deg=1))
        loose = QualityFilter(QualityConfig(max_yaw_deg=89))
        fc = _face((100, 100, 120, 120), landmarks=side)
        assert strict.check_pose(fc)[0] is False   # 53 > 1 -> rad
        assert loose.check_pose(fc)[0] is True      # 53 <= 89 -> o'tadi

    # ---- Past darajadagi hisob ----

    def test_laplacian_variance_calculation(self, filter):
        uniform = np.full((112, 112), 128, np.uint8)
        noisy = _sharp(112, 112)[:, :, 0]
        assert filter._calculate_laplacian_variance(uniform) == 0.0
        assert filter._calculate_laplacian_variance(noisy) > 100.0

    def test_yaw_angle_calculation(self, filter, valid_face):
        # Frontal (simmetrik) -> ~0; chap/o'ngga -> ishorasi farq qiladi
        frontal = filter._calculate_yaw_angle(valid_face.landmarks)
        assert abs(frontal) < 15.0
        skew = np.array([[30, 40], [80, 40], [120, 60],
                         [35, 85], [75, 85]], dtype=np.float32)
        assert abs(filter._calculate_yaw_angle(skew)) > 20.0
