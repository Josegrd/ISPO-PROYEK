"""Menyamarkan orang di frame sebelum gambar keluar dari laptop (mis. untuk pendapat kedua dari API cloud).

Memakai titik tubuh yang sudah dihitung YOLO-pose (format overlay klip: `kp` 17x2 piksel, `conf` 17), jadi tidak ada
pendeteksi wajah tambahan. Wilayah dipikselkan (turun skala lalu naik lagi), bukan sekadar dikaburkan, supaya tidak
mudah dipulihkan.

Tingkat:
- "kepala": area kepala tiap orang (dari hidung, mata, telinga; bila tak terlihat, dikira dari bahu);
- "tubuh": seluruh area orang yang terlihat (lebih aman, gerak tetap terbaca kasar).

Batasan jujur: yang tidak terdeteksi YOLO (orang di latar yang terlalu kecil, tertutup, atau membelakangi kamera)
TIDAK tersamarkan. Penyamaran ini mengurangi risiko, bukan menghapusnya.
"""
from __future__ import annotations

import cv2
import numpy as np

HEAD = (0, 1, 2, 3, 4)               # hidung, mata, telinga
SHOULDERS = (5, 6)
VISIBLE = 0.3
TINGKAT = ("kepala", "tubuh")
HEAD_MARGIN = 0.6                    # perluasan kotak kepala, sebagai pecahan ukurannya
BODY_MARGIN = 0.15
PIXEL_BLOCKS = 6                     # kotak disusutkan menjadi paling banyak ini x ini blok


def _box(points: np.ndarray) -> tuple[float, float, float, float]:
    return (float(points[:, 0].min()), float(points[:, 1].min()), float(points[:, 0].max()), float(points[:, 1].max()))


def kotak_kepala(kp: np.ndarray, conf: np.ndarray) -> tuple[float, float, float, float] | None:
    """Kotak kepala, atau None bila kepala maupun bahu tidak terlihat."""
    head = kp[[i for i in HEAD if conf[i] >= VISIBLE]]
    shoulders = kp[[i for i in SHOULDERS if conf[i] >= VISIBLE]]
    reach = float(np.linalg.norm(shoulders[0] - shoulders[1])) if len(shoulders) == 2 else 0.0
    if len(head):
        x0, y0, x1, y1 = _box(head)
        size = max(x1 - x0, y1 - y0, 0.45 * reach, 8.0)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    elif reach > 0:
        cx = float(shoulders[:, 0].mean())
        cy = float(shoulders[:, 1].mean()) - 0.6 * reach          # kepala kira-kira di atas titik tengah bahu
        size = 0.9 * reach
    else:
        return None
    half = size / 2 * (1 + HEAD_MARGIN)
    return (cx - half, cy - half, cx + half, cy + half)


def kotak_tubuh(kp: np.ndarray, conf: np.ndarray) -> tuple[float, float, float, float] | None:
    seen = kp[conf >= VISIBLE]
    if len(seen) < 2:
        return None
    x0, y0, x1, y1 = _box(seen)
    pad = BODY_MARGIN * max(x1 - x0, y1 - y0, 20.0)
    return (x0 - pad, y0 - pad, x1 + pad, y1 + pad)


def pikselkan(frame: np.ndarray, box: tuple[float, float, float, float]) -> None:
    """Memikselkan satu kotak pada tempatnya."""
    h, w = frame.shape[:2]
    x0, y0 = max(0, int(np.floor(box[0]))), max(0, int(np.floor(box[1])))
    x1, y1 = min(w, int(np.ceil(box[2]))), min(h, int(np.ceil(box[3])))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return
    region = frame[y0:y1, x0:x1]
    small = cv2.resize(region, (min(PIXEL_BLOCKS, x1 - x0), min(PIXEL_BLOCKS, y1 - y0)), interpolation=cv2.INTER_AREA)
    frame[y0:y1, x0:x1] = cv2.resize(small, (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)


def _kotak(person: dict, tingkat: str):
    kp = np.asarray(person["kp"], dtype=np.float64).reshape(17, 2)
    conf = np.asarray(person["conf"], dtype=np.float64).reshape(17)
    return (kotak_kepala if tingkat == "kepala" else kotak_tubuh)(kp, conf)


def samarkan(frame: np.ndarray, orang: list[dict], tingkat: str = "kepala") -> np.ndarray:
    """Salinan `frame` dengan tiap orang tersamarkan. `orang` berbentuk overlay klip: {"kp": ..., "conf": ...}.

    Orang di luar zona pantau ikut disamarkan. Orang tanpa titik yang cukup dilewati; hitung dengan
    `jumlah_tak_tersamarkan` bila frame seperti itu tidak boleh dikirim."""
    if tingkat not in TINGKAT:
        raise ValueError("tingkat harus salah satu dari " + ", ".join(TINGKAT))
    out = frame.copy()
    for person in orang:
        box = _kotak(person, tingkat)
        if box is not None:
            pikselkan(out, box)
    return out


def jumlah_tak_tersamarkan(orang: list[dict], tingkat: str = "kepala") -> int:
    """Berapa orang di daftar yang tidak punya titik cukup untuk disamarkan."""
    return sum(_kotak(p, tingkat) is None for p in orang)
