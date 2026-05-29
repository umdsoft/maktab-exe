"""
Kriptografiya moduli - shifrlash va kalit boshqaruvi.

Bu modul quyidagi vazifalarni bajaradi:
- AES-256 (Fernet) shifrlash/deshifrlash
- Windows DPAPI orqali kalit himoyalash
- Xavfsiz kalit generatsiyasi
- Config va baza shifrlash

Xavfsizlik:
- AES-256 shifrlash (Fernet = AES-128-CBC + HMAC-SHA256)
- Kalit Windows DPAPI bilan himoyalangan (mashinaga bog'langan)
- Kalit faylga yozilmaydi

DPAPI (Data Protection API):
- Windows o'zining kalitini ishlatadi
- Faqat shu foydalanuvchi/mashina ochishi mumkin
- Admin ham boshqa foydalanuvchi kalitini ololmaydi

Example:
    crypto = CryptoManager()

    # Shifrlash
    encrypted = crypto.encrypt(b"secret data")

    # Deshifrlash
    decrypted = crypto.decrypt(encrypted)

    # Config uchun
    crypto.encrypt_file("config.json", "config.enc")
    crypto.decrypt_file("config.enc", "config.json")

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import base64
import os
from pathlib import Path

# Windows DPAPI
import win32crypt

# Fernet (AES-256)
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from utils.logger import get_logger


class CryptoManager:
    """
    Shifrlash menejeri - AES-256 + DPAPI.

    Config va baza fayllarini shifrlash uchun ishlatiladi.
    Kalit Windows DPAPI orqali himoyalanadi (CurrentUser scope).

    Attributes:
        _fernet: Fernet shifrlash obyekti
        _key_file: DPAPI himoyalangan kalit fayli

    Kalit boshqaruvi:
        1. Kalit fayl mavjudmi? -> DPAPI bilan ochish
        2. Mavjud emas -> yangi kalit yaratish, DPAPI bilan saqlash

    Xavfsizlik:
        - PBKDF2 iteratsiya: 600 000 (NIST 2024 standarti)
        - DPAPI scope: foydalanuvchiga bog'langan (CRYPTPROTECT_UI_FORBIDDEN)
        - Boshqa foydalanuvchi/admin shu kalitni ololmaydi

    Example:
        crypto = CryptoManager()

        # Ma'lumot shifrlash
        encrypted = crypto.encrypt(b"secret")
        original = crypto.decrypt(encrypted)

        # JSON shifrlash
        crypto.encrypt_json(data, "config.enc")
        data = crypto.decrypt_json("config.enc")
    """

    # Kalit fayli nomi
    KEY_FILE = "agent.key"
    KEYRING_FILE = "agent.keyring.json"  # F.C29: kalit rotatsiyasi tarixi

    # PBKDF2 iteratsiya soni (NIST SP 800-132 2024-yil tavsiyasi: 600 000+).
    # Eski qiymat 100 000 — GPU bilan tez crack qilinardi.
    PBKDF2_ITERATIONS = 600_000

    # DPAPI flag — foydalanuvchi prompt YO'Q (background service).
    # Scope = CurrentUser (default), boshqa user ko'rmaydi.
    _CRYPTPROTECT_UI_FORBIDDEN = 0x1

    def __init__(self, key_path: Path | None = None):
        """
        Shifrlash menejerini yaratish.

        Args:
            key_path: Kalit fayli yo'li (None = default)
        """
        self._key_path = key_path or Path(__file__).parent.parent / "data" / self.KEY_FILE
        self._keyring_path = self._key_path.parent / self.KEYRING_FILE
        self._fernet: Fernet | None = None
        # F.C29: Key rotation — eski kalit'lar bilan decrypt qila olish uchun
        # MultiFernet ishlatamiz (avtomatik fallback)
        self._multi_fernet = None
        self.logger = get_logger(__name__)

        self._initialize_key()
        self._load_keyring()

    def _load_keyring(self) -> None:
        """
        Eski kalit'larni yuklash (rotatsiyadan keyin eski data decrypt
        qilish uchun). MultiFernet yangi kalit bilan encrypt qiladi,
        decrypt har bir kalit bilan urinadi.
        """
        from cryptography.fernet import MultiFernet
        keys = [self._fernet]
        if self._keyring_path.exists():
            try:
                import json as _j
                with open(self._keyring_path, encoding="utf-8") as f:
                    keyring_data = _j.load(f)
                # Eski kalit'lar (DPAPI shifrlangan list)
                old_keys_encrypted = keyring_data.get("old_keys", [])
                for enc_key_hex in old_keys_encrypted:
                    try:
                        import base64
                        enc_key = base64.b64decode(enc_key_hex)
                        _, key_bytes = win32crypt.CryptUnprotectData(
                            enc_key, None, None, None,
                            self._CRYPTPROTECT_UI_FORBIDDEN
                        )
                        keys.append(Fernet(key_bytes))
                    except Exception as e:
                        self.logger.warning("Eski kalit yuklab bo'lmadi: %s", e)
            except Exception as e:
                self.logger.warning("Keyring yuklab bo'lmadi: %s", e)
        # MultiFernet — encrypt yangi kalit bilan, decrypt har birini sinab
        self._multi_fernet = MultiFernet(keys)

    def rotate_key(self) -> bool:
        """
        Yangi kalit yaratish — eski kalit keyring'ga ko'chiriladi.

        Yangi data yangi kalit bilan shifrlanadi; eski data ham
        MultiFernet orqali decrypt qilinadi. Bu DPAPI single-key
        riskini kamaytiradi (Windows reset bo'lsa, eski kalit
        yo'qoladi — backup'ni majburiy qiladi).

        Returns:
            bool: Muvaffaqiyatli
        """
        try:
            import base64
            import json as _j

            # Eski kalit'ni keyring'ga
            old_key_bytes = self._load_key_with_dpapi()
            old_key_encrypted = win32crypt.CryptProtectData(
                old_key_bytes, "SchoolAgentKey_old", None, None, None,
                self._CRYPTPROTECT_UI_FORBIDDEN
            )

            keyring_data: dict = {"old_keys": []}
            if self._keyring_path.exists():
                with open(self._keyring_path, encoding="utf-8") as f:
                    keyring_data = _j.load(f)

            keyring_data.setdefault("old_keys", []).insert(
                0, base64.b64encode(old_key_encrypted).decode()
            )
            # Maks 5 ta eski kalit (eskirgan data nadiyatda 5 rotatsiyadan
            # so'ng tabiiy ravishda re-encrypt bo'ladi)
            keyring_data["old_keys"] = keyring_data["old_keys"][:5]
            keyring_data["rotated_at"] = self._now_iso()

            # Yangi kalit
            new_key = self._generate_key()
            self._save_key_with_dpapi(new_key)
            self._fernet = Fernet(new_key)

            # Keyring saqlash
            with open(self._keyring_path, "w", encoding="utf-8") as f:
                _j.dump(keyring_data, f, indent=2)
            try:
                import stat
                import os
                os.chmod(self._keyring_path, stat.S_IRUSR | stat.S_IWUSR)
            except Exception:
                pass

            # MultiFernet ni yangilash
            self._load_keyring()
            self.logger.info("Kalit rotatsiya qilindi (yangi versiya)")
            return True
        except Exception as e:
            self.logger.error("Kalit rotatsiya xatosi: %s", e)
            return False

    @staticmethod
    def _now_iso() -> str:
        from datetime import UTC, datetime
        return datetime.now(UTC).isoformat()

    def _initialize_key(self) -> None:
        """Kalit yuklash yoki yaratish."""
        try:
            # Papka yaratish
            self._key_path.parent.mkdir(parents=True, exist_ok=True)

            if self._key_path.exists():
                # Mavjud kalitni yuklash
                key = self._load_key_with_dpapi()
                self.logger.debug("Shifrlash kaliti yuklandi")
            else:
                # Yangi kalit yaratish va saqlash
                key = self._generate_key()
                self._save_key_with_dpapi(key)
                self.logger.info("Yangi shifrlash kaliti yaratildi")

            # Fernet yaratish
            self._fernet = Fernet(key)

        except Exception as e:
            self.logger.error(f"Kalit inicializatsiya xatosi: {e}")
            raise RuntimeError(f"Shifrlash kaliti yaratilmadi: {e}")

    def _generate_key(self) -> bytes:
        """
        Yangi shifrlash kalitini yaratish.

        Returns:
            bytes: 32 baytli Fernet kalit (base64 encoded)
        """
        return Fernet.generate_key()

    def _save_key_with_dpapi(self, key: bytes) -> None:
        """
        Kalitni DPAPI bilan himoyalab saqlash.

        Args:
            key: Shifrlash kaliti
        """
        try:
            # DPAPI bilan shifrlash — foydalanuvchiga bog'langan (CurrentUser scope).
            # CRYPTPROTECT_UI_FORBIDDEN: prompt yo'q (Windows Service uchun zarur).
            encrypted_key = win32crypt.CryptProtectData(
                key,
                "SchoolAgentKey",
                None,
                None,
                None,
                self._CRYPTPROTECT_UI_FORBIDDEN
            )

            # Faylga saqlash
            with open(self._key_path, 'wb') as f:
                f.write(encrypted_key)

            # Faqat egasi o'qiy oladi (Windows ACL standartiga ko'ra)
            try:
                # Faylni egasiga oid ACL bilan cheklash
                import stat
                os.chmod(self._key_path, stat.S_IRUSR | stat.S_IWUSR)
            except Exception:
                pass  # Windows da ACL boshqacha, lekin DPAPI o'zi himoya qiladi

        except Exception as e:
            self.logger.error(f"Kalit saqlash xatosi: {e}")
            raise

    def _load_key_with_dpapi(self) -> bytes:
        """
        DPAPI himoyalangan kalitni yuklash.

        Returns:
            bytes: Shifrlash kaliti
        """
        try:
            # Fayldan o'qish
            with open(self._key_path, 'rb') as f:
                encrypted_key = f.read()

            # DPAPI bilan ochish (CurrentUser scope, UI yo'q)
            _, key = win32crypt.CryptUnprotectData(
                encrypted_key,
                None,
                None,
                None,
                self._CRYPTPROTECT_UI_FORBIDDEN
            )

            return key

        except Exception as e:
            self.logger.error(f"Kalit yuklash xatosi: {e}")
            raise

    def encrypt(self, data: bytes) -> bytes:
        """
        Ma'lumotni shifrlash.

        Args:
            data: Asl ma'lumot (bytes)

        Returns:
            bytes: Shifrlangan ma'lumot
        """
        if self._fernet is None:
            raise RuntimeError("Shifrlash kaliti yuklanmagan")

        return self._fernet.encrypt(data)

    def decrypt(self, encrypted_data: bytes) -> bytes:
        """
        Shifrlangan ma'lumotni ochish.

        F.C29: MultiFernet ishlatadi — yangi kalit failsa, eski
        kalit'lar bilan sinaydi (kalit rotatsiyasidan keyin eski data
        ham ishlaydi).

        Args:
            encrypted_data: Shifrlangan ma'lumot

        Returns:
            bytes: Asl ma'lumot
        """
        if self._fernet is None:
            raise RuntimeError("Shifrlash kaliti yuklanmagan")

        # MultiFernet bor bo'lsa (eski kalit'lar bilan ham decrypt sinaydi)
        if self._multi_fernet is not None:
            return self._multi_fernet.decrypt(encrypted_data)
        return self._fernet.decrypt(encrypted_data)

    def encrypt_string(self, text: str) -> str:
        """
        Matn shifrlash (base64 natija).

        Args:
            text: Asl matn

        Returns:
            str: Base64 shifrlangan matn
        """
        encrypted = self.encrypt(text.encode('utf-8'))
        return base64.b64encode(encrypted).decode('ascii')

    def decrypt_string(self, encrypted_text: str) -> str:
        """
        Shifrlangan matnni ochish.

        Args:
            encrypted_text: Base64 shifrlangan matn

        Returns:
            str: Asl matn
        """
        encrypted = base64.b64decode(encrypted_text)
        decrypted = self.decrypt(encrypted)
        return decrypted.decode('utf-8')

    def encrypt_file(self, input_path: str | Path, output_path: str | Path) -> bool:
        """
        Faylni shifrlash.

        Args:
            input_path: Asl fayl yo'li
            output_path: Shifrlangan fayl yo'li

        Returns:
            bool: Muvaffaqiyatli shifrlandi
        """
        try:
            input_path = Path(input_path)
            output_path = Path(output_path)

            # Faylni o'qish
            with open(input_path, 'rb') as f:
                data = f.read()

            # Shifrlash
            encrypted = self.encrypt(data)

            # Yozish
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with open(output_path, 'wb') as f:
                f.write(encrypted)

            return True

        except Exception as e:
            self.logger.error(f"Fayl shifrlash xatosi: {e}")
            return False

    def decrypt_file(self, input_path: str | Path, output_path: str | Path) -> bool:
        """
        Shifrlangan faylni ochish.

        Args:
            input_path: Shifrlangan fayl yo'li
            output_path: Ochilgan fayl yo'li

        Returns:
            bool: Muvaffaqiyatli ochildi
        """
        try:
            input_path = Path(input_path)
            output_path = Path(output_path)

            # Shifrlangan faylni o'qish
            with open(input_path, 'rb') as f:
                encrypted = f.read()

            # Deshifrlash
            data = self.decrypt(encrypted)

            # Yozish
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with open(output_path, 'wb') as f:
                f.write(data)

            return True

        except Exception as e:
            self.logger.error(f"Fayl deshifrlash xatosi: {e}")
            return False

    def encrypt_json(self, data: dict, output_path: str | Path) -> bool:
        """
        JSON ma'lumotni shifrlangan faylga saqlash.

        Args:
            data: JSON ma'lumot (dict)
            output_path: Chiqish fayli yo'li

        Returns:
            bool: Muvaffaqiyatli saqlandi
        """
        import json

        try:
            output_path = Path(output_path)

            # JSON ga aylantirish
            json_data = json.dumps(data, ensure_ascii=False, indent=2)

            # Shifrlash
            encrypted = self.encrypt(json_data.encode('utf-8'))

            # Yozish
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with open(output_path, 'wb') as f:
                f.write(encrypted)

            return True

        except Exception as e:
            self.logger.error(f"JSON shifrlash xatosi: {e}")
            return False

    def decrypt_json(self, input_path: str | Path) -> dict | None:
        """
        Shifrlangan fayldan JSON o'qish.

        Args:
            input_path: Shifrlangan fayl yo'li

        Returns:
            dict yoki None: JSON ma'lumot
        """
        import json

        try:
            input_path = Path(input_path)

            # Shifrlangan faylni o'qish
            with open(input_path, 'rb') as f:
                encrypted = f.read()

            # Deshifrlash
            json_data = self.decrypt(encrypted).decode('utf-8')

            # JSON ga aylantirish
            return json.loads(json_data)

        except Exception as e:
            self.logger.error(f"JSON deshifrlash xatosi: {e}")
            return None

    def hash_password(self, password: str, salt: bytes | None = None) -> tuple:
        """
        Parolni xesh qilish (PBKDF2).

        Args:
            password: Asl parol
            salt: Tuz (None = yangi generatsiya)

        Returns:
            tuple: (hash_bytes, salt_bytes)
        """
        if salt is None:
            salt = os.urandom(16)

        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=self.PBKDF2_ITERATIONS,
        )

        hash_bytes = kdf.derive(password.encode('utf-8'))
        return (hash_bytes, salt)

    def verify_password(self, password: str, hash_bytes: bytes, salt: bytes) -> bool:
        """
        Parolni tekshirish.

        Args:
            password: Tekshiriladigan parol
            hash_bytes: Saqlangan hash
            salt: Saqlangan tuz

        Returns:
            bool: Parol to'g'ri
        """
        try:
            kdf = PBKDF2HMAC(
                algorithm=hashes.SHA256(),
                length=32,
                salt=salt,
                iterations=self.PBKDF2_ITERATIONS,
            )

            kdf.verify(password.encode('utf-8'), hash_bytes)
            return True

        except Exception:
            return False
