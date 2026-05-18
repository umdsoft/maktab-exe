"""
Performance optimizatsiya testlari.

Bu testlar quyidagilarni tasdiqlaydi:
- Embedding keshi: baza bir marta deshifrlanadi (har tanishda emas)
- Vektorlashtirilgan tanish to'g'ri natija beradi
- Kesh baza o'zgarganda yangilanadi
- Tanish katta bazada ham tez ishlaydi
"""

import time
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from recognition.local_db import LocalDatabase
from recognition.offline_sface import OfflineSFace


@pytest.fixture
def db():
    """Test database."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    database = LocalDatabase(db_path)
    yield database
    database.close()
    for suffix in ("", "-wal", "-shm"):
        try:
            Path(db_path + suffix).unlink(missing_ok=True)
        except PermissionError:
            pass


def _rand_emb():
    """Tasodifiy 128 o'lchamli embedding."""
    v = np.random.randn(128).astype(np.float32)
    return v / np.linalg.norm(v)


class TestEmbeddingCache:
    """Embedding keshi testlari."""

    def test_matrix_shape_and_normalization(self, db):
        """Matritsa to'g'ri shaklda va L2-normalizatsiya qilingan."""
        for i in range(10):
            db.upsert(f"P{i:03d}", _rand_emb())

        ids, matrix = db.get_embedding_matrix()

        assert len(ids) == 10
        assert matrix.shape == (10, 128)
        # Har bir qator L2-normalizatsiya qilingan (norma ~ 1.0)
        norms = np.linalg.norm(matrix, axis=1)
        np.testing.assert_allclose(norms, np.ones(10), atol=1e-5)

    def test_cache_decrypts_once(self, db):
        """Kesh: baza faqat bir marta deshifrlanadi, har murojaatda emas."""
        for i in range(20):
            db.upsert(f"P{i:03d}", _rand_emb())

        # _decrypt_embedding chaqiruvlarini sanash
        with patch.object(
            db, "_decrypt_embedding", wraps=db._decrypt_embedding
        ) as spy:
            # Birinchi murojaat - 20 ta deshifrlash
            db.get_embedding_matrix()
            first_calls = spy.call_count
            assert first_calls == 20

            # Keyingi 5 murojaat - deshifrlash YO'Q (keshdan)
            for _ in range(5):
                db.get_embedding_matrix()
            assert spy.call_count == first_calls  # o'zgarmadi

    def test_cache_invalidated_on_upsert(self, db):
        """Kesh upsert'dan keyin yangilanadi."""
        db.upsert("P001", _rand_emb())
        ids, _ = db.get_embedding_matrix()
        assert len(ids) == 1

        db.upsert("P002", _rand_emb())
        ids, matrix = db.get_embedding_matrix()
        assert len(ids) == 2
        assert matrix.shape == (2, 128)

    def test_cache_invalidated_on_delete(self, db):
        """Kesh delete'dan keyin yangilanadi."""
        db.upsert("P001", _rand_emb())
        db.upsert("P002", _rand_emb())
        db.get_embedding_matrix()  # keshlash

        db.delete_person("P001")
        ids, matrix = db.get_embedding_matrix()
        assert len(ids) == 1
        assert "P001" not in ids

    def test_empty_db_matrix(self, db):
        """Bo'sh baza - bo'sh matritsa."""
        ids, matrix = db.get_embedding_matrix()
        assert ids == []
        assert matrix.size == 0


class TestVectorizedRecognition:
    """Vektorlashtirilgan tanish to'g'riligi."""

    def test_exact_match_found(self, db):
        """Aniq mos keluvchi vektor topiladi."""
        sface = OfflineSFace(match_threshold=0.5)

        known = _rand_emb()
        db.upsert("TARGET", known)
        for i in range(50):
            db.upsert(f"OTHER{i}", _rand_emb())

        # get_embedding'ni mock qilib aynan known vektorni qaytarish
        with patch.object(sface, "get_embedding", return_value=known):
            result = sface.recognize(np.zeros((112, 112, 3), np.uint8), db)

        assert result is not None
        assert result.person_id == "TARGET"
        assert result.confidence > 0.99

    def test_no_match_below_threshold(self, db):
        """Threshold'dan past - moslik yo'q."""
        sface = OfflineSFace(match_threshold=0.999)

        for i in range(20):
            db.upsert(f"P{i}", _rand_emb())

        query = _rand_emb()
        with patch.object(sface, "get_embedding", return_value=query):
            result = sface.recognize(np.zeros((112, 112, 3), np.uint8), db)

        # Tasodifiy vektorlar 0.999 threshold'ga yetmaydi
        assert result is None

    def test_find_match_backward_compat(self, db):
        """find_match() (eski API) hali ishlaydi."""
        sface = OfflineSFace(match_threshold=0.5)
        target = _rand_emb()
        embeddings = [("A", _rand_emb()), ("TARGET", target), ("B", _rand_emb())]

        match = sface.find_match(target, embeddings)
        assert match is not None
        assert match[0] == "TARGET"


class TestRecognitionPerformance:
    """Tanish tezligi (katta baza)."""

    def test_large_db_recognition_fast(self, db):
        """1000 shaxsli bazada tanish tez (keshdan keyin < 50ms)."""
        sface = OfflineSFace(match_threshold=0.5)

        for i in range(1000):
            db.upsert(f"P{i:04d}", _rand_emb())

        query = _rand_emb()

        # Keshni oldindan qurish (birinchi murojaat sekinroq - deshifrlash)
        db.get_embedding_matrix()

        with patch.object(sface, "get_embedding", return_value=query):
            start = time.perf_counter()
            for _ in range(20):
                sface.recognize(np.zeros((112, 112, 3), np.uint8), db)
            elapsed = time.perf_counter() - start

        avg_ms = (elapsed / 20) * 1000
        # Vektorlashtirilgan: 1000 shaxs uchun ham har tanish < 50ms
        assert avg_ms < 50, f"Tanish juda sekin: {avg_ms:.1f}ms"
