"""
Scripts paketi — administrativ skriptlar.

Bu paket production'da kerak bo'lganda lazy import qilinadi
(masalan, web/app.py /api/admin/migrate-pii endpoint).

Skriptlar:
    - migrate_pii.py — Eski plaintext PII → encrypted migration
    - install_service.ps1 + .bat — Windows Service avto-install
    - uninstall_service.ps1 + .bat — Toza o'chirish
    - build_and_sign.ps1 — Production EXE build + code signing
    - verify_exe_deployment.ps1 — VM'da EXE verifikatsiya
"""
