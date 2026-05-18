"""
LocalDatabase (recognition/local_db.py) testlari.

Bu testlar refaktorlangan local_db.py modulini tekshiradi.
BaseRepository'dan meros olgan versiya.
"""

import pytest
import tempfile
from pathlib import Path
from datetime import datetime, timezone

import numpy as np

from recognition.local_db import LocalDatabase, PersonVector


class TestLocalDatabase:
    """LocalDatabase testlari."""

    @pytest.fixture
    def db(self):
        """Test database."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name

        db = LocalDatabase(db_path)
        yield db
        db.close()
        Path(db_path).unlink(missing_ok=True)

    @pytest.fixture
    def sample_embedding(self):
        """Test embedding (128 o'lcham)."""
        embedding = np.random.randn(128).astype(np.float32)
        # Normalize
        embedding = embedding / np.linalg.norm(embedding)
        return embedding

    def test_database_creation(self, db):
        """Database va jadvallar yaratilishi."""
        assert db.db_path.exists()

        # Jadvallar mavjudligini tekshirish
        row = db.fetch_one(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='persons'"
        )
        assert row is not None

        row = db.fetch_one(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='sync_state'"
        )
        assert row is not None

    def test_upsert_new_person(self, db, sample_embedding):
        """Yangi shaxs qo'shish."""
        result = db.upsert("person-001", sample_embedding)
        assert result is True

        # Tekshirish
        count = db.get_count()
        assert count == 1

    def test_upsert_update_existing(self, db, sample_embedding):
        """Mavjud shaxsni yangilash."""
        db.upsert("person-001", sample_embedding)

        # Yangi embedding bilan yangilash
        new_embedding = np.random.randn(128).astype(np.float32)
        result = db.upsert("person-001", new_embedding)
        assert result is True

        # Faqat bitta yozuv bo'lishi kerak
        count = db.get_count()
        assert count == 1

    def test_get_embedding(self, db, sample_embedding):
        """Embedding olish."""
        db.upsert("person-001", sample_embedding)

        retrieved = db.get_embedding("person-001")
        assert retrieved is not None
        assert retrieved.shape == (128,)

        # Qiymatlar yaqinligi
        np.testing.assert_array_almost_equal(retrieved, sample_embedding, decimal=5)

    def test_get_nonexistent_embedding(self, db):
        """Mavjud bo'lmagan embedding."""
        result = db.get_embedding("nonexistent")
        assert result is None

    def test_delete_person(self, db, sample_embedding):
        """Shaxsni o'chirish."""
        db.upsert("person-001", sample_embedding)
        assert db.get_count() == 1

        result = db.delete_person("person-001")
        assert result is True
        assert db.get_count() == 0

    def test_delete_nonexistent_person(self, db):
        """Mavjud bo'lmagan shaxsni o'chirish."""
        result = db.delete_person("nonexistent")
        assert result is False

    def test_get_all_embeddings(self, db):
        """Barcha embeddinglarni olish."""
        # Bir nechta shaxs qo'shish
        for i in range(5):
            embedding = np.random.randn(128).astype(np.float32)
            db.upsert(f"person-{i:03d}", embedding)

        all_embeddings = db.get_all_embeddings()
        assert len(all_embeddings) == 5

        # Har biri (person_id, embedding) tuple
        for person_id, embedding in all_embeddings:
            assert person_id.startswith("person-")
            assert embedding.shape == (128,)

    def test_get_person(self, db, sample_embedding):
        """Shaxs ma'lumotlarini olish."""
        db.upsert("person-001", sample_embedding)

        person = db.get_person("person-001")
        assert person is not None
        assert isinstance(person, PersonVector)
        assert person.person_id == "person-001"
        assert person.embedding.shape == (128,)
        assert isinstance(person.updated_at, datetime)

    def test_get_count(self, db, sample_embedding):
        """Shaxslar sonini olish."""
        assert db.get_count() == 0

        db.upsert("person-001", sample_embedding)
        assert db.get_count() == 1

        db.upsert("person-002", sample_embedding)
        assert db.get_count() == 2

    def test_person_count_property(self, db, sample_embedding):
        """person_count property."""
        db.upsert("person-001", sample_embedding)
        db.upsert("person-002", sample_embedding)

        assert db.person_count == 2

    def test_encryption(self, db):
        """Embedding shifrlangan holda saqlanishi."""
        # Original embedding
        original = np.array([1.0, 2.0, 3.0] * 42 + [1.0, 2.0], dtype=np.float32)  # 128 element
        db.upsert("person-001", original)

        # Raw database'dan o'qish
        row = db.fetch_one("SELECT embedding FROM persons WHERE person_id = ?", ("person-001",))
        assert row is not None

        # Shifrlangan ma'lumot original'dan farq qilishi kerak
        raw_bytes = row['embedding']
        assert raw_bytes != original.tobytes()

        # Ammo get_embedding() orqali to'g'ri qaytishi kerak
        retrieved = db.get_embedding("person-001")
        np.testing.assert_array_almost_equal(retrieved, original, decimal=5)

    def test_needs_sync_initial(self, db):
        """Dastlabki holatda sinxronlash kerak."""
        assert db.needs_sync() is True

    def test_last_sync_property(self, db):
        """last_sync property."""
        # Dastlab None
        assert db.last_sync is None

    def test_multiple_operations(self, db):
        """Ko'p operatsiyalar ketma-ketligi."""
        # 1. Qo'shish
        for i in range(10):
            embedding = np.random.randn(128).astype(np.float32)
            db.upsert(f"person-{i:03d}", embedding)

        assert db.get_count() == 10

        # 2. Ba'zilarini o'chirish
        db.delete_person("person-000")
        db.delete_person("person-005")
        assert db.get_count() == 8

        # 3. Ba'zilarini yangilash
        new_embedding = np.zeros(128, dtype=np.float32)
        db.upsert("person-001", new_embedding)

        # Yangilangan embeddingni tekshirish
        retrieved = db.get_embedding("person-001")
        np.testing.assert_array_almost_equal(retrieved, new_embedding, decimal=5)

    def test_large_batch(self, db):
        """Katta hajmdagi ma'lumotlar."""
        # 100 ta shaxs qo'shish
        for i in range(100):
            embedding = np.random.randn(128).astype(np.float32)
            db.upsert(f"person-{i:05d}", embedding)

        assert db.get_count() == 100

        # Barcha embeddinglarni olish
        all_embeddings = db.get_all_embeddings()
        assert len(all_embeddings) == 100


class TestLocalDatabaseSync:
    """Sinxronlash bilan bog'liq testlar."""

    @pytest.fixture
    def db(self):
        """Test database."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name

        db = LocalDatabase(db_path)
        yield db
        db.close()
        Path(db_path).unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_sync_from_server(self, db):
        """Server sinxronlash (mock)."""
        from unittest.mock import AsyncMock

        # Mock API client
        mock_client = AsyncMock()
        mock_client.get_persons_vectors.return_value = {
            "persons": [
                {
                    "person_id": "P001",
                    "embedding": list(np.random.randn(128).astype(float))
                },
                {
                    "person_id": "P002",
                    "embedding": list(np.random.randn(128).astype(float))
                }
            ],
            "deleted_ids": []
        }

        result = await db.sync_from_server(mock_client)
        assert result is True
        assert db.get_count() == 2
        assert db.last_sync is not None

    @pytest.mark.asyncio
    async def test_sync_with_deletions(self, db):
        """Sinxronlash + o'chirish."""
        from unittest.mock import AsyncMock

        # Avval ba'zi shaxslarni qo'shish
        db.upsert("P001", np.random.randn(128).astype(np.float32))
        db.upsert("P002", np.random.randn(128).astype(np.float32))
        db.upsert("P003", np.random.randn(128).astype(np.float32))

        # Mock API client - P001 ni o'chirish
        mock_client = AsyncMock()
        mock_client.get_persons_vectors.return_value = {
            "persons": [],
            "deleted_ids": ["P001"]
        }

        result = await db.sync_from_server(mock_client)
        assert result is True
        assert db.get_count() == 2  # P002 va P003 qoldi
        assert db.get_embedding("P001") is None

    @pytest.mark.asyncio
    async def test_sync_server_error(self, db):
        """Server xatosi."""
        from unittest.mock import AsyncMock

        mock_client = AsyncMock()
        mock_client.get_persons_vectors.return_value = None

        result = await db.sync_from_server(mock_client)
        assert result is False
