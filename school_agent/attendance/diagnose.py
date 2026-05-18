"""
Diagnostika CLI - jonli tanishni RTSP/jadvalsiz sinash.

Bu vosita davomatning unit-testlar QAMRAMAGAN qismini tekshiradi:
haqiqiy kamera/rasm -> YuNet -> SFace -> sinf galereyasi mosligi
(cosine + chegara). Jadval/DB yozish bu yerda YO'Q - sof tanish
aniqligini va chegarani ko'rish uchun.

Foydalanish:

  # 1) Test o'quvchini rasmdan ro'yxatga olish (vektor yaratish)
  python -m attendance.diagnose enroll \\
      --vectors data/local_vectors.db --code <STUDENT_CODE> --image foto.jpg

  # 2) Webcam (0) yoki video/rasm bilan jonli tanish (sinf bo'yicha)
  python -m attendance.diagnose cam \\
      --school data/school.db --vectors data/local_vectors.db \\
      --cohort <CLASSROOM_ID> --source 0 --consensus 3 --max-seconds 30

  --source: 0/1.. = webcam, *.mp4 = video, *.jpg = bitta rasm
  --show  : oynada ko'rsatish (ixtiyoriy; default - faqat konsol)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import argparse
import sys
import time
from pathlib import Path

import cv2

from attendance.enroll import enroll_image, build_detector, build_recognizer
from attendance.gallery import ClassroomGallery, DEFAULT_COSINE_THRESHOLD
from detection.quality_filter import QualityFilter
from recognition.local_db import LocalDatabase
from school.school_repository import SchoolRepository


def _cmd_enroll(args) -> int:
    db = LocalDatabase(args.vectors)
    det = build_detector()
    rec = build_recognizer()
    ok = enroll_image(args.image, args.code, db, det, rec)
    db.close()
    print("OK" if ok else "XATO")
    return 0 if ok else 1


def _open_source(source: str):
    """source: webcam indeks / video yo'li / rasm yo'li."""
    if source.isdigit():
        # Windows: default MSMF backend sekin/qora kadr berishi mumkin;
        # DSHOW barqaror (pre-flight bilan tasdiqlangan).
        cap = cv2.VideoCapture(int(source), cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(int(source))  # fallback
        return cap, False
    p = Path(source)
    if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
        return p, True  # bitta rasm rejimi
    return cv2.VideoCapture(source), False


def _cmd_cam(args) -> int:
    repo = SchoolRepository(args.school)
    db = LocalDatabase(args.vectors)
    det = build_detector()
    rec = build_recognizer()
    quality = QualityFilter()

    roster = repo.get_classroom_roster(args.cohort)
    codes = [r["student_code"] for r in roster]
    name_by_code = {r["student_code"]: r["full_name"] for r in roster}
    gallery = ClassroomGallery.from_local_db(
        db, codes, threshold=args.threshold
    )
    print(f"Sinf {args.cohort}: roster={len(codes)}, "
          f"galereya={gallery.size} vektor, chegara={args.threshold}")
    if gallery.size == 0:
        print("OGOHLANTIRISH: galereya bo'sh - avval `enroll` qiling")

    src, is_image = _open_source(args.source)
    votes: dict[str, int] = {}
    confirmed: set = set()
    start = time.time()
    frames = 0

    def handle(frame) -> None:
        nonlocal frames
        frames += 1
        faces = det.detect(frame)
        for f in faces:
            q = quality.check(frame, f)
            x, y, w, h = f.bbox
            roi = frame[max(0, y):y + h, max(0, x):x + w]
            if roi.size == 0:
                continue
            tag = "" if q.passed else " [sifat past]"
            try:
                emb = rec.get_embedding(roi)
            except (ValueError, RuntimeError):
                continue
            m = gallery.match(emb)
            if m is None:
                print(f"  yuz: moslik yo'q (chegara {args.threshold}){tag}")
                continue
            code, cos = m
            votes[code] = votes.get(code, 0) + 1
            nm = name_by_code.get(code, "?")
            state = "PRESENT (yoziladi)" if votes[code] >= args.consensus \
                else f"pending {votes[code]}/{args.consensus}"
            if votes[code] >= args.consensus and code not in confirmed:
                confirmed.add(code)
            print(f"  {code} ({nm}) cos={cos:.3f} -> {state}{tag}")

    try:
        if is_image:
            img = cv2.imread(str(src))
            if img is None:
                print(f"Rasm o'qilmadi: {args.source}")
                return 1
            handle(img)
        else:
            if not src.isOpened():
                print(f"Manba ochilmadi: {args.source}")
                return 1
            while time.time() - start < args.max_seconds:
                ok, frame = src.read()
                if not ok or frame is None:
                    break
                handle(frame)
                if args.show:
                    cv2.imshow("diagnose", frame)
                    if cv2.waitKey(1) & 0xFF == 27:  # ESC
                        break
                time.sleep(max(0.0, 1.0 / args.fps))
    except KeyboardInterrupt:
        print("\nTo'xtatildi (Ctrl+C)")
    finally:
        if not is_image:
            src.release()
        if args.show:
            cv2.destroyAllWindows()
        db.close()
        repo.close()

    dur = time.time() - start
    confirmed_txt = ", ".join(sorted(confirmed)) if confirmed else "yo'q"
    print(f"\n--- Xulosa ({frames} kadr, {dur:.1f}s) ---")
    print(f"Tasdiqlangan (>= {args.consensus}): {confirmed_txt}")
    for c, v in sorted(votes.items(), key=lambda kv: -kv[1]):
        print(f"  {c} ({name_by_code.get(c, '?')}): {v} marta")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Davomat diagnostika")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("enroll", help="Rasmdan vektor yaratish")
    e.add_argument("--vectors", default="data/local_vectors.db")
    e.add_argument("--code", required=True, help="student_code")
    e.add_argument("--image", required=True)
    e.set_defaults(func=_cmd_enroll)

    c = sub.add_parser("cam", help="Jonli tanish (webcam/video/rasm)")
    c.add_argument("--school", default="data/school.db")
    c.add_argument("--vectors", default="data/local_vectors.db")
    c.add_argument("--cohort", type=int, required=True,
                   help="sinf (classroom) id - galereya shu bo'yicha")
    c.add_argument("--source", default="0",
                   help="0=webcam, *.mp4=video, *.jpg=rasm")
    c.add_argument("--threshold", type=float,
                   default=DEFAULT_COSINE_THRESHOLD)
    c.add_argument("--consensus", type=int, default=3)
    c.add_argument("--fps", type=float, default=4.0)
    c.add_argument("--max-seconds", type=float, default=30.0,
                   dest="max_seconds")
    c.add_argument("--show", action="store_true")
    c.set_defaults(func=_cmd_cam)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
