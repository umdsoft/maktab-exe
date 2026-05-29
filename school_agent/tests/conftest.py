"""
Pytest konfiguratsiya va umumiy fixtures.

Bu fayl barcha testlar uchun umumiy sozlamalar va
fixtures ni o'z ichiga oladi.
"""

from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest


@pytest.fixture(scope="session")
def test_assets_dir():
    """Test assets papkasi."""
    return Path(__file__).parent / "assets"


@pytest.fixture
def sample_frame():
    """640x480 test kadr."""
    return np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)


@pytest.fixture
def sample_face_112():
    """112x112 test yuz rasmi."""
    return np.random.randint(0, 255, (112, 112, 3), dtype=np.uint8)


@pytest.fixture
def sample_jpeg():
    """Test JPEG bytes."""
    import cv2
    img = np.random.randint(0, 255, (112, 112, 3), dtype=np.uint8)
    _, jpeg = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return jpeg.tobytes()


@pytest.fixture
def sample_metadata():
    """Test metadata."""
    return {
        "uuid": "test-uuid-1234",
        "school_code": "XOR-042",
        "camera_id": "cam-1",
        "captured_at": "2024-01-15T10:30:00Z",
        "bbox": [100, 100, 120, 120],
        "frame_hash": "abc123"
    }


@pytest.fixture
def sample_embedding():
    """128 o'lchamli test embedding."""
    embedding = np.random.randn(128).astype(np.float32)
    # Normalize
    embedding = embedding / np.linalg.norm(embedding)
    return embedding


@pytest.fixture
def mock_config():
    """Mock konfiguratsiya."""
    config = Mock()
    config.school_code = "XOR-042"
    config.school_name = "Test Maktab"
    config.server_url = "https://test.local"
    config.client_id = "test_client_id"
    config.client_secret = "test_client_secret"
    config.cameras = []
    return config


# Pytest markers
def pytest_configure(config):
    """Pytest konfiguratsiyasi."""
    config.addinivalue_line(
        "markers", "slow: marks tests as slow (deselect with '-m \"not slow\"')"
    )
    config.addinivalue_line(
        "markers", "integration: marks tests as integration tests"
    )
    config.addinivalue_line(
        "markers", "requires_camera: marks tests that require camera hardware"
    )
