# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller Spec fayli - Maktab Monitoring Agent.

Bu fayl PyInstaller orqali EXE yaratish uchun konfiguratsiya.

Rejim: --onedir (--onefile EMAS)
Sabab: OpenCV va ONNX modellari bilan tezroq va barqaror.

Qurish:
    pyinstaller agent.spec

Natija:
    dist/school_agent/
        SchoolAgent.exe
        *.dll
        assets/
            models/
            icons/

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import sys
from pathlib import Path

# Loyiha papkasi
PROJECT_ROOT = Path(SPECPATH)

# Analysis
a = Analysis(
    # Asosiy kirish nuqtasi
    ['main.py'],

    # Qo'shimcha qidiruv yo'llari
    pathex=[str(PROJECT_ROOT)],

    # Ma'lumot fayllari (modellar, ikonlar, config, web shabloni)
    datas=[
        # ONNX modellar
        ('assets/models/face_detection_yunet_2023mar.onnx', 'assets/models'),
        ('assets/models/face_recognition_sface_2021dec.onnx', 'assets/models'),

        # Tray ikonlari
        ('assets/icons/icon_green.ico', 'assets/icons'),
        ('assets/icons/icon_yellow.ico', 'assets/icons'),
        ('assets/icons/icon_red.ico', 'assets/icons'),
        ('assets/icons/icon_gray.ico', 'assets/icons'),

        # Konfiguratsiya sxemasi
        ('config/config.schema.json', 'config'),

        # Web UI shabloni va static fayllar (v2)
        ('web/templates', 'web/templates'),
        ('web/static', 'web/static'),

        # Scripts (migrate_pii — web/app.py lazy import qiladi)
        ('scripts', 'scripts'),
    ],

    # Yashirin importlar (dinamik yuklanadigan modullar)
    hiddenimports=[
        # OpenCV
        'cv2',
        'cv2.data',

        # NumPy
        'numpy',
        'numpy.core._methods',
        'numpy.lib.format',

        # Windows Service
        'win32timezone',
        'win32service',
        'win32serviceutil',
        'win32event',
        'servicemanager',
        'win32crypt',  # DPAPI shifrlash uchun

        # Pystray backends
        'pystray._win32',

        # PIL/Pillow
        'PIL._tkinter_finder',

        # Cryptography
        'cryptography.hazmat.backends.openssl',
        'cryptography.hazmat.bindings._rust',

        # httpx
        'httpx',
        'httpcore',
        'h2',

        # Async
        'asyncio',
        'anyio',
        'anyio._backends._asyncio',

        # JSON Schema
        'jsonschema',
        'jsonschema.protocols',

        # SQLite
        'sqlite3',

        # Logging
        'logging.handlers',

        # Flask + web UI (v2)
        'flask',
        'jinja2',
        'werkzeug',
        'webview',

        # psutil (Sessiya 5 — watchdog/metrics)
        'psutil',

        # TurboJPEG (D1 — JPEG encode 2-3× tez, ixtiyoriy)
        'turbojpeg',

        # Watchdog file watcher (kelajak — file watcher uchun)
        'watchdog',
        'watchdog.observers',
        'watchdog.events',

        # Loyiha modullari (v2 + v2.3 - barcha yangi modullar)
        'core',
        'core.frame_bus',
        'core.metrics',
        'core.watchdog',
        'web.app',
        'web.security',
        'web.photo_storage',
        'face_queue',
        'face_queue.local_queue',
        'school',
        'school.school_repository',
        'school.consent_manager',         # v2.3 — Consent management
        'utils.audit_log',                # v2.2 — Audit log
        'utils.backup_manager',           # v2.3 — Backup/restore
        'utils.jpeg_codec',               # v2.3 — TurboJPEG wrapper
        'updater.auto_updater',           # v2.3 — Auto-update integration
        # Migration scripts (web/app.py lazy import qiladi)
        'scripts',
        'scripts.migrate_pii',
    ],

    # Excludes (keraksiz modullar)
    excludes=[
        'tkinter',
        'matplotlib',
        'scipy',
        'pandas',
        'IPython',
        'notebook',
        'pytest',
        'sphinx',
    ],

    # Hook yo'llari
    hookspath=[],

    # Runtime hooks
    runtime_hooks=[],

    # Cipher (shifrlash) - None = shifrlashsiz
    cipher=None,

    # noarchive = False (standart)
    noarchive=False,
)

# PYZ (Python ZIP archive)
pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=None,
)

# EXE
exe = EXE(
    pyz,
    a.scripts,
    [],  # a.binaries va a.zipfiles COLLECT ga o'tadi (onedir rejim)
    exclude_binaries=True,  # COLLECT ga qoldirish
    name='SchoolAgent',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[
        'vcruntime140.dll',
        'python3.dll',
        'python311.dll',
    ],
    console=False,  # GUI rejim (konsolsiz)
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,

    # Ikonka
    icon='assets/icons/app_icon.ico',

    # Version info
    version='version_info.txt',
)

# COLLECT (onedir rejim uchun)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[
        'vcruntime140.dll',
        'python3.dll',
        'python311.dll',
    ],
    name='school_agent',
)

# ============================================================
# VERSION INFO (version_info.txt)
# ============================================================
# Bu faylni alohida yarating:
#
# VSVersionInfo(
#   ffi=FixedFileInfo(
#     filevers=(1, 0, 0, 0),
#     prodvers=(1, 0, 0, 0),
#     mask=0x3f,
#     flags=0x0,
#     OS=0x40004,
#     fileType=0x1,
#     subtype=0x0,
#   ),
#   kids=[
#     StringFileInfo([
#       StringTable('040904B0', [
#         StringStruct('CompanyName', 'Xorazm viloyati Hokimligi'),
#         StringStruct('FileDescription', 'Maktab Video Monitoring Agent'),
#         StringStruct('FileVersion', '1.0.0'),
#         StringStruct('InternalName', 'SchoolAgent'),
#         StringStruct('LegalCopyright', '© 2024 Xorazm viloyati'),
#         StringStruct('OriginalFilename', 'SchoolAgent.exe'),
#         StringStruct('ProductName', 'Maktab Monitoring Agent'),
#         StringStruct('ProductVersion', '1.0.0'),
#       ])
#     ]),
#     VarFileInfo([VarStruct('Translation', [1033, 1200])])
#   ]
# )
# ============================================================
