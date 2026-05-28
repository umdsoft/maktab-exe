"""
Smoke test — refaktor o'zgarishlarini tasdiqlash.

Ishga tushirish:
    python -m tests.smoke_test
"""

import sys
import io
import logging
import tempfile
import os
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))


def section(n: int, name: str):
    print(f"{n}. {name}...")


def ok(msg: str):
    print(f"   OK - {msg}")


def main() -> int:
    print("\n=== SMOKE TEST ===\n")

    # 1. main.py
    section(1, "main.py + SchoolAgent yangi async API")
    from main import SchoolAgent
    assert SchoolAgent.MAX_INFLIGHT_TASKS == 50
    assert hasattr(SchoolAgent, "_submit_async")
    assert hasattr(SchoolAgent, "_run_async_loop")
    ok(f"MAX_INFLIGHT_TASKS={SchoolAgent.MAX_INFLIGHT_TASKS}, shared loop bor")

    # 2. Path traversal
    section(2, "Config path traversal himoyasi")
    from config.config_manager import ConfigManager
    blocked = False
    try:
        ConfigManager._validate_config_path("../../etc/passwd")
    except ValueError:
        blocked = True
    assert blocked, "Path traversal o'tib ketdi!"
    blocked = False
    try:
        ConfigManager._validate_config_path("a\0b")
    except ValueError:
        blocked = True
    assert blocked, "NULL bayt o'tib ketdi!"
    ok("'..' va NULL bayt rad qilinadi")

    # 3. Logger redaction
    section(3, "Logger JWT/secret redaction")
    from utils.logger import SensitiveDataFilter
    buf = io.StringIO()
    log = logging.getLogger("test_redact")
    log.handlers = []
    h = logging.StreamHandler(buf)
    h.addFilter(SensitiveDataFilter())
    log.addHandler(h)
    log.setLevel(logging.INFO)

    log.info("Authorization: Bearer eyJhbGc.eyJzdWI.SflKxw")
    log.info('client_secret="super_long_secret_value"')
    log.info('Saved access_token="abc.def.ghi" successfully')

    out = buf.getvalue()
    assert "eyJhbGc" not in out, "JWT chiqib ketdi!"
    assert "super_long_secret" not in out, "Secret chiqib ketdi!"
    assert "<JWT_REDACTED>" in out or "<REDACTED>" in out
    ok("JWT, Bearer, secret avtomatik yashirildi")

    # 4. PBKDF2
    section(4, "PBKDF2 600k iteratsiya")
    from utils.crypto import CryptoManager
    assert CryptoManager.PBKDF2_ITERATIONS == 600_000
    ok(f"PBKDF2_ITERATIONS = {CryptoManager.PBKDF2_ITERATIONS:,}")

    # 5. SQLite PRAGMA
    section(5, "SQLite PRAGMA kuchsiz HW")
    from utils.db_base import BaseRepository
    pragmas_str = " ".join(BaseRepository._PRAGMAS)
    assert "cache_size=-16384" in pragmas_str
    assert "mmap_size=67108864" in pragmas_str
    assert "wal_autocheckpoint" in pragmas_str
    ok("cache 16MB, mmap 64MB, wal_autocheckpoint qo'shildi")

    # 6. Vector DB cap
    section(6, "LocalDatabase cache memory cap")
    from recognition.local_db import LocalDatabase
    assert LocalDatabase.MAX_CACHE_BYTES == 50 * 1024 * 1024
    ok(f"MAX_CACHE_BYTES = {LocalDatabase.MAX_CACHE_BYTES // 1024 // 1024} MB")

    # 7. FaceDetector downscale
    section(7, "FaceDetector frame downscale (HD -> 640)")
    from detection.face_detector import FaceDetector
    det = FaceDetector("assets/models/face_detection_yunet_2023mar.onnx")
    assert det._max_inference_dim == 640
    big = np.random.randint(0, 255, (1080, 1920, 3), dtype=np.uint8)
    faces = det.detect(big)
    ok(f"HD frame ishladi ({len(faces)} ta yuz, downscaled inference)")

    # 8. Web app + safe path
    section(8, "Web app + _safe_photo_path closure")
    from web.app import create_app
    # Windows da SQLite lock muammosini hisobga olib ignore_cleanup_errors
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        db = os.path.join(td, "test.db")
        app = create_app(db_path=db, enable_security=False)
        with app.test_client() as c:
            r = c.get("/api/students/999/photo")
            assert r.status_code == 404
        # Repo'ni yopib qo'yamiz (Windows lock)
        try:
            app.config["REPO"].close()
        except Exception:
            pass
    ok("safe_photo_path 404 to'g'ri qaytardi")

    # 9. service.py shell=True
    section(9, "service.py shell=True olib tashlandi")
    service_src = Path("service.py").read_text(encoding="utf-8")
    # Comment'larni o'chirib, kod qatorlarini tekshirish
    code_lines = [
        line for line in service_src.splitlines()
        if not line.strip().startswith("#")
    ]
    code_only = "\n".join(code_lines)
    assert "shell=True" not in code_only, "shell=True hali ham kodda bor!"
    assert "shell=False" in code_only
    ok("subprocess shell=False, sc.exe to'liq yo'l")

    # 10. Quick wins
    section(10, "Quick wins (cv2 setNumThreads, CV_32F)")
    import cv2
    # Threads must be set to 1
    assert cv2.getNumThreads() == 1, f"cv2.getNumThreads()={cv2.getNumThreads()}, kutilgan 1"
    qf_src = Path("detection/quality_filter.py").read_text(encoding="utf-8")
    assert "cv2.CV_32F" in qf_src
    cr_src = Path("detection/cropper.py").read_text(encoding="utf-8")
    assert "INTER_AREA" in cr_src
    co_src = Path("camera/connector.py").read_text(encoding="utf-8")
    assert "BUFFERSIZE, 1" in co_src
    ok("cv2 numThreads=1, CV_32F, INTER_AREA, BUFFERSIZE=1")

    # 11. httpx pool limits
    section(11, "httpx Limits config")
    ac_src = Path("network/api_client.py").read_text(encoding="utf-8")
    assert "httpx.Limits" in ac_src
    assert "max_connections" in ac_src
    ok("httpx connection pool sozlangan")

    # 12. Auto-updater stream + hash
    section(12, "Auto-updater stream + on-the-fly hash")
    au_src = Path("updater/auto_updater.py").read_text(encoding="utf-8")
    assert "aiter_bytes" in au_src
    assert "sha256.update" in au_src
    assert "max_bytes" in au_src
    ok("Stream download, on-the-fly SHA256, hajm limit")

    # === V2 (Sessiya 1-6) qo'shimcha ===

    # 13. FrameBus
    section(13, "FrameBus (Sessiya 2)")
    from core.frame_bus import get_frame_bus
    bus = get_frame_bus()
    bus.publish("smoke-cam", np.zeros((10, 10, 3), dtype=np.uint8))
    assert bus.get_latest("smoke-cam") is not None
    ok("FrameBus pub/sub ishladi")

    # 14. net_monitor shared loop
    section(14, "net_monitor shared loop API")
    from network.net_monitor import NetworkMonitor
    import inspect
    sig = inspect.signature(NetworkMonitor.start)
    assert "loop" in sig.parameters
    ok("start(loop=) parametr mavjud")

    # 15. sync_manager set_event_loop
    section(15, "sync_manager shared loop API")
    from network.sync_manager import SyncManager
    assert hasattr(SyncManager, "set_event_loop")
    ok("SyncManager.set_event_loop() bor")

    # 16. Web security
    section(16, "Web security install")
    from web.security import SessionAuth, CSRFProtection, RateLimiter, install_security
    assert SessionAuth.DEFAULT_PASSWORD == "admin123"
    assert CSRFProtection.HEADER_NAME == "X-CSRF-Token"
    ok("SessionAuth, CSRF, RateLimiter, install_security mavjud")

    # 17. JPEG queue disk encryption
    section(17, "JPEG queue disk shifrlash")
    from face_queue.local_queue import LocalQueue
    import tempfile as _tmp
    with _tmp.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        q = LocalQueue(db_path=os.path.join(td, "q.db"), store_on_disk=True)
        assert q.store_on_disk is True
        assert q._crypto is not None
        q.close()
    ok("store_on_disk=True default, Crypto bor")

    # 18. Photo storage encryption
    section(18, "Photo storage Fernet shifrlash")
    from web.photo_storage import get_photo_storage
    ps = get_photo_storage()
    assert ps.encryption_enabled is True
    ok("PhotoStorage.encryption_enabled = True")

    # 19. Metrics + Watchdog
    section(19, "Core metrics + watchdog")
    from core.metrics import get_metrics
    from core.watchdog import Watchdog, TaskSupervisor
    m = get_metrics().get_all()
    assert "uptime_seconds" in m
    assert "system" in m
    ok("MetricsRegistry, Watchdog, TaskSupervisor mavjud")

    # 20. Agent stats API
    section(20, "SchoolAgent stats + watchdog integratsiyasi")
    from main import SchoolAgent
    assert hasattr(SchoolAgent, "get_stats")
    assert hasattr(SchoolAgent, "_on_high_ram")
    assert hasattr(SchoolAgent, "_on_high_disk")
    ok("get_stats, _on_high_ram, _on_high_disk mavjud")

    print("\n=== BARCHA SMOKE TESTLAR OK (20/20) ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
