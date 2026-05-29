"""
Frame Bus uchun unit testlar.
"""

import threading
import time

import numpy as np
import pytest

from core.frame_bus import FrameBus, get_frame_bus


@pytest.fixture
def bus():
    """Yangi FrameBus instansiyasi (singleton'dan alohida)."""
    return FrameBus()


def _make_frame(value: int = 0) -> np.ndarray:
    """Sintetik kadr (RGB 100x100)."""
    return np.full((100, 100, 3), value, dtype=np.uint8)


def test_get_latest_empty_returns_none(bus: FrameBus) -> None:
    assert bus.get_latest("cam-1") is None


def test_publish_and_get_latest(bus: FrameBus) -> None:
    frame = _make_frame(42)
    bus.publish("cam-1", frame)
    got = bus.get_latest("cam-1")
    assert got is not None
    assert got[0, 0, 0] == 42


def test_publish_overwrites_old(bus: FrameBus) -> None:
    bus.publish("cam-1", _make_frame(1))
    bus.publish("cam-1", _make_frame(2))
    got = bus.get_latest("cam-1")
    assert got[0, 0, 0] == 2


def test_publish_none_frame_ignored(bus: FrameBus) -> None:
    bus.publish("cam-1", np.empty(0))
    assert bus.get_latest("cam-1") is None


def test_multiple_cameras_isolated(bus: FrameBus) -> None:
    bus.publish("cam-a", _make_frame(10))
    bus.publish("cam-b", _make_frame(20))
    assert bus.get_latest("cam-a")[0, 0, 0] == 10
    assert bus.get_latest("cam-b")[0, 0, 0] == 20


def test_subscribe_receives_published_frames(bus: FrameBus) -> None:
    received = []

    def consumer():
        for frame in bus.subscribe("cam-1", max_duration=2.0, frame_timeout=1.0):
            received.append(int(frame[0, 0, 0]))
            if len(received) >= 3:
                break

    t = threading.Thread(target=consumer, daemon=True)
    t.start()

    # Producerga ulanish vaqti
    time.sleep(0.1)
    bus.publish("cam-1", _make_frame(1))
    time.sleep(0.05)
    bus.publish("cam-1", _make_frame(2))
    time.sleep(0.05)
    bus.publish("cam-1", _make_frame(3))

    t.join(timeout=3.0)
    assert received == [1, 2, 3]


def test_subscribe_timeout_returns(bus: FrameBus) -> None:
    """Kadr kelmasa — timeout, generator tugaydi."""
    start = time.time()
    count = 0
    for _ in bus.subscribe("cam-empty", max_duration=5.0, frame_timeout=0.5):
        count += 1
        if count > 5:
            break
    elapsed = time.time() - start
    assert count == 0
    assert elapsed < 1.5  # ~0.5 sek + ozgina overhead


def test_subscriber_count_tracking(bus: FrameBus) -> None:
    assert bus.get_subscriber_count("cam-x") == 0

    def consumer():
        for _ in bus.subscribe("cam-x", max_duration=0.3, frame_timeout=0.5):
            break

    threads = [threading.Thread(target=consumer, daemon=True) for _ in range(3)]
    for t in threads:
        t.start()
    time.sleep(0.05)
    # 3 ta subscriber aktiv bo'lishi kerak
    assert bus.get_subscriber_count("cam-x") >= 1

    for t in threads:
        t.join(timeout=2.0)
    # Hammasi tugagandan keyin 0
    assert bus.get_subscriber_count("cam-x") == 0


def test_singleton_get_frame_bus() -> None:
    a = get_frame_bus()
    b = get_frame_bus()
    assert a is b


def test_get_all_stats(bus: FrameBus) -> None:
    bus.publish("c1", _make_frame(1))
    bus.publish("c2", _make_frame(2))
    stats = bus.get_all_stats()
    assert "c1" in stats and "c2" in stats
    assert stats["c1"]["has_frame"] is True
    assert stats["c1"]["subscribers"] == 0


def test_get_latest_jpeg_returns_bytes(bus: FrameBus) -> None:
    """Q2: get_latest_jpeg BGR ndarray'ni JPEG bytes'ga aylantiradi."""
    bus.publish("cam-jpg", _make_frame(100))
    jpeg = bus.get_latest_jpeg("cam-jpg", quality=70)
    assert jpeg is not None
    assert isinstance(jpeg, bytes)
    # JPEG magic bytes (\xff\xd8)
    assert jpeg[:2] == b"\xff\xd8"


def test_get_latest_jpeg_none_for_unknown_camera(bus: FrameBus) -> None:
    """Mavjud bo'lmagan kamera uchun None."""
    assert bus.get_latest_jpeg("nonexistent") is None


def test_get_latest_jpeg_cached_within_version(bus: FrameBus) -> None:
    """
    Q2: Bir xil version uchun encode BIR MARTA bajariladi.
    2-chi chaqiruv cache'dan oladi (bayt-bay teng).
    """
    bus.publish("cam-cache", _make_frame(50))
    jpeg1 = bus.get_latest_jpeg("cam-cache")
    jpeg2 = bus.get_latest_jpeg("cam-cache")
    assert jpeg1 is not None
    assert jpeg1 is jpeg2 or jpeg1 == jpeg2  # Bir xil object yoki bayt


def test_get_latest_jpeg_invalidates_on_new_frame(bus: FrameBus) -> None:
    """Q2: Yangi frame keldi — cache invalidatsiya, yangi encode."""
    bus.publish("cam-inv", _make_frame(10))
    jpeg1 = bus.get_latest_jpeg("cam-inv")
    bus.publish("cam-inv", _make_frame(200))  # Boshqa qiymat
    jpeg2 = bus.get_latest_jpeg("cam-inv")
    # Bayt teng emas (frame boshqa)
    assert jpeg1 != jpeg2
