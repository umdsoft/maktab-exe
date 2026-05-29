"""
PII migration — eski plaintext records'ni encrypted holatga o'tkazish.

v2.2 dan boshlab `phone` va `birth_date` maydonlari shifrlangan saqlanadi.
Eski v1.0 dan kelgan plaintext records hozir ham o'qiladi (backward compat),
lekin ular **shifrlanmasdan qoladi**. Bu skript ularni migrate qiladi.

Foydalanish:
    # Dry run (faqat hisob)
    python -m scripts.migrate_pii --dry-run

    # Real migration
    python -m scripts.migrate_pii

    # Yo'l ko'rsatish
    python -m scripts.migrate_pii --db data/school.db
"""

import argparse
import os
import sys
from pathlib import Path

# Loyiha yo'lini qo'shish
sys.path.insert(0, str(Path(__file__).parent.parent))

from school.school_repository import SchoolRepository
from utils.logger import get_logger, setup_logger


def migrate_pii(db_path: str, dry_run: bool = False) -> dict:
    """
    Plaintext PII records'ni encrypted holatga o'tkazish.

    Strategiya:
        1. students + teachers tablelarni o'qish
        2. Har row uchun phone+birth_date Fernet prefix bilan boshlanmasa,
           ya'ni plaintext bo'lsa — encrypt qilib UPDATE qilish
        3. Mavjud encrypted records'ga tegmaslik

    Args:
        db_path: school.db yo'li
        dry_run: True bo'lsa, faqat hisob (UPDATE yo'q)

    Returns:
        dict: {students_total, students_migrated, teachers_total, teachers_migrated}
    """
    logger = get_logger(__name__)
    repo = SchoolRepository(db_path)
    fernet_prefix = repo._FERNET_PREFIX  # b"gAAAA"

    stats = {
        "students_total": 0,
        "students_migrated": 0,
        "teachers_total": 0,
        "teachers_migrated": 0,
        "errors": [],
    }

    def _needs_migration(value: str) -> bool:
        if not value:
            return False
        return not value.encode("ascii", errors="ignore").startswith(fernet_prefix)

    # === Students ===
    rows = repo.fetch_all("SELECT id, phone, birth_date FROM students")
    stats["students_total"] = len(rows)
    for row in rows:
        sid = row["id"]
        phone = row["phone"] or ""
        bday = row["birth_date"] or ""

        updates = {}
        if _needs_migration(phone):
            updates["phone"] = repo._encrypt_pii(phone)
        if _needs_migration(bday):
            updates["birth_date"] = repo._encrypt_pii(bday)

        if updates:
            if dry_run:
                logger.info("  [DRY] student %d: migrate %s", sid, list(updates.keys()))
            else:
                try:
                    repo.update("students", updates, "id = ?", (sid,))
                    logger.info("  student %d migrated: %s", sid, list(updates.keys()))
                except Exception as e:
                    stats["errors"].append(f"student {sid}: {e}")
                    logger.error("  student %d xato: %s", sid, e)
            stats["students_migrated"] += 1

    # === Teachers ===
    rows = repo.fetch_all("SELECT id, phone, birth_date FROM teachers")
    stats["teachers_total"] = len(rows)
    for row in rows:
        tid = row["id"]
        phone = row["phone"] or ""
        bday = row["birth_date"] or ""

        updates = {}
        if _needs_migration(phone):
            updates["phone"] = repo._encrypt_pii(phone)
        if _needs_migration(bday):
            updates["birth_date"] = repo._encrypt_pii(bday)

        if updates:
            if dry_run:
                logger.info("  [DRY] teacher %d: migrate %s", tid, list(updates.keys()))
            else:
                try:
                    repo.update("teachers", updates, "id = ?", (tid,))
                    logger.info("  teacher %d migrated: %s", tid, list(updates.keys()))
                except Exception as e:
                    stats["errors"].append(f"teacher {tid}: {e}")
                    logger.error("  teacher %d xato: %s", tid, e)
            stats["teachers_migrated"] += 1

    repo.close()
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="PII migration tool (plaintext → encrypted)")
    parser.add_argument(
        "--db",
        default=str(Path(__file__).parent.parent / "data" / "school.db"),
        help="school.db yo'li"
    )
    parser.add_argument("--dry-run", action="store_true", help="Faqat hisob (UPDATE yo'q)")
    args = parser.parse_args()

    setup_logger(debug=True)

    if not os.path.exists(args.db):
        print(f"XATO: DB topilmadi: {args.db}", file=sys.stderr)
        return 1

    print(f"PII migration: {args.db}")
    print(f"Rejim: {'DRY-RUN' if args.dry_run else 'REAL'}")
    print("=" * 60)

    stats = migrate_pii(args.db, dry_run=args.dry_run)

    print("=" * 60)
    print(f"Students: {stats['students_migrated']}/{stats['students_total']} migrated")
    print(f"Teachers: {stats['teachers_migrated']}/{stats['teachers_total']} migrated")
    if stats["errors"]:
        print(f"Xatolar: {len(stats['errors'])}")
        for e in stats["errors"][:10]:
            print(f"  - {e}")
    print()

    if args.dry_run:
        print("DRY-RUN tugadi. Real migration uchun --dry-run flag siz ishga tushiring.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
