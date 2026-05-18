"""
IoUTracker - minimal yuz kuzatuvchisi (kutubxonasiz).

Maqsad: "track-then-recognize". Bir yuz kadrdan kadrga IoU
bo'yicha bog'lanadi; SFace har kadr emas, har IZ uchun sanoqli
marta chaqiriladi -> CPU 10-50x kamayadi. Iz bo'ylab tanish
ovozlari yig'iladi (temporal konsensus uchun asos).

Kutubxona TALAB QILMAYDI - faqat oddiy IoU + greedy moslashtirish.

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

from typing import List, Tuple, Dict
from dataclasses import dataclass, field

# bbox = (x, y, w, h)
BBox = Tuple[int, int, int, int]


def iou(a: BBox, b: BBox) -> float:
    """Ikki to'rtburchak IoU (0..1)."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ax2, ay2 = ax + aw, ay + ah
    bx2, by2 = bx + bw, by + bh

    ix1, iy1 = max(ax, bx), max(ay, by)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    if inter == 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


@dataclass
class Track:
    """
    Bitta yuz izi.

    Attributes:
        track_id: noyob iz raqami
        bbox: oxirgi to'rtburchak
        last_frame: oxirgi ko'rilgan kadr indeksi
        hits: nechta kadrda ko'rindi
        recognize_attempts: nechta marta SFace chaqirildi
        resolved_code: aniqlangan student_code (None - hali emas)
    """
    track_id: int
    bbox: BBox
    last_frame: int
    hits: int = 1
    recognize_attempts: int = 0
    resolved_code: str = ""
    extra: Dict = field(default_factory=dict)


class IoUTracker:
    """
    Oddiy IoU asosidagi ko'p-obyekt tracker.

    Attributes:
        iou_threshold: moslashtirish uchun minimal IoU
        max_age: shuncha kadr ko'rinmasa iz o'chiriladi
    """

    def __init__(self, iou_threshold: float = 0.3, max_age: int = 30):
        self.iou_threshold = iou_threshold
        self.max_age = max_age
        self._tracks: Dict[int, Track] = {}
        self._next_id = 1
        self._frame_idx = 0

    @property
    def tracks(self) -> List[Track]:
        """Joriy faol izlar."""
        return list(self._tracks.values())

    def update(self, detections: List[BBox]) -> List[Tuple[int, BBox]]:
        """
        Yangi kadr detection'larini izlarga bog'lash.

        Greedy: har detection eng katta IoU li (>= chegara) bo'sh
        izga biriktiriladi; mos kelmaganlarga yangi iz ochiladi.

        Args:
            detections: shu kadrdagi yuz bbox'lari

        Returns:
            List[(track_id, bbox)] - shu kadr uchun
        """
        self._frame_idx += 1
        results: List[Tuple[int, BBox]] = []
        used_tracks = set()

        for det in detections:
            best_tid = -1
            best_iou = self.iou_threshold
            for tid, tr in self._tracks.items():
                if tid in used_tracks:
                    continue
                score = iou(tr.bbox, det)
                if score >= best_iou:
                    best_iou = score
                    best_tid = tid

            if best_tid != -1:
                tr = self._tracks[best_tid]
                tr.bbox = det
                tr.last_frame = self._frame_idx
                tr.hits += 1
                used_tracks.add(best_tid)
                results.append((best_tid, det))
            else:
                tid = self._next_id
                self._next_id += 1
                self._tracks[tid] = Track(
                    track_id=tid, bbox=det, last_frame=self._frame_idx
                )
                used_tracks.add(tid)
                results.append((tid, det))

        # Eskirgan izlarni tozalash
        stale = [
            tid for tid, tr in self._tracks.items()
            if self._frame_idx - tr.last_frame > self.max_age
        ]
        for tid in stale:
            del self._tracks[tid]

        return results

    def get(self, track_id: int) -> Track:
        """Iz obyektini olish (yo'q bo'lsa KeyError)."""
        return self._tracks[track_id]

    def reset(self) -> None:
        """Barcha izlarni tozalash."""
        self._tracks.clear()
        self._next_id = 1
        self._frame_idx = 0
