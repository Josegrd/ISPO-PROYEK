"""Uji berjadwal sensor jatuh RuView: ukur posisi node dan ambang `fall_thresh` dengan angka.

    python -m latih.ruview_uji posisi [--url WS] [--token-file BERKAS] --out posisi.json
    python -m latih.ruview_uji jatuh  [--url WS] [--token-file BERKAS] [--ulang 4] --out jatuh-15000.json

Aba-aba lewat suara (perintah `say`, suara Indonesia bila ada) dan layar; Anda cukup mengikuti dan bergerak.

- `posisi`: tiga tahap 20 detik (diam jauh dari jalur, berjalan di antara node dan router, diam di dekat node). Yang dibaca:
  seberapa jelas gerakan menaikkan `motion_energy` dan `presence_score` dibanding keadaan diam. Rasio kecil = posisi kurang peka.
- `jatuh`: percobaan berlabel dalam urutan acak (jatuh di atas matras dan beberapa gerakan biasa yang sering memicu alarm
  keliru). Tiap percobaan: aba-aba, hitung mundur 3 detik, jendela 6 detik, jeda 4 detik. Hasil: berapa percobaan jatuh
  yang memicu `fall_detected`, dan berapa gerakan biasa yang ikut memicunya, per ambang yang sedang terpasang di papan.

Ambang ada di papan (NVS), bukan di sini. Ulangi pengujian untuk tiap nilai, mis. dengan
`provision.py --fall-thresh 10000 ...`, lalu bandingkan berkas hasilnya.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import threading
import time
from pathlib import Path

LABEL_JATUH = "jatuh"
GERAKAN_BIASA = {
    "duduk_cepat": "duduk cepat di kursi",
    "lompat": "melompat di tempat",
    "jalan": "berjalan cepat lalu berhenti",
    "jatuhkan_buku": "menjatuhkan buku ke lantai",
    "tepuk_keras": "bertepuk tangan keras",
}
INSTRUKSI = {LABEL_JATUH: "jatuh ke matras", **GERAKAN_BIASA}
COUNTDOWN_S, WINDOW_S, REST_S = 3.0, 6.0, 4.0
GRACE_BEFORE_S, GRACE_AFTER_S = 0.5, 1.0      # sinyal jatuh yang masih dihitung milik percobaan ini
STAGE_S = 20.0
STAGES = (("diam_jauh", "diam, jauh dari jalur antara node dan router"),
          ("jalan_antara", "berjalan bolak-balik di antara node dan router"),
          ("diam_dekat_node", "diam, berdiri di dekat node"))


def jadwal(ulang: int, seed: int = 1) -> list[str]:
    """Urutan percobaan: tiap label `ulang` kali, diacak supaya jatuh tidak selalu di awal atau akhir."""
    labels = [label for label in INSTRUKSI for _ in range(ulang)]
    random.Random(seed).shuffle(labels)
    return labels


class Rekam:
    """Mengumpulkan pesan edge_vitals dengan cap waktu; tepi naik fall_detected dihitung per node."""

    def __init__(self) -> None:
        self.contoh: list[dict] = []
        self.tepi: list[tuple[float, int]] = []        # (waktu, node) tiap fall_detected berubah False -> True
        self._sedang: dict[int, bool] = {}
        self._lock = threading.Lock()

    def terima(self, raw, t: float) -> None:
        try:
            msg = json.loads(raw)
        except (ValueError, TypeError):
            return
        if not isinstance(msg, dict):
            return
        body = msg if msg.get("type") == "edge_vitals" else msg.get("edge_vitals")
        if not isinstance(body, dict) or not isinstance(body.get("node_id"), int) \
                or not isinstance(body.get("fall_detected"), bool):
            return
        node, fall = body["node_id"], body["fall_detected"]
        with self._lock:
            if fall and not self._sedang.get(node, False):
                self.tepi.append((t, node))
            self._sedang[node] = fall
            self.contoh.append({"t": t, "node": node, "fall": fall, "gerak": float(body.get("motion_energy") or 0.0),
                                "hadir": float(body.get("presence_score") or 0.0), "rssi": body.get("rssi")})

    def jendela(self, t0: float, t1: float) -> list[dict]:
        with self._lock:
            return [s for s in self.contoh if t0 <= s["t"] <= t1]

    def tepi_dalam(self, t0: float, t1: float) -> list[float]:
        with self._lock:
            return [t for t, _ in self.tepi if t0 <= t <= t1]


def nilai_jatuh(rekam: Rekam, percobaan: list[dict]) -> dict:
    """Ringkas: tiap percobaan {label, go} -> terdeteksi atau tidak; lalu per label dan keseluruhan."""
    hasil, dihitung = [], set()
    for p in percobaan:
        t0, t1 = p["go"] - GRACE_BEFORE_S, p["go"] + WINDOW_S + GRACE_AFTER_S
        edges = rekam.tepi_dalam(t0, t1)
        dihitung.update(edges)
        window = rekam.jendela(p["go"], p["go"] + WINDOW_S)
        hasil.append({"label": p["label"], "terdeteksi": bool(edges),
                      "tunda_s": round(edges[0] - p["go"], 2) if edges else None,
                      "gerak_maks": round(max((s["gerak"] for s in window), default=0.0), 2)})
    per_label: dict[str, dict] = {}
    for h in hasil:
        row = per_label.setdefault(h["label"], {"percobaan": 0, "terdeteksi": 0})
        row["percobaan"] += 1
        row["terdeteksi"] += h["terdeteksi"]
    jatuh = per_label.get(LABEL_JATUH, {"percobaan": 0, "terdeteksi": 0})
    biasa = [r for label, r in per_label.items() if label != LABEL_JATUH]
    diluar = [t for t, _ in rekam.tepi if t not in dihitung]
    return {"per_label": per_label, "percobaan": hasil,
            "jatuh_tertangkap": f"{jatuh['terdeteksi']}/{jatuh['percobaan']}",
            "gerakan_biasa_keliru": f"{sum(r['terdeteksi'] for r in biasa)}/{sum(r['percobaan'] for r in biasa)}",
            "sinyal_di_luar_percobaan": len(diluar)}


def nilai_posisi(rekam: Rekam, tahap: list[dict]) -> dict:
    """Median gerak dan kehadiran per tahap, dan rasio gerak berjalan terhadap diam jauh."""
    out = {}
    for s in tahap:
        rows = rekam.jendela(s["mulai"], s["selesai"])
        rssi = [r["rssi"] for r in rows if r["rssi"] is not None]
        out[s["nama"]] = {"contoh": len(rows),
                          "gerak_median": round(statistics.median([r["gerak"] for r in rows]), 3) if rows else None,
                          "hadir_median": round(statistics.median([r["hadir"] for r in rows]), 3) if rows else None,
                          "rssi_median": statistics.median(rssi) if rssi else None}
    base, walk = out.get("diam_jauh", {}), out.get("jalan_antara", {})
    if base.get("gerak_median") is not None and walk.get("gerak_median") is not None:
        out["rasio_gerak_jalan_per_diam"] = round(walk["gerak_median"] / max(base["gerak_median"], 1e-3), 2)
    return out


class Penyuara:
    def __init__(self) -> None:
        self.say = shutil.which("say")
        self.voice = None
        if self.say:
            listing = subprocess.run([self.say, "-v", "?"], capture_output=True, text=True).stdout
            self.voice = "Damayanti" if "id_ID" in listing else None

    def bilang(self, text: str, tunggu: bool = False) -> None:
        print(text, flush=True)
        if self.say:
            proc = subprocess.Popen([self.say] + (["-v", self.voice] if self.voice else []) + [text])
            if tunggu:
                proc.wait()


def _baca(url: str, token: str, rekam: Rekam, stop: threading.Event) -> None:
    from websockets.sync.client import connect
    headers = {"Authorization": "Bearer " + token} if token else None
    while not stop.is_set():
        try:
            with connect(url, additional_headers=headers, open_timeout=5, proxy=None, max_size=2 ** 20) as ws:
                while not stop.is_set():
                    try:
                        rekam.terima(ws.recv(timeout=1.0), time.monotonic())
                    except TimeoutError:
                        continue
        except Exception:
            stop.wait(1.0)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("posisi", "jatuh"))
    parser.add_argument("--url", default="ws://127.0.0.1:3001/ws/sensing")
    parser.add_argument("--token-file", type=Path, help="berkas berisi token API RuView (atau isi RUVIEW_API_TOKEN)")
    parser.add_argument("--ulang", type=int, default=4, help="jumlah ulangan tiap label (mode jatuh)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    token = args.token_file.read_text().strip() if args.token_file else os.environ.get("RUVIEW_API_TOKEN", "")
    rekam, stop, suara = Rekam(), threading.Event(), Penyuara()
    threading.Thread(target=_baca, args=(args.url, token, rekam, stop), daemon=True).start()
    time.sleep(3.0)
    if not rekam.contoh:
        print("Tidak ada pesan dari RuView. Periksa server, token, dan papan.")
        stop.set()
        return 1
    if args.mode == "posisi":
        tahap = []
        for nama, teks in STAGES:
            suara.bilang(f"Tahap berikutnya: {teks}. Mulai dalam tiga detik.", tunggu=True)
            time.sleep(COUNTDOWN_S)
            start = time.monotonic()
            suara.bilang("Mulai.")
            time.sleep(STAGE_S)
            tahap.append({"nama": nama, "mulai": start, "selesai": time.monotonic()})
        hasil = nilai_posisi(rekam, tahap)
    else:
        labels = jadwal(args.ulang)
        percobaan = []
        suara.bilang(f"Ada {len(labels)} percobaan. Siapkan matras. Mulai dalam lima detik.", tunggu=True)
        time.sleep(5.0)
        for i, label in enumerate(labels, 1):
            suara.bilang(f"Percobaan {i}. {INSTRUKSI[label]}.", tunggu=True)
            time.sleep(COUNTDOWN_S)
            go = time.monotonic()
            suara.bilang("Sekarang.")
            percobaan.append({"label": label, "go": go})
            time.sleep(WINDOW_S)
            suara.bilang("Selesai, diam.")
            time.sleep(REST_S)
        hasil = nilai_jatuh(rekam, percobaan)
    stop.set()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(hasil, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in hasil.items() if k != "percobaan"}, indent=2, ensure_ascii=False))
    suara.bilang("Uji selesai.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
