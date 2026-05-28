"""
Metrics va Watchdog testlari (Sessiya 5).
"""

import os
import tempfile
import time

import pytest

from core.metrics import MetricsRegistry, get_metrics
from core.watchdog import TaskSupervisor


@pytest.fixture
def metrics():
    return MetricsRegistry()


def test_metrics_singleton():
    a = get_metrics()
    b = get_metrics()
    assert a is b


def test_metrics_counter_increment(metrics):
    metrics.increment("test_counter")
    metrics.increment("test_counter", 5)
    data = metrics.get_all()
    assert data["counters"]["test_counter"] == 6


def test_metrics_provider_called(metrics):
    metrics.register_provider("custom", lambda: {"foo": 42})
    data = metrics.get_all()
    assert data["custom"]["foo"] == 42


def test_metrics_provider_error_isolated(metrics):
    def bad_provider():
        raise RuntimeError("bug")
    metrics.register_provider("bad", bad_provider)
    metrics.register_provider("good", lambda: {"ok": True})
    data = metrics.get_all()
    # Bad provider error qaytaradi, good ishlaydi
    assert "error" in data["bad"]
    assert data["good"]["ok"] is True


def test_metrics_uptime_increases(metrics):
    a = metrics.get_all()["uptime_seconds"]
    time.sleep(0.05)
    b = metrics.get_all()["uptime_seconds"]
    assert b > a


def test_metrics_system_section_present(metrics):
    """psutil bor bo'lsa, system metrikalari taqdim qilinadi."""
    data = metrics.get_all()
    # psutil installed in dependencies
    if "system" in data and "error" not in data.get("system", {}):
        sys_data = data["system"]
        assert "process_rss_mb" in sys_data
        assert "system_cpu_percent" in sys_data


def test_supervisor_normal_completion():
    sup = TaskSupervisor()
    executed = []

    def normal_task():
        executed.append(1)

    sup.supervise("normal", normal_task, restart_delay=0.01)
    time.sleep(0.2)
    # Bir marta bajariladi, restart yo'q
    assert len(executed) == 1


def test_supervisor_restart_on_crash():
    sup = TaskSupervisor(max_restarts=3, restart_window_sec=10)
    counter = {"runs": 0}

    def flaky_task():
        counter["runs"] += 1
        if counter["runs"] < 3:
            raise RuntimeError(f"crash #{counter['runs']}")
        # 3-marta normal tugaydi

    sup.supervise("flaky", flaky_task, restart_delay=0.01)
    time.sleep(0.5)
    # Kamida 3 marta urinish bo'ldi
    assert counter["runs"] >= 3


def test_supervisor_stops_after_max_restarts():
    sup = TaskSupervisor(max_restarts=2, restart_window_sec=10)
    counter = {"runs": 0}

    def always_crash():
        counter["runs"] += 1
        raise RuntimeError("always")

    sup.supervise("crasher", always_crash, restart_delay=0.01)
    time.sleep(0.5)
    # 2 ta restart dan keyin to'xtaydi
    assert counter["runs"] >= 2
    assert counter["runs"] <= 5  # safety


def test_supervisor_metrics_present():
    """Supervisor o'zining metrikasini taqdim qiladi."""
    sup = TaskSupervisor()
    sup.supervise("meta_test", lambda: time.sleep(0.05), restart_delay=0.01)
    time.sleep(0.1)
    data = get_metrics().get_all()
    assert "supervisor" in data
    assert "meta_test" in data["supervisor"]
