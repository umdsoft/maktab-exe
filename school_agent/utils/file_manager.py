"""
Fayl operatsiyalari menejeri - DRY tamoyili.

Bu modul barcha fayl operatsiyalarini markazlashtiradi:
- Xavfsiz o'qish/yozish
- Papka yaratish
- JSON operatsiyalari
- Fayllarni shifrlash

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 2.0.0
"""

import json
import shutil
from pathlib import Path
from typing import Optional, Union, Any, BinaryIO, TextIO
from dataclasses import dataclass

from utils.logger import get_logger
from utils.decorators import safe_operation, OperationResult


@dataclass
class FileInfo:
    """Fayl ma'lumotlari."""
    path: Path
    size_bytes: int
    exists: bool
    is_file: bool
    is_dir: bool


class FileManager:
    """
    Fayl operatsiyalari menejeri.

    Barcha fayl I/O operatsiyalarini markazlashtiradi va
    xatoliklarni bir xil tarzda boshqaradi.

    Example:
        fm = FileManager()

        # Xavfsiz o'qish
        result = fm.read_bytes("config.bin")
        if result:
            data = result.value

        # Xavfsiz yozish
        fm.write_bytes("output.bin", data)

        # JSON operatsiyalari
        config = fm.read_json("config.json")
        fm.write_json("config.json", config)
    """

    def __init__(self):
        self.logger = get_logger(__name__)

    def ensure_dir(self, path: Union[str, Path]) -> bool:
        """
        Papka mavjud bo'lishini ta'minlash.

        Args:
            path: Papka yo'li

        Returns:
            bool: Muvaffaqiyatli yaratildi/mavjud
        """
        try:
            path = Path(path)
            path.mkdir(parents=True, exist_ok=True)
            return True
        except Exception as e:
            self.logger.error(f"Papka yaratishda xato: {e}")
            return False

    def ensure_parent_dir(self, file_path: Union[str, Path]) -> bool:
        """
        Fayl uchun ota papkani yaratish.

        Args:
            file_path: Fayl yo'li

        Returns:
            bool: Muvaffaqiyatli
        """
        path = Path(file_path)
        return self.ensure_dir(path.parent)

    def read_bytes(self, path: Union[str, Path]) -> OperationResult:
        """
        Faylni binary rejimda o'qish.

        Args:
            path: Fayl yo'li

        Returns:
            OperationResult: bytes yoki xatolik
        """
        try:
            path = Path(path)
            if not path.exists():
                return OperationResult.fail(f"Fayl topilmadi: {path}")

            with open(path, 'rb') as f:
                data = f.read()

            return OperationResult.ok(data)

        except Exception as e:
            return OperationResult.fail(f"O'qishda xato: {e}")

    def write_bytes(
        self,
        path: Union[str, Path],
        data: bytes,
        ensure_parent: bool = True
    ) -> OperationResult:
        """
        Faylga binary rejimda yozish.

        Args:
            path: Fayl yo'li
            data: Yoziladigan ma'lumot
            ensure_parent: Ota papkani yaratish

        Returns:
            OperationResult: Muvaffaqiyat yoki xatolik
        """
        try:
            path = Path(path)

            if ensure_parent:
                self.ensure_parent_dir(path)

            with open(path, 'wb') as f:
                f.write(data)

            return OperationResult.ok(True)

        except Exception as e:
            return OperationResult.fail(f"Yozishda xato: {e}")

    def read_text(
        self,
        path: Union[str, Path],
        encoding: str = 'utf-8'
    ) -> OperationResult:
        """
        Faylni text rejimda o'qish.

        Args:
            path: Fayl yo'li
            encoding: Kodlash

        Returns:
            OperationResult: str yoki xatolik
        """
        try:
            path = Path(path)
            if not path.exists():
                return OperationResult.fail(f"Fayl topilmadi: {path}")

            with open(path, 'r', encoding=encoding) as f:
                text = f.read()

            return OperationResult.ok(text)

        except Exception as e:
            return OperationResult.fail(f"O'qishda xato: {e}")

    def write_text(
        self,
        path: Union[str, Path],
        text: str,
        encoding: str = 'utf-8',
        ensure_parent: bool = True
    ) -> OperationResult:
        """
        Faylga text rejimda yozish.

        Args:
            path: Fayl yo'li
            text: Yoziladigan matn
            encoding: Kodlash
            ensure_parent: Ota papkani yaratish

        Returns:
            OperationResult: Muvaffaqiyat yoki xatolik
        """
        try:
            path = Path(path)

            if ensure_parent:
                self.ensure_parent_dir(path)

            with open(path, 'w', encoding=encoding) as f:
                f.write(text)

            return OperationResult.ok(True)

        except Exception as e:
            return OperationResult.fail(f"Yozishda xato: {e}")

    def read_json(
        self,
        path: Union[str, Path],
        default: Any = None
    ) -> OperationResult:
        """
        JSON faylni o'qish.

        Args:
            path: Fayl yo'li
            default: Xatolikda qaytariladigan qiymat

        Returns:
            OperationResult: dict/list yoki xatolik
        """
        result = self.read_text(path)
        if not result:
            return OperationResult.fail(result.error)

        try:
            data = json.loads(result.value)
            return OperationResult.ok(data)
        except json.JSONDecodeError as e:
            return OperationResult.fail(f"JSON xatosi: {e}")

    def write_json(
        self,
        path: Union[str, Path],
        data: Any,
        indent: int = 2,
        ensure_ascii: bool = False
    ) -> OperationResult:
        """
        JSON faylga yozish.

        Args:
            path: Fayl yo'li
            data: Yoziladigan ma'lumot
            indent: Indentatsiya
            ensure_ascii: ASCII formatda

        Returns:
            OperationResult: Muvaffaqiyat yoki xatolik
        """
        try:
            json_str = json.dumps(data, indent=indent, ensure_ascii=ensure_ascii)
            return self.write_text(path, json_str)
        except (TypeError, ValueError) as e:
            return OperationResult.fail(f"JSON serializatsiya xatosi: {e}")

    def copy_file(
        self,
        src: Union[str, Path],
        dst: Union[str, Path],
        preserve_metadata: bool = True
    ) -> OperationResult:
        """
        Faylni nusxalash.

        Args:
            src: Manba fayl
            dst: Maqsad fayl
            preserve_metadata: Metadatani saqlash

        Returns:
            OperationResult: Muvaffaqiyat yoki xatolik
        """
        try:
            src = Path(src)
            dst = Path(dst)

            if not src.exists():
                return OperationResult.fail(f"Manba topilmadi: {src}")

            self.ensure_parent_dir(dst)

            if preserve_metadata:
                shutil.copy2(src, dst)
            else:
                shutil.copy(src, dst)

            return OperationResult.ok(True)

        except Exception as e:
            return OperationResult.fail(f"Nusxalashda xato: {e}")

    def copy_tree(
        self,
        src: Union[str, Path],
        dst: Union[str, Path]
    ) -> OperationResult:
        """
        Papkani rekursiv nusxalash.

        Args:
            src: Manba papka
            dst: Maqsad papka

        Returns:
            OperationResult: Muvaffaqiyat yoki xatolik
        """
        try:
            src = Path(src)
            dst = Path(dst)

            if not src.exists():
                return OperationResult.fail(f"Manba topilmadi: {src}")

            if dst.exists():
                shutil.rmtree(dst)

            shutil.copytree(src, dst)
            return OperationResult.ok(True)

        except Exception as e:
            return OperationResult.fail(f"Papka nusxalashda xato: {e}")

    def delete_file(self, path: Union[str, Path]) -> OperationResult:
        """
        Faylni o'chirish.

        Args:
            path: Fayl yo'li

        Returns:
            OperationResult: Muvaffaqiyat yoki xatolik
        """
        try:
            path = Path(path)
            if path.exists():
                path.unlink()
            return OperationResult.ok(True)

        except Exception as e:
            return OperationResult.fail(f"O'chirishda xato: {e}")

    def delete_tree(self, path: Union[str, Path]) -> OperationResult:
        """
        Papkani rekursiv o'chirish.

        Args:
            path: Papka yo'li

        Returns:
            OperationResult: Muvaffaqiyat yoki xatolik
        """
        try:
            path = Path(path)
            if path.exists():
                shutil.rmtree(path)
            return OperationResult.ok(True)

        except Exception as e:
            return OperationResult.fail(f"Papka o'chirishda xato: {e}")

    def get_info(self, path: Union[str, Path]) -> FileInfo:
        """
        Fayl ma'lumotlarini olish.

        Args:
            path: Fayl yo'li

        Returns:
            FileInfo: Fayl haqida ma'lumot
        """
        path = Path(path)
        exists = path.exists()

        return FileInfo(
            path=path,
            size_bytes=path.stat().st_size if exists and path.is_file() else 0,
            exists=exists,
            is_file=path.is_file() if exists else False,
            is_dir=path.is_dir() if exists else False
        )

    def get_size_mb(self, path: Union[str, Path]) -> float:
        """
        Fayl hajmini MB da olish.

        Args:
            path: Fayl yo'li

        Returns:
            float: Hajm (MB)
        """
        info = self.get_info(path)
        return info.size_bytes / (1024 * 1024) if info.exists else 0.0


# Global instance
_file_manager: Optional[FileManager] = None


def get_file_manager() -> FileManager:
    """Global FileManager instansiyasini olish."""
    global _file_manager
    if _file_manager is None:
        _file_manager = FileManager()
    return _file_manager
