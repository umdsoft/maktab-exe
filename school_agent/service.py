"""
Windows Service wrapper - Maktab Monitoring Agent.

Bu modul agentni Windows Service sifatida ishga tushirish imkonini beradi.
Foydalanuvchi tizimga kirmagan bo'lsa ham fonda ishlaydi (LocalSystem).

Xususiyatlar:
- Xizmat nomi: SchoolMonitoringAgent
- Avtomatik ishga tushish (auto-start)
- Watchdog: 120 sek javob bermasa qayta ishga tushiradi
- Windows Recovery: xatoda avtomatik restart

O'rnatish:
    python service.py install
    python service.py start

O'chirish:
    python service.py stop
    python service.py remove

Texnologiya: pywin32 (win32serviceutil.ServiceFramework)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import sys
import time
import threading
from typing import Optional

import win32serviceutil
import win32service
import win32event
import servicemanager

from main import SchoolAgent
from utils.logger import setup_logger, get_logger


# Xizmat konstantalari
SERVICE_NAME = "SchoolMonitoringAgent"
SERVICE_DISPLAY_NAME = "Maktab Monitoring Agent"
SERVICE_DESCRIPTION = (
    "Maktab video monitoring tizimining lokal agenti. "
    "Kameralardan yuz topadi va markaziy serverga yuboradi."
)

# Watchdog timeout (sekundlarda)
WATCHDOG_TIMEOUT = 120


class SchoolAgentService(win32serviceutil.ServiceFramework):
    """
    Windows Service klassi - Maktab Monitoring Agent.

    ServiceFramework dan meros oladi va Windows Service sifatida
    ishlash uchun kerakli metodlarni implement qiladi.

    Attributes:
        _svc_name_: Xizmat nomi (registry uchun)
        _svc_display_name_: Ko'rsatiladigan nom
        _svc_description_: Xizmat tavsifi
        agent: SchoolAgent instansiyasi
        stop_event: To'xtatish hodisasi (Event)
        watchdog_thread: Watchdog monitori
    """

    _svc_name_ = SERVICE_NAME
    _svc_display_name_ = SERVICE_DISPLAY_NAME
    _svc_description_ = SERVICE_DESCRIPTION

    def __init__(self, args):
        """
        Service instansiyasini yaratish.

        Args:
            args: Windows Service argumentlari
        """
        win32serviceutil.ServiceFramework.__init__(self, args)
        self.stop_event = win32event.CreateEvent(None, 0, 0, None)
        self.agent: Optional[SchoolAgent] = None
        self.watchdog_thread: Optional[threading.Thread] = None
        self.last_heartbeat = time.time()
        self.is_running = False

    def SvcStop(self) -> None:
        """
        Xizmatni to'xtatish.

        Windows SCM (Service Control Manager) tomonidan chaqiriladi.
        Graceful shutdown amalga oshiriladi.
        """
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        win32event.SetEvent(self.stop_event)
        self.is_running = False

        if self.agent:
            self.agent.stop()

    def SvcDoRun(self) -> None:
        """
        Xizmatning asosiy ishlash funksiyasi.

        Windows SCM tomonidan xizmat ishga tushganda chaqiriladi.
        Agent yaratiladi va ishga tushiriladi.
        """
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STARTED,
            (self._svc_name_, '')
        )

        self.is_running = True
        self._start_watchdog()
        self._run_agent()

    def _run_agent(self) -> None:
        """Agentni ishga tushirish va asosiy tsiklni boshlash."""
        setup_logger()
        logger = get_logger(__name__)

        try:
            logger.info("Windows Service ishga tushmoqda...")
            self.agent = SchoolAgent()
            self.agent.start()

            # To'xtatish signalini kutish
            while self.is_running:
                self.last_heartbeat = time.time()
                rc = win32event.WaitForSingleObject(
                    self.stop_event,
                    5000  # 5 sekund
                )
                if rc == win32event.WAIT_OBJECT_0:
                    break

        except Exception as e:
            logger.error(f"Service xatosi: {e}")
            servicemanager.LogErrorMsg(f"Service xatosi: {e}")

    def _start_watchdog(self) -> None:
        """Watchdog monitorini ishga tushirish."""
        self.watchdog_thread = threading.Thread(
            target=self._watchdog_loop,
            daemon=True
        )
        self.watchdog_thread.start()

    def _watchdog_loop(self) -> None:
        """
        Watchdog tsikli - agentning javob berishini tekshiradi.

        Agar agent WATCHDOG_TIMEOUT sekunddan ko'p javob bermasa,
        xizmat qayta ishga tushiriladi.
        """
        logger = get_logger(__name__)

        while self.is_running:
            time.sleep(30)  # Har 30 sekundda tekshirish

            elapsed = time.time() - self.last_heartbeat
            if elapsed > WATCHDOG_TIMEOUT:
                logger.error(
                    f"Watchdog: Agent {elapsed:.0f}s javob bermadi. "
                    "Qayta ishga tushirilmoqda..."
                )
                self._restart_agent()

    def _restart_agent(self) -> None:
        """Agentni qayta ishga tushirish."""
        logger = get_logger(__name__)

        try:
            if self.agent:
                self.agent.stop()

            time.sleep(2)

            self.agent = SchoolAgent()
            self.agent.start()
            self.last_heartbeat = time.time()

            logger.info("Agent muvaffaqiyatli qayta ishga tushdi")
        except Exception as e:
            logger.error(f"Qayta ishga tushirishda xato: {e}")


def configure_recovery() -> None:
    """
    Windows Service recovery sozlamalarini o'rnatish.

    Xato yuz berganda avtomatik qayta ishga tushirish:
    - 1-xato: 60 sekunddan keyin restart
    - 2-xato: 60 sekunddan keyin restart
    - 3-xato: 60 sekunddan keyin restart

    Xavfsizlik: shell=True ISHLATILMAYDI (shell injection oldini olish).
    sc.exe to'liq yo'l bilan, argumentlar ro'yxat sifatida beriladi.
    """
    import os
    import subprocess

    # sc.exe to'liq yo'li (qisman yo'l / PATH hijacking oldini olish)
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    sc_exe = os.path.join(system_root, "System32", "sc.exe")

    # Argumentlar ro'yxati - shell tahlil qilmaydi (injection mumkin emas).
    # sc sintaksisi: "reset=" va "actions=" alohida token, qiymati keyingi token.
    args = [
        sc_exe, "failure", SERVICE_NAME,
        "reset=", "86400",
        "actions=", "restart/60000/restart/60000/restart/60000",
    ]

    logger = get_logger(__name__)
    try:
        result = subprocess.run(args, check=False, capture_output=True, text=True)
        if result.returncode != 0:
            logger.warning(
                f"Recovery sozlash kodi {result.returncode}: "
                f"{result.stderr.strip()}"
            )
    except OSError as e:
        logger.error(f"Recovery sozlanmadi (sc.exe topilmadi?): {e}")


if __name__ == '__main__':
    if len(sys.argv) == 1:
        # Xizmat sifatida ishga tushish
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(SchoolAgentService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        # Buyruq qatori orqali boshqarish
        if 'install' in sys.argv:
            win32serviceutil.HandleCommandLine(SchoolAgentService)
            configure_recovery()
        else:
            win32serviceutil.HandleCommandLine(SchoolAgentService)
