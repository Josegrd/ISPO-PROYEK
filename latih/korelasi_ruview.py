"""Merekam kamera (jumlah orang lewat YOLO) dan deteksi bawaan RuView SERENTAK, lalu mengukur seberapa jauh keduanya berkaitan.

    python -m latih.korelasi_ruview [--detik-per-fase 90] [--tanpa-kamera] [--keluar data/korelasi]

Hentikan penghubung dulu (port UDP 5005 hanya boleh dipakai satu program). Protokol berpandu, tiap fase diberi aba-aba di layar:
KOSONG (keluar dari ruangan) -> DIAM (duduk tanpa bergerak) -> JALAN (berjalan pelan mondar-mandir) -> KOSONG -> JALAN. Dua fase kosong dan dua fase jalan
dipakai supaya hasilnya tidak kebetulan. Yang disimpan hanya angka (jumlah orang per sampel, vitals RuView, fase): tidak ada gambar.

Hasil: untuk tiap sinyal RuView (energi gerak, skor kehadiran, jumlah orang) dihitung AUC "jalan vs kosong" dan "diam vs kosong" menurut aba-aba, dan
"kamera melihat orang vs tidak" menurut YOLO, plus berapa persen detik RuView menyatakan "ada orang" pada tiap fase. AUC 0,5 = setara tebakan.
Ini ukuran kecocokan RuView dengan kamera di penempatan papan ini, bukan akurasi deteksi jatuh atau kekerasan.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import time
from pathlib import Path

import numpy as np

FASE = (("kosong", "KOSONG: keluar dari ruangan (atau jauh dari papan dan kamera)."),
        ("diam", "DIAM: duduk atau berdiri tanpa bergerak di area yang dipantau."),
        ("jalan", "JALAN: berjalan pelan mondar-mandir di area yang dipantau, tanpa berhenti."),
        ("kosong", "KOSONG lagi: keluar dari ruangan."),
        ("jalan", "JALAN lagi: berjalan pelan mondar-mandir."))
SINYAL = ("energi", "skor_hadir", "orang")


def auc(positif, negatif) -> float | None:
    """Peluang nilai kelompok positif lebih tinggi dari kelompok negatif (Mann-Whitney; seri setengah)."""
    positif, negatif = list(positif), list(negatif)
    if not positif or not negatif:
        return None
    return sum((p > n) + 0.5 * (p == n) for p in positif for n in negatif) / (len(positif) * len(negatif))


def pasangkan(kamera: list[dict], rv: list[dict], toleransi_s: float = 1.5) -> list[tuple[dict, dict]]:
    """Tiap sampel kamera dipasangkan dengan paket RuView terdekat dalam waktu (maks `toleransi_s`); yang tidak punya pasangan dibuang."""
    if not rv:
        return []
    waktu = np.array([v["t"] for v in rv])
    hasil = []
    for k in kamera:
        i = int(np.argmin(np.abs(waktu - k["t"])))
        if abs(waktu[i] - k["t"]) <= toleransi_s:
            hasil.append((k, rv[i]))
    return hasil


def _bulat(nilai: float | None) -> float | None:
    return None if nilai is None else round(nilai, 3)


def analisis(rv: list[dict], kamera: list[dict]) -> dict:
    """Ringkasan kecocokan. `rv` dan `kamera` membawa kunci `fase`; kamera boleh kosong (mode --tanpa-kamera)."""
    keluar: dict = {"paket_rv": len(rv), "sampel_kamera": len(kamera), "per_fase": {}, "auc_menurut_aba_aba": {}, "auc_menurut_kamera": {}}
    for fase in sorted({v["fase"] for v in rv}):
        v = [x for x in rv if x["fase"] == fase]
        keluar["per_fase"][fase] = {"detik": len(v), "energi_median": round(float(np.median([x["energi"] for x in v])), 2),
                                    "persen_hadir": round(100 * sum(x["hadir"] for x in v) / len(v), 1),
                                    "persen_gerak": round(100 * sum(x["gerak"] for x in v) / len(v), 1)}
    for nama, (a, b) in (("jalan_vs_kosong", ("jalan", "kosong")), ("diam_vs_kosong", ("diam", "kosong")), ("jalan_vs_diam", ("jalan", "diam"))):
        atas, bawah = [x for x in rv if x["fase"] == a], [x for x in rv if x["fase"] == b]
        keluar["auc_menurut_aba_aba"][nama] = {s: _bulat(auc([x[s] for x in atas], [x[s] for x in bawah])) for s in SINYAL}
    pasang = pasangkan(kamera, rv)
    ada = [p for p in pasang if p[0]["n"] >= 1]
    kosong = [p for p in pasang if p[0]["n"] == 0]
    keluar["pasangan_kamera_rv"] = len(pasang)
    keluar["sampel_kamera_ada_orang"], keluar["sampel_kamera_kosong"] = len(ada), len(kosong)
    if ada and kosong:
        keluar["auc_menurut_kamera"] = {s: _bulat(auc([p[1][s] for p in ada], [p[1][s] for p in kosong])) for s in SINYAL}
        n = np.array([p[0]["n"] for p in pasang], float)
        e = np.array([p[1]["energi"] for p in pasang], float)
        keluar["korelasi_jumlah_orang_kamera_vs_energi"] = round(float(np.corrcoef(n, e)[0, 1]), 3) if n.std() > 0 and e.std() > 0 else None
    return keluar


def rekam(detik_per_fase: float, url_kamera: str | None, tampil=print, tidur=time.sleep) -> tuple[list[dict], list[dict]]:
    """Menjalankan protokol; mengembalikan (vitals RuView, sampel kamera), keduanya berlabel fase."""
    from penghubung.csi import parse_vitals
    rv, kamera, henti = [], [], threading.Event()
    fase_sekarang: dict = {"nama": None}

    def dengar() -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", 5005))
        except OSError as exc:
            tampil(f"Port UDP 5005 tidak bisa dipakai ({exc}). Hentikan penghubung atau program lain yang memakainya.")
            henti.set()
            return
        s.settimeout(1.0)
        while not henti.is_set():
            try:
                data, _ = s.recvfrom(4096)
            except socket.timeout:
                continue
            v = parse_vitals(data)
            if v and fase_sekarang["nama"]:
                rv.append({**v, "t": time.time(), "fase": fase_sekarang["nama"]})
        s.close()

    def lihat() -> None:
        import cv2
        from sahabat.pose import YoloPose
        pose, cap, terakhir = YoloPose(416), cv2.VideoCapture(url_kamera), 0.0
        while not henti.is_set():
            ok, f = cap.read()
            if not ok or time.time() - terakhir < 1.5 or not fase_sekarang["nama"]:
                continue
            terakhir = time.time()
            if f.shape[1] > 640:
                f = cv2.resize(f, (640, round(f.shape[0] * 640 / f.shape[1])))
            kamera.append({"t": time.time(), "n": len(pose.detect(f)), "fase": fase_sekarang["nama"]})
        cap.release()

    threading.Thread(target=dengar, daemon=True).start()
    if url_kamera:
        threading.Thread(target=lihat, daemon=True).start()
    for nomor, (nama, aba) in enumerate(FASE, 1):
        if henti.is_set():
            break
        tampil(f"\nFASE {nomor}/{len(FASE)}: {aba}\nMulai dalam 8 detik…")
        fase_sekarang["nama"] = None
        tidur(8)
        fase_sekarang["nama"] = nama
        tampil(f"  merekam {int(detik_per_fase)} detik…")
        tidur(detik_per_fase)
    fase_sekarang["nama"] = None
    henti.set()
    tidur(1.5)
    return rv, kamera


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--detik-per-fase", type=float, default=90.0)
    ap.add_argument("--tanpa-kamera", action="store_true", help="hanya aba-aba sebagai label (tanpa YOLO)")
    ap.add_argument("--keluar", type=Path, default=Path("data/korelasi"))
    a = ap.parse_args(argv)
    url = None
    if not a.tanpa_kamera:
        from penghubung import inti
        kamera_cfg = inti.muat().get("kamera", [])
        if not kamera_cfg:
            print("Belum ada kamera di konfigurasi penghubung; pakai --tanpa-kamera atau tambahkan kamera dulu.", file=sys.stderr)
            return 2
        url = kamera_cfg[0]["url"]
    rv, kamera = rekam(a.detik_per_fase, url)
    if not rv:
        print("Tidak ada paket vitals RuView yang masuk. Periksa papan (firmware RuView, WiFi, target_ip) dan pastikan port 5005 bebas.", file=sys.stderr)
        return 1
    hasil = analisis(rv, kamera)
    a.keluar.mkdir(parents=True, exist_ok=True)
    nama = time.strftime("%Y%m%d-%H%M%S")
    (a.keluar / f"{nama}.json").write_text(json.dumps({"detik_per_fase": a.detik_per_fase, "rv": rv, "kamera": kamera, "hasil": hasil}), encoding="utf-8")
    print("\nHASIL (AUC 0,5 = setara tebakan; 1,0 = terpisah sempurna)")
    print(json.dumps(hasil, indent=2, ensure_ascii=False))
    print(f"\nData mentah (hanya angka) disimpan di {a.keluar / (nama + '.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
