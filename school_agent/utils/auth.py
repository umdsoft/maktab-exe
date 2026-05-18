"""
Admin autentifikatsiya - markazlashtirilgan parol boshqaruvi.

Avval bu parol uch joyda hardcode qilingan edi ("admin123"):
settings_dialog.py, tray_app.py, run_gui.py. Bu modul uni bitta
joyga yig'adi va xavfsizlikni yaxshilaydi:

- Parol environment variable `AGENT_ADMIN_PASSWORD` dan o'qiladi
- O'rnatilmagan bo'lsa - fallback standart + bir martalik OGOHLANTIRISH
- Taqqoslash CONSTANT-TIME (`hmac.compare_digest`) - timing attack himoyasi

Ishlab chiqarishda:
    Windows> setx AGENT_ADMIN_PASSWORD "kuchli-parol"

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import hmac
import os
from typing import Optional

from utils.logger import get_logger

_ENV_VAR = "AGENT_ADMIN_PASSWORD"

# Faqat fallback - manba kodida maxfiy parol SAQLANMAYDI degani emas,
# lekin endi bitta joyda va env var bilan almashtirilishi kutiladi.
_DEFAULT_ADMIN_PASSWORD = "admin123"

_warned = False


def get_admin_password() -> str:
    """
    Joriy admin parolni qaytaradi.

    Avval `AGENT_ADMIN_PASSWORD` env var, bo'lmasa fallback standart
    (bir marta ogohlantirish bilan).

    Returns:
        str: Admin parol
    """
    global _warned

    pw = os.environ.get(_ENV_VAR, "").strip()
    if pw:
        return pw

    if not _warned:
        get_logger(__name__).warning(
            "%s o'rnatilmagan - xavfsiz bo'lmagan standart admin parol "
            "ishlatilmoqda. Ishlab chiqarishda environment variable o'rnating.",
            _ENV_VAR,
        )
        _warned = True
    return _DEFAULT_ADMIN_PASSWORD


def verify_admin_password(
    candidate: Optional[str],
    expected: Optional[str] = None,
) -> bool:
    """
    Kiritilgan parolni constant-time tekshiradi.

    Args:
        candidate: Foydalanuvchi kiritgan parol (None - bekor qilingan)
        expected: Kutilgan parol (None - get_admin_password() dan olinadi)

    Returns:
        bool: Parol to'g'ri
    """
    if candidate is None:
        return False
    if expected is None:
        expected = get_admin_password()
    # hmac.compare_digest - timing-safe taqqoslash.
    # MUHIM: str variant non-ASCII (kirill, o'/g' apostrof) da
    # TypeError beradi -> har doim UTF-8 bytes bilan solishtiramiz.
    return hmac.compare_digest(
        str(candidate).encode("utf-8"),
        str(expected).encode("utf-8"),
    )
