"""
AttendanceEngine - jadval darvozasi + temporal konsensus + yozish.

Mantiq (eng kuchli + kam resurs):
    1. JADVAL DARVOZASI: faqat dars oynasida ishlaydi
       (repo.get_recording_windows + joriy vaqt). Dars yo'q -> e'tibor
       bermaydi. Bu 24/7 emas - CPU ~70%+ tejaladi.
    2. SINF GALEREYASI: faqat o'sha sinf o'quvchilari bilan
       solishtirish (gallery.py) - aniqlik + tezlik.
    3. TEMPORAL KONSENSUS: bitta kadr = present EMAS. O'quvchi
       >= consensus_frames alohida kuzatishda tanilsagina present
       belgilanadi -> noto'g'ri pozitivlar yo'qoladi.
    4. COOLDOWN: present bo'lgach shu darsда qayta hisoblanmaydi.
    5. YOZISH: school.db set_attendance(student_id,'present',bugun).

Engine FAQAT embedding bilan ishlaydi (cv2/model dan mustaqil) -
shuning uchun sof unit-test qilinadi. Detection/crop/SFace runner da.

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

from typing import Optional, Dict, List, Any
from dataclasses import dataclass, field
from datetime import datetime, date

import numpy as np

import threading

from attendance.gallery import ClassroomGallery, DEFAULT_COSINE_THRESHOLD
from utils.logger import get_logger

ATTENDANCE_PRESENT = "present"


@dataclass
class AttendanceConfig:
    """
    Davomat sozlamalari.

    Attributes:
        cosine_threshold: SFace xom kosinus chegarasi (>= -> moslik)
        consensus_frames: present uchun kerakli alohida kuzatish soni
        gallery_ttl_sec: sinf galereyasi keshini yangilash davri
        lesson_margin_min: dars oynasini oldi/keyin kengaytirish (daq)
        min_face_px: minimal yuz o'lchami (sifat darvozasi)
        max_blur: minimal Laplacian variance (112x112 kanonik;
            real kalibratsiya bo'yicha 30.0 - past=ko'p recall)
        max_yaw_deg: maksimal bosh burilish (sifat darvozasi)
        min_brightness: yuz ROI o'rtacha yorqinligi MIN (0-255)
        max_brightness: yuz ROI o'rtacha yorqinligi MAX (0-255)
    """
    cosine_threshold: float = DEFAULT_COSINE_THRESHOLD
    consensus_frames: int = 3
    gallery_ttl_sec: int = 300
    lesson_margin_min: int = 0
    # Sifat darvozasi (deploy bo'yicha sozlanadi - real kamera
    # footage'da kalibrlash mumkin)
    min_face_px: int = 80
    max_blur: float = 30.0
    max_yaw_deg: float = 35.0
    # Yorug'lik darvozasi (TZ 40-220, lekin webcam/sharoitga qarab
    # juda tor bo'lishi mumkin -> sozlanadi, kengroq default)
    min_brightness: int = 25
    max_brightness: int = 240


@dataclass
class _RoomState:
    """Bitta XONA uchun joriy dars sessiyasi holati."""
    cohort_id: Optional[int] = None                              # hozir shu xonadagi guruh
    gallery: Optional[ClassroomGallery] = None
    code_to_sid: Dict[str, int] = field(default_factory=dict)
    built_at: float = 0.0
    votes: Dict[str, List[float]] = field(default_factory=dict)  # code -> ts'lar
    marked: set = field(default_factory=set)                     # present code'lar


class AttendanceEngine:
    """
    Kamera orqali avtomatik davomat dvigateli.

    Args:
        repo: SchoolRepository (jadval + roster + set_attendance)
        local_db: LocalDatabase (SFace vektorlari)
        config: AttendanceConfig (None -> default)
    """

    def __init__(self, repo, local_db, config: Optional[AttendanceConfig] = None):
        self.repo = repo
        self.local_db = local_db
        self.config = config or AttendanceConfig()
        self.logger = get_logger(__name__)

        self._day = date.today().isoformat()
        # Bugun bayrammi - kun bo'yicha bir marta tekshirib keshlanadi
        # (current_lesson juda tez-tez chaqiriladi -> har safar SQL emas)
        try:
            self._holiday = bool(self.repo.is_holiday(self._day))
        except Exception:  # noqa: BLE001
            self._holiday = False
        self._state: Dict[int, _RoomState] = {}
        # Runner har kamera uchun alohida thread ishlatadi va bitta
        # engine'ni baham ko'radi (bir xonada bir nechta kamera ham
        # bo'lishi mumkin) -> umumiy holat (_state/votes/marked) RLock
        # bilan himoyalanadi. Reentrant: observe ichidan _get_state.
        self._lock = threading.RLock()

    # ----------------------------------------------------------------
    # Jadval darvozasi (XONA-asosli)
    # ----------------------------------------------------------------

    def current_lesson(
        self,
        room_id: int,
        now: Optional[datetime] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Shu FIZIK xonada hozir qaysi guruh dars qilayotganini hal qiladi.

        Kamera xonaga bog'langan, lekin xonada turli vaqtda turli
        guruhlar bo'ladi (Informatika/sport xonalari ulashilgan).
        get_active_lessons_in_room effektiv xona = COALESCE(room_id,
        classroom_id) bo'yicha qaytaradi.

        Qaror: har xona-slotda BITTA guruh (union shart emas). Agar
        bir nechta chiqsa - eng erta boshlangani (ogohlantirish bilan).

        Returns:
            dars dict {lesson_id, classroom_id(=guruh), start, end,...}
            yoki None (dars yo'q / vaqt tashqarisida)
        """
        now = now or datetime.now()
        # BAYRAM DARVOZASI: dam olish/bayram kunida hech narsa yozilmaydi
        self._refresh_holiday(now)
        if self._holiday:
            return None
        weekday = now.weekday() + 1  # Mon=0 -> 1=Dushanba .. 7=Yakshanba
        hhmm = now.strftime("%H:%M")

        lessons = self.repo.get_active_lessons_in_room(
            room_id, weekday, hhmm, self.config.lesson_margin_min
        )
        if not lessons:
            return None
        if len(lessons) > 1:
            self.logger.warning(
                f"Xona {room_id}: bir vaqtda {len(lessons)} dars "
                f"({hhmm}). Birinchisi olinadi (guruh "
                f"{lessons[0]['classroom_id']})."
            )
        return lessons[0]

    def is_recording(
        self,
        room_id: int,
        now: Optional[datetime] = None
    ) -> bool:
        """Shu xonada hozir dars (yozish oynasi) bormi."""
        return self.current_lesson(room_id, now) is not None

    def is_class_complete(
        self,
        room_id: int,
        now: Optional[datetime] = None
    ) -> bool:
        """
        Joriy dars kogortasining galereyadagi BARCHA o'quvchilari
        belgilanganmi (100%)? Shunda runner kamerani uzib, dars/
        period o'zgarguncha CPU sarflamaydi.

        Galereya = tanib bo'ladigan (vektorli) o'quvchilar. Hammasi
        present bo'lsa - qolgan kadrlarni qayta ishlashdan foyda yo'q.
        Galereya bo'sh bo'lsa - "to'liq" emas (False).
        """
        now = now or datetime.now()
        lesson = self.current_lesson(room_id, now)
        if lesson is None:
            return False
        with self._lock:
            st = self._get_state(room_id, lesson["classroom_id"], now)
            g = st.gallery
            return (g is not None and g.size > 0
                    and len(st.marked) >= g.size)

    # ----------------------------------------------------------------
    # Sinf galereyasi (keshli)
    # ----------------------------------------------------------------

    def _refresh_holiday(self, now: datetime) -> None:
        """
        Kun o'zgarsa: holatni tozalash + bayram bayrog'ini qayta
        hisoblash (kun bo'yicha keshlanadi). current_lesson va observe
        ikkalasidan chaqiriladi - RLock bilan himoyalangan.
        """
        today = now.date().isoformat()
        if today == self._day:
            return
        with self._lock:
            if today == self._day:        # boshqa thread ulgurgan
                return
            self._day = today
            self._state.clear()
            try:
                self._holiday = bool(self.repo.is_holiday(today))
            except Exception:  # noqa: BLE001
                self._holiday = False
            self.logger.info(
                f"Davomat: yangi kun {today} "
                f"(bayram={self._holiday}), holat tozalandi"
            )

    def _roll_day_if_needed(self, now: datetime) -> None:
        """Kun o'zgarsa - holat + bayram bayrog'i yangilanadi."""
        self._refresh_holiday(now)

    def _rebuild_gallery(self, st: _RoomState, cohort_id: int, ts: float) -> None:
        """Galereyani guruh roster'idan qayta qurish."""
        roster = self.repo.get_classroom_roster(cohort_id)
        st.code_to_sid = {
            r["student_code"]: r["student_id"] for r in roster
        }
        st.gallery = ClassroomGallery.from_local_db(
            self.local_db,
            st.code_to_sid.keys(),
            threshold=self.config.cosine_threshold,
        )
        st.built_at = ts

    def _get_state(
        self,
        room_id: int,
        cohort_id: int,
        now: datetime
    ) -> _RoomState:
        """
        Xona holati. Guruh o'zgarsa (yangi dars/period) - sessiya
        TO'LIQ qayta boshlanadi (ovoz/marked tozalanadi). Faqat TTL
        o'tsa - galereya yangilanadi, lekin sessiya saqlanadi.
        """
        ts = now.timestamp()
        ttl = self.config.gallery_ttl_sec
        st = self._state.get(room_id)

        if st is None:
            st = _RoomState()
            self._state[room_id] = st

        if st.cohort_id != cohort_id:
            # Yangi guruh shu xonaga keldi -> yangi dars sessiyasi
            st.cohort_id = cohort_id
            st.votes = {}
            st.marked = set()
            self._rebuild_gallery(st, cohort_id, ts)
            self.logger.info(
                f"Xona {room_id}: yangi sessiya, guruh {cohort_id}, "
                f"galereya {st.gallery.size} vektor"
            )
        elif st.gallery is None or (ts - st.built_at) > ttl:
            # O'sha guruh, lekin galereya eskirdi -> faqat yangilash
            self._rebuild_gallery(st, cohort_id, ts)
        return st

    # ----------------------------------------------------------------
    # Asosiy: kuzatish -> konsensus -> yozish
    # ----------------------------------------------------------------

    def observe(
        self,
        room_id: int,
        embedding: np.ndarray,
        now: Optional[datetime] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Bitta yuz embedding'ini qayta ishlash (thread-safe).

        Runner bir nechta kamera thread'idan chaqiradi -> umumiy
        holat RLock bilan himoyalangan.

        Args:
            room_id: kamera tegishli FIZIK xona (classroom id)
            embedding: SFace embedding (128,)
            now: joriy vaqt (test uchun in'ektsiya qilinadi)

        Returns:
            None  - dars yo'q / moslik yo'q
            dict  - {student_code, status, ...}
                status: 'pending' | 'present' | 'already'
        """
        with self._lock:
            return self._observe_locked(room_id, embedding, now)

    def _observe_locked(
        self,
        room_id: int,
        embedding: np.ndarray,
        now: Optional[datetime] = None
    ) -> Optional[Dict[str, Any]]:
        """observe() ning ichki mantig'i (RLock ushlangan holda)."""
        now = now or datetime.now()
        self._roll_day_if_needed(now)

        # 1. Jadval darvozasi (XONA-asosli): hozir shu xonada qaysi guruh?
        lesson = self.current_lesson(room_id, now)
        if lesson is None:
            return None
        cohort_id = lesson["classroom_id"]

        # 2. Holat (guruh o'zgarsa sessiya reset) + sinf galereyasi
        st = self._get_state(room_id, cohort_id, now)
        if st.gallery is None or st.gallery.size == 0:
            return None

        # 3. Sinf galereyasi bilan moslik
        m = st.gallery.match(embedding)
        if m is None:
            # Diagnostika: chegaradan past bo'lsa ham eng yaqinini ko'rsat
            b = st.gallery.best(embedding)
            if b is not None:
                self.logger.debug(
                    f"Xona {room_id}: moslik yo'q - eng yaqin "
                    f"{b[0]} cos={b[1]:.3f} (chegara "
                    f"{self.config.cosine_threshold})"
                )
            return None
        code, cosine = m

        # 4. Cooldown - allaqachon present
        if code in st.marked:
            return {
                "student_code": code,
                "status": "already",
                "cosine": cosine,
            }

        # 5. Temporal konsensus
        st.votes.setdefault(code, []).append(now.timestamp())
        n = len(st.votes[code])

        if n < self.config.consensus_frames:
            return {
                "student_code": code,
                "status": "pending",
                "votes": n,
                "need": self.config.consensus_frames,
                "cosine": cosine,
            }

        # 6. Konsensus yetdi -> present yozish (idempotent)
        sid = st.code_to_sid.get(code)
        if sid is None:
            self.logger.warning(
                f"Xona {room_id} (guruh {cohort_id}): {code} galereyada "
                f"bor, lekin roster'da student_id yo'q"
            )
            return {"student_code": code, "status": "pending", "votes": n}

        ok = self.repo.set_attendance(sid, ATTENDANCE_PRESENT, self._day)
        st.marked.add(code)
        self.logger.info(
            f"Davomat: xona {room_id} guruh {cohort_id} o'quvchi {code} "
            f"(id={sid}) PRESENT (ovoz={n}, cos={cosine:.3f})"
        )
        return {
            "student_code": code,
            "student_id": sid,
            "status": "present",
            "votes": n,
            "cosine": cosine,
            "written": ok,
            "cohort_id": cohort_id,
            "room_id": room_id,
        }

    # ----------------------------------------------------------------
    # Diagnostika
    # ----------------------------------------------------------------

    def marked_today(self, room_id: int) -> List[str]:
        """Shu xonada bugun present belgilangan student_code lar."""
        with self._lock:
            st = self._state.get(room_id)
            return sorted(st.marked) if st else []

    def stats(self) -> Dict[str, Any]:
        """Umumiy diagnostika (thread-safe snapshot)."""
        with self._lock:
            return {
                "day": self._day,
                "rooms_active": len(self._state),
                "marked": {
                    rid: sorted(st.marked)
                    for rid, st in self._state.items()
                },
            }
