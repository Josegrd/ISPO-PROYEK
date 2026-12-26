"""Uji beban: berapa kamera yang muat di server ini? Mengukur inferensi pose untuk 1..N kamera sekaligus.

    python -m cloud.uji_beban [--maks 4] [--detik 20] [--imgsz 416] [--target 5]

Tiap kamera adalah satu proses yang dipasangkan ke sekelompok inti (Linux: sched_setaffinity), memakai model pose yang sama
dengan aplikasi, dan mengolah frame terus-menerus. Dilaporkan laju inferensi per kamera dan perkiraan laju seluruh putaran
(`autotune.pipeline_fps`, sudah termasuk penilaian jatuh dan kekerasan). Jumlah kamera yang "muat" = terbanyak yang SEMUA
kameranya masih mencapai --target penilaian per detik.

Batas: frame uji adalah gambar acak 640x480 tanpa orang, jadi biaya pelacakan dan fitur tidak ikut terukur penuh (biaya
inferensi pose, yang dominan, tidak bergantung pada isi gambar). Layanan lain di server yang sedang berjalan ikut
memengaruhi angkanya; jalankan saat server sedang sepi dan saat sedang ramai. Hasilnya perkiraan, bukan janji.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import threading
import time

from sahabat.autotune import pipeline_fps


def bagi_inti(inti: list[int], n_proses: int) -> list[list[int]]:
    """Membagi daftar inti merata ke n proses; tiap proses mendapat paling sedikit satu inti (boleh berbagi bila kurang)."""
    if n_proses < 1 or not inti:
        raise ValueError("Butuh minimal satu proses dan satu inti.")
    if n_proses >= len(inti):
        return [[inti[i % len(inti)]] for i in range(n_proses)]
    out = [[] for _ in range(n_proses)]
    for i, c in enumerate(inti):
        out[i % n_proses].append(c)
    return out


def ringkas(laju_per_kamera: list[float], target: float) -> dict:
    """Ringkasan satu putaran uji: laju terendah dan rata-rata, dan apakah semua kamera mencapai target."""
    if not laju_per_kamera:
        return {"kamera": 0, "terendah": 0.0, "rata_rata": 0.0, "putaran_terendah": 0.0, "muat": False}
    terendah = min(laju_per_kamera)
    return {"kamera": len(laju_per_kamera), "terendah": round(terendah, 2),
            "rata_rata": round(sum(laju_per_kamera) / len(laju_per_kamera), 2),
            "putaran_terendah": round(pipeline_fps(terendah), 2), "muat": pipeline_fps(terendah) >= target}


def terbanyak_muat(hasil: list[dict]) -> int:
    """Jumlah kamera terbanyak yang muat, dihitung dari 1 ke atas sampai ada yang gagal."""
    muat = 0
    for r in sorted(hasil, key=lambda r: r["kamera"]):
        if not r["muat"]:
            break
        muat = r["kamera"]
    return muat


def _kerja(inti: list[int], imgsz: int, detik: float, awal, antre) -> None:
    import numpy as np

    if hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(0, set(inti))
    from sahabat.pose import YoloPose
    pose = YoloPose(imgsz)
    frame = (np.random.default_rng(0).random((480, 640, 3)) * 255).astype(np.uint8)
    for _ in range(3):
        pose.detect(frame)
    antre.put("siap")
    awal.wait()
    n, mulai = 0, time.perf_counter()
    while time.perf_counter() - mulai < detik:
        pose.detect(frame)
        n += 1
    antre.put(n / (time.perf_counter() - mulai))


def jalankan(n: int, inti: list[int], imgsz: int, detik: float) -> list[float]:
    ctx = mp.get_context("spawn")
    awal, antre = ctx.Event(), ctx.Queue()
    procs = [ctx.Process(target=_kerja, args=(c, imgsz, detik, awal, antre)) for c in bagi_inti(inti, n)]
    for p in procs:
        p.start()
    for _ in procs:                                  # semua proses memuat model dan memanas dulu, lalu mulai bersamaan
        antre.get(timeout=300)
    awal.set()
    hasil = [antre.get(timeout=detik + 120) for _ in procs]
    for p in procs:
        p.join(timeout=30)
    return hasil


def _kerja_thread(inti, imgsz: int, detik: float, siap: threading.Barrier, mulai: threading.Barrier, hasil: list, idx: int) -> None:
    """Satu kamera sebagai THREAD dalam satu proses, seperti server sungguhan (tiap sesi punya YoloPose sendiri). Di Linux afinitas thread
    dipasang SEBELUM model dibuat, sehingga OpenVINO menghitung dan menyematkan thread kerjanya hanya pada kelompok inti ini."""
    import numpy as np
    if inti and hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(0, set(inti))
    from sahabat.pose import YoloPose
    pose = YoloPose(imgsz)
    frame = (np.random.default_rng(idx).random((480, 640, 3)) * 255).astype(np.uint8)
    for _ in range(3):
        pose.detect(frame)
    siap.wait(300)
    mulai.wait(300)
    n, t0 = 0, time.perf_counter()
    while time.perf_counter() - t0 < detik:
        pose.detect(frame)
        n += 1
    hasil[idx] = n / (time.perf_counter() - t0)


def jalankan_satu_proses(n: int, inti: list[int], imgsz: int, detik: float, kelompok: bool) -> list[float]:
    """Meniru produksi: n kamera dalam SATU proses. kelompok=False: semua thread bebas memakai semua inti (perilaku sekarang);
    kelompok=True: tiap kamera dibatasi ke kelompok inti miliknya sendiri."""
    grup = bagi_inti(inti, n) if kelompok else [None] * n
    hasil = [0.0] * n
    siap, mulai = threading.Barrier(n), threading.Barrier(n)
    ts = [threading.Thread(target=_kerja_thread, args=(grup[i], imgsz, detik, siap, mulai, hasil, i)) for i in range(n)]
    for th in ts:
        th.start()
    for th in ts:
        th.join()
    return hasil


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--maks", type=int, default=4)
    parser.add_argument("--detik", type=float, default=20.0)
    parser.add_argument("--imgsz", type=int, default=416)
    parser.add_argument("--target", type=float, default=5.0, help="penilaian per detik minimal tiap kamera")
    parser.add_argument("--mode", choices=("proses", "satu-proses", "satu-proses-kelompok"), default="proses",
                        help="proses: satu proses per kamera dipasangkan ke inti (bawaan lama); satu-proses: semua kamera di satu proses seperti "
                             "server sungguhan; satu-proses-kelompok: sama, tetapi tiap kamera dibatasi ke kelompok intinya sendiri")
    args = parser.parse_args(argv)
    inti = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else list(range(os.cpu_count() or 1))
    print(f"Inti tersedia: {len(inti)}; resolusi {args.imgsz}; target {args.target:g} penilaian/detik/kamera; mode {args.mode}", flush=True)
    hasil = []
    for n in range(1, args.maks + 1):
        if args.mode == "proses":
            laju = jalankan(n, inti, args.imgsz, args.detik)
        else:
            laju = jalankan_satu_proses(n, inti, args.imgsz, args.detik, kelompok=args.mode.endswith("kelompok"))
        r = ringkas(laju, args.target)
        hasil.append(r)
        print(json.dumps(r), flush=True)
        if not r["muat"]:
            break
    print(f"\nKesimpulan: {terbanyak_muat(hasil)} kamera muat pada target {args.target:g} penilaian/detik.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
