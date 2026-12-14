"""Uji berjadwal sensor jatuh RuView: ukur posisi node dan ambang `fall_thresh` dengan angka.

    python -m latih.ruview_uji posisi [--url WS] [--token-file BERKAS] --out posisi.json
    python -m latih.ruview_uji jatuh  [--url WS] [--token-file BERKAS] [--ulang 4] [--label jatuh,lompat] --out jatuh-15000.json

Aba-aba lewat suara (perintah `say`, suara Indonesia bila ada) dan layar; Anda cukup mengikuti dan bergerak.

- `posisi`: lima tahap 30 detik, bergantian diam, jalan, diam, jalan (supaya drift tidak menempel pada satu kondisi), lalu
  diam di dekat node. Yang dinilai: apakah berjalan di antara node dan router menaikkan `motion_energy` dibanding diam,
  lewat uji permutasi (bukan sekadar membandingkan dua median, karena sinyalnya berisik). `presence_score` identik
  dengan `motion_energy`, jadi tidak dinilai terpisah.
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
STAGE_S = 30.0
PERMUTASI = 2000
# Bergantian diam dan jalan (ABAB) supaya drift dan efek urutan tidak menempel pada satu kondisi.
STAGES = (("diam", "diam, jauh dari jalur antara node dan router"),
          ("jalan", "berjalan bolak-balik di antara node dan router"),
          ("diam", "diam lagi, jauh dari jalur"),
          ("jalan", "berjalan bolak-balik di antara node dan router lagi"),
          ("dekat_node", "diam, berdiri di dekat node"))


def jadwal(ulang: int, seed: int = 1, pilih: list[str] | None = None) -> list[str]:
    """Urutan percobaan: tiap label (semua, atau hanya `pilih`) `ulang` kali, diacak supaya jatuh tidak selalu di awal atau akhir."""
    unknown = [label for label in (pilih or []) if label not in INSTRUKSI]
    if unknown:
        raise ValueError("Label tidak dikenal: " + ", ".join(unknown))
    labels = [label for label in (pilih or INSTRUKSI) for _ in range(ulang)]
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


def _beda_median(a: list[float], b: list[float]) -> float:
    return statistics.median(a) - statistics.median(b)


def uji_permutasi(jalan: list[float], diam: list[float], seed: int = 1) -> float:
    """p satu sisi bahwa median jalan > median diam hanya karena kebetulan (acak label, pasangan tetap)."""
    rng = random.Random(seed)
    asli = _beda_median(jalan, diam)
    semua, n, lebih = jalan + diam, len(jalan), 0
    for _ in range(PERMUTASI):
        rng.shuffle(semua)
        lebih += _beda_median(semua[:n], semua[n:]) >= asli
    return (lebih + 1) / (PERMUTASI + 1)


def nilai_posisi(rekam: Rekam, tahap: list[dict]) -> dict:
    """Gabungkan semua tahap sekelompok (diam, jalan, dekat_node) lalu uji apakah berjalan menaikkan sinyal.

    `motion_energy` dan `presence_score` dari RuView ternyata identik, jadi hanya satu sinyal ("gerak") yang dinilai."""
    kelompok: dict[str, list[dict]] = {}
    per_tahap = []
    for s in tahap:
        rows = rekam.jendela(s["mulai"], s["selesai"])
        kelompok.setdefault(s["grup"], []).extend(rows)
        per_tahap.append({"grup": s["grup"], "contoh": len(rows),
                          "gerak_median": round(statistics.median([r["gerak"] for r in rows]), 3) if rows else None})
    out: dict = {"per_tahap": per_tahap, "grup": {}}
    for grup, rows in kelompok.items():
        values = [r["gerak"] for r in rows]
        rssi = [r["rssi"] for r in rows if r["rssi"] is not None]
        out["grup"][grup] = {"contoh": len(rows),
                             "gerak_median": round(statistics.median(values), 3) if values else None,
                             "gerak_simpangan": round(statistics.pstdev(values), 3) if len(values) > 1 else None,
                             "rssi_median": statistics.median(rssi) if rssi else None}
    jalan = [r["gerak"] for r in kelompok.get("jalan", [])]
    diam = [r["gerak"] for r in kelompok.get("diam", [])]
    if len(jalan) >= 10 and len(diam) >= 10:
        p = uji_permutasi(jalan, diam)
        beda = _beda_median(jalan, diam)
        out["jalan_dibanding_diam"] = {
            "selisih_median": round(beda, 3), "p_satu_sisi": round(p, 4),
            "kesimpulan": ("jalan jelas menaikkan sinyal (posisi peka)" if p < 0.05 and beda > 0 else
                           "jalan justru lebih rendah dari diam (curiga: tahap tidak diikuti atau drift)" if beda < 0 and p > 0.95
                           else "tidak ada bukti jalan menaikkan sinyal (posisi kurang peka, atau uji terlalu berisik)")}
    out["mentah"] = [{"grup": s["grup"], "t": [round(r["t"] - s["mulai"], 1) for r in rekam.jendela(s["mulai"], s["selesai"])],
                      "gerak": [round(r["gerak"], 2) for r in rekam.jendela(s["mulai"], s["selesai"])]} for s in tahap]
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
    parser.add_argument("--label", help="pilih sebagian label, dipisah koma (mis. jatuh,duduk_cepat,lompat) untuk uji singkat")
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
        for grup, teks in STAGES:
            suara.bilang(f"Tahap berikutnya: {teks}. Mulai dalam tiga detik.", tunggu=True)
            time.sleep(COUNTDOWN_S)
            start = time.monotonic()
            suara.bilang("Mulai.")
            time.sleep(STAGE_S)
            tahap.append({"grup": grup, "mulai": start, "selesai": time.monotonic()})
        hasil = nilai_posisi(rekam, tahap)
    else:
        labels = jadwal(args.ulang, pilih=args.label.split(",") if args.label else None)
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
