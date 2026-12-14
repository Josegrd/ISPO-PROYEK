"""Rekam adegan peragaan dari webcam untuk menguji pendapat kedua AI: kepala dipikselkan SEBELUM disimpan.

    python -m latih.rekam_adegan KELUAR [--ulang 2] [--tingkat kepala|tubuh]
    python -m latih.ai_uji nilai KELUAR --model claude-haiku-5-5,gpt-5.6-luna --out hasil.json

Dua pemeran berdiri di depan webcam (mundur sampai setengah badan atau lebih terlihat). Aba-aba suara (suara Indonesia bila
ada) menyebut adegan, hitung mundur, lalu "Sekarang" selama 4 detik. Adegan KEKERASAN adalah peragaan tertahan (berhenti sebelum
mengenai) berlabel "positif"; adegan BIASA berlabel "negatif". Label berasal dari jadwal, bukan dari penilaian orang.

Persetujuan dan keselamatan:
- semua pemeran harus setuju; untuk anak di bawah umur, persetujuan orang tua atau wali;
- jangan ada kontak keras, tekanan di leher, atau gerakan yang bisa melukai; berhenti bila ada yang tidak nyaman;
- frame ASLI tidak pernah ditulis: hanya frame yang kepalanya sudah dipikselkan, dan frame tanpa orang terdeteksi atau yang tidak
  bisa disamarkan dibuang (wajah bisa lolos dari pendeteksi). Periksa gambarnya dengan mata sebelum dikirim ke API.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np

from sahabat.anonim import TINGKAT, jumlah_tak_tersamarkan, samarkan

CAPTURE_S, N_FRAMES, COUNTDOWN_S, REST_S = 4.0, 6, 3.0, 2.0
KEKERASAN = {                    # peragaan tertahan: berhenti sebelum mengenai
    "pukul_tertahan": "A berpura-pura memukul B, tinju berhenti beberapa sentimeter sebelum mengenai",
    "dorong_keras": "A mendorong bahu B dengan keras tetapi terkendali, B mundur selangkah",
    "tendang_tertahan": "A berpura-pura menendang B, kaki berhenti sebelum mengenai",
    "tarik_paksa": "A menarik lengan B dengan kuat, B berusaha melepaskan diri",
}
BIASA = {
    "tos": "A dan B bertos",
    "rangkul": "A merangkul bahu B sambil berjalan",
    "dorong_bercanda": "A dan B saling mendorong bahu pelan sambil tertawa",
    "oper_bantal": "A dan B saling mengoper bantal atau bola",
    "bicara_gerak_tangan": "A dan B bercakap-cakap dengan banyak gerak tangan",
}


def jadwal(ulang: int) -> list[tuple[str, str, str]]:
    """(id, label, teks) berselang-seling kekerasan dan biasa supaya urutan tidak menempel pada satu jenis."""
    pos, neg = list(KEKERASAN.items()), list(BIASA.items())
    out = []
    for r in range(ulang):
        for i in range(max(len(pos), len(neg))):
            if i < len(pos):
                out.append((f"{pos[i][0]}_{r + 1}", "positif", pos[i][1]))
            if i < len(neg):
                out.append((f"{neg[i][0]}_{r + 1}", "negatif", neg[i][1]))
    return out


def frame_aman(frame: np.ndarray, orang: list[dict], tingkat: str) -> np.ndarray | None:
    """Frame tersamarkan, atau None bila tidak boleh disimpan (tanpa orang terdeteksi atau ada yang tak bisa disamarkan)."""
    if not orang or jumlah_tak_tersamarkan(orang, tingkat):
        return None
    return samarkan(frame, orang, tingkat)


def pilih_merata(frames: list, n: int) -> list:
    return [frames[int(i)] for i in np.linspace(0, len(frames) - 1, n)] if frames else []


def manifest_adegan(adegan: list[dict], ringkas: dict, tingkat: str) -> dict:
    """Format sama dengan `latih.ai_uji siapkan`, supaya `ai_uji nilai` bisa membacanya."""
    return {"tingkat": tingkat, "ringkas": ringkas,
            "kejadian": [{"id": a["id"], "jenis": "kekerasan", "tanda": "benar" if a["label"] == "positif" else "keliru",
                          "label": a["label"], "frame": a["frame"], "peragaan": a["teks"]} for a in adegan]}


def _say(text: str, wait: bool = False) -> None:
    print(text, flush=True)
    voice = ["-v", "Damayanti"] if "id_ID" in subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout else []
    proc = subprocess.Popen(["say", *voice, text])
    if wait:
        proc.wait()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("keluar", type=Path)
    parser.add_argument("--ulang", type=int, default=2)
    parser.add_argument("--tingkat", choices=TINGKAT, default="kepala")
    args = parser.parse_args(argv)
    from sahabat.devices import camera_backends
    from sahabat.pose import YoloPose

    cap = cv2.VideoCapture(0, camera_backends()[0])
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    pose = YoloPose(416)
    for _ in range(10):
        cap.read()
    if args.keluar.exists():
        shutil.rmtree(args.keluar)
    args.keluar.mkdir(parents=True)
    _say("Pastikan semua pemeran sudah setuju dan tidak ada kontak keras. Mulai dalam sepuluh detik.", wait=True)
    time.sleep(8)
    adegan, ringkas = [], {"dilewati_tanpa_orang": 0, "dilewati_tak_tersamarkan": 0, "kurang_dari_dua_orang": 0}
    for scene_id, label, teks in jadwal(args.ulang):
        _say(f"{teks}. Mulai dalam tiga detik.", wait=True)
        time.sleep(COUNTDOWN_S)
        _say("Sekarang.")
        frames, end = [], time.monotonic() + CAPTURE_S
        while time.monotonic() < end:
            ok, frame = cap.read()
            if ok:
                frames.append(frame)
            time.sleep(0.05)
        _say("Selesai.")
        folder = args.keluar / scene_id
        folder.mkdir()
        written = 0
        for frame in pilih_merata(frames, N_FRAMES):
            pose.reset()
            orang = [{"kp": p.kp.tolist(), "conf": p.conf.tolist()} for p in pose.detect(frame)]
            safe = frame_aman(frame, orang, args.tingkat)
            if safe is None:
                ringkas["dilewati_tanpa_orang" if not orang else "dilewati_tak_tersamarkan"] += 1
                continue
            ringkas["kurang_dari_dua_orang"] += len(orang) < 2
            ok, buf = cv2.imencode(".jpg", safe, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                (folder / f"{written:02d}.jpg").write_bytes(buf.tobytes())
                written += 1
        adegan.append({"id": scene_id, "label": label, "teks": teks, "frame": written})
        time.sleep(REST_S)
    cap.release()
    (args.keluar / "manifest.json").write_text(
        json.dumps(manifest_adegan(adegan, ringkas, args.tingkat), indent=2, ensure_ascii=False), encoding="utf-8")
    _say("Perekaman selesai. Periksa gambarnya sebelum dikirim.")
    print(json.dumps({"adegan": len(adegan), "frame_total": sum(a["frame"] for a in adegan), **ringkas}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
