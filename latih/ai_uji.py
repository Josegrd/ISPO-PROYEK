"""Eksperimen pendapat kedua dari AI: siapkan gambar yang AKAN dikirim, supaya bisa diperiksa mata sebelum apa pun keluar.

    python -m latih.ai_uji siapkan [RIWAYAT] KELUAR [--tingkat kepala|tubuh] [--n 6] [--lebar 640]
    python -m latih.ai_uji probe [--model m1,m2,...]
    python -m latih.ai_uji nilai KELUAR --model m1,m2 [--anggaran 0.30] [--ambang 0.8] --out hasil.json

`probe` mengirim satu gambar sintetis kecil (tanpa orang sungguhan) ke tiap model untuk mengetahui mana yang menerima gambar.
`nilai` mengirim gambar tersamarkan hasil `siapkan` ke model AI, lalu menghitung berapa alarm keliru yang bisa diredam dan
berapa kejadian benar yang ikut hilang, per model, beserta waktu dan perkiraan biaya. Kunci dari ~/.config/sahabat/ai.key.
Pagar anggaran: berhenti bila perkiraan biaya melebihi `--anggaran` (dolar) atau melebihi sisa saldo.

Untuk tiap kejadian Riwayat yang sudah ditandai guru (benar, keliru, tindak) dan punya klip versi 2:
memilih `n` frame di sekitar kejadian, menyamarkan semua orang (sahabat.anonim) memakai titik tubuh di overlay.json,
mengecilkan gambar, lalu menulis `KELUAR/<id>/NN.jpg` dan `manifest.json`. Tidak ada panggilan jaringan di sini.

Aturan keselamatan:
- frame tanpa data kerangka tidak bisa disamarkan, jadi TIDAK ditulis;
- frame yang memuat orang tanpa titik cukup untuk disamarkan TIDAK ditulis;
- kejadian yang tidak punya satu pun frame aman dilewati dan dihitung di ringkasan.
Keluarannya tidak memuat nama kamera, waktu kejadian, atau catatan guru. Penyamaran hanya mencakup yang terdeteksi YOLO-pose:
periksa sendiri gambarnya, terutama orang kecil atau membelakangi di latar.

Gunakan hanya klip adegan terarah yang pemerannya menyetujui, bukan rekaman anak sekolah sungguhan.
"""
from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path

import cv2
import numpy as np

from sahabat.anonim import TINGKAT, jumlah_tak_tersamarkan, samarkan
from sahabat.config import DATA_DIR
from sahabat.riwayat import CLIP_DIR, META_FILE, OVERLAY_FILE, TIMES_FILE

from sahabat import ai_penilai
from .dari_riwayat import POSITIF, _records

# Harga dolar per 1 juta token (masuk, keluar), disalin dari daftar SumoPod yang diberikan pengguna; perkiraan saja.
HARGA = {
    "claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00), "gpt-5.6-luna": (0.20, 1.20),
    "gpt-5.4-mini": (0.75, 4.50), "gpt-4o-mini": (0.15, 0.60), "gemini/gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini/gemini-3.7-flash": (0.75, 3.75), "qwen3.8-flash": (0.15, 0.47),
}
KANDIDAT = tuple(HARGA)
LULUS_KEJADIAN_BENAR = 0.95          # aturan keputusan yang diusulkan: kejadian benar yang tetap berbunyi paling sedikit ini ...
LULUS_ALARM_KELIRU = 0.50            # ... dan alarm keliru yang teredam paling sedikit ini

SEBELUM_S, SESUDAH_S = 1.5, 2.5          # jendela frame di sekitar kejadian
JPEG_QUALITY = 80


def pilih_frame(waktu: list[float], kejadian_t: float, n: int = 6) -> list[int]:
    """Indeks `n` frame yang tersebar rata di [kejadian-1,5 dtk, kejadian+2,5 dtk], terjepit ke rentang klip, tanpa ulang."""
    if not waktu:
        return []
    lo, hi = max(waktu[0], kejadian_t - SEBELUM_S), min(waktu[-1], kejadian_t + SESUDAH_S)
    if hi < lo:
        lo = hi = min(max(kejadian_t, waktu[0]), waktu[-1])
    targets = np.linspace(lo, hi, max(1, n))
    arr = np.asarray(waktu)
    picked: list[int] = []
    for t in targets:
        i = int(np.abs(arr - t).argmin())
        if i not in picked:
            picked.append(i)
    return picked


def siapkan_klip(clip: Path, tingkat: str, n: int, lebar: int) -> tuple[list[bytes], dict]:
    """Frame JPEG tersamarkan dari satu klip, dan hitungan frame yang dilewati beserta alasannya."""
    skipped = {"tanpa_kerangka": 0, "orang_tak_tersamarkan": 0, "gagal_baca": 0}
    with zipfile.ZipFile(clip) as z:
        names = set(z.namelist())
        if OVERLAY_FILE not in names or META_FILE not in names:
            return [], {"klip_tanpa_kerangka": 1}
        times = [float(x) for x in z.read(TIMES_FILE).decode("ascii").split()]
        overlay = json.loads(z.read(OVERLAY_FILE))
        meta = json.loads(z.read(META_FILE))
        out: list[bytes] = []
        for i in pilih_frame(times, float(meta.get("kejadian_t", 0.0)), n):
            frame_overlay = overlay[i] if i < len(overlay) else None
            if frame_overlay is None:
                skipped["tanpa_kerangka"] += 1
                continue
            image = cv2.imdecode(np.frombuffer(z.read(f"{i:05d}.jpg"), np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                skipped["gagal_baca"] += 1
                continue
            people = frame_overlay.get("orang", [])
            if jumlah_tak_tersamarkan(people, tingkat):
                skipped["orang_tak_tersamarkan"] += 1
                continue
            safe = samarkan(image, people, tingkat)
            if safe.shape[1] > lebar:
                safe = cv2.resize(safe, (lebar, round(safe.shape[0] * lebar / safe.shape[1])), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", safe, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            if ok:
                out.append(buf.tobytes())
    return out, skipped


def siapkan(riwayat: Path, keluar: Path, tingkat: str = "kepala", n: int = 6, lebar: int = 640) -> dict:
    keluar.mkdir(parents=True, exist_ok=True)
    manifest, ringkas = [], {"belum_ditandai": 0, "tanpa_klip": 0, "tanpa_frame_aman": 0}
    for rec in _records(riwayat):
        if rec["tanda"] not in POSITIF + ("keliru",):
            ringkas["belum_ditandai"] += 1
            continue
        clip = riwayat / CLIP_DIR / f"{rec['id']}.zip"
        if not clip.is_file():
            ringkas["tanpa_klip"] += 1
            continue
        frames, skipped = siapkan_klip(clip, tingkat, n, lebar)
        if not frames:
            ringkas["tanpa_frame_aman"] += 1
            manifest.append({"id": rec["id"], "frame": 0, "dilewati": skipped})
            continue
        folder = keluar / rec["id"]
        folder.mkdir(exist_ok=True)
        for k, data in enumerate(frames):
            (folder / f"{k:02d}.jpg").write_bytes(data)
        manifest.append({"id": rec["id"], "jenis": rec["jenis"], "tanda": rec["tanda"],
                         "label": "positif" if rec["tanda"] in POSITIF else "negatif", "frame": len(frames),
                         "dilewati": skipped})
    (keluar / "manifest.json").write_text(json.dumps({"tingkat": tingkat, "kejadian": manifest, "ringkas": ringkas},
                                                     indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    siap = [m for m in manifest if m["frame"]]
    return {"kejadian_siap": len(siap), "frame_total": sum(m["frame"] for m in siap), "dilewati": ringkas}


def biaya(model: str, token_masuk: int, token_keluar: int) -> float:
    masuk, keluar = HARGA.get(model, (0.0, 0.0))
    return (token_masuk * masuk + token_keluar * keluar) / 1_000_000


def saldo(kunci: str, url: str = ai_penilai.URL_BAWAAN) -> float | None:
    """Sisa anggaran kunci (dolar) dari /v2/user/info; None bila tidak bisa dibaca."""
    import httpx
    try:
        info = httpx.get(url.rsplit("/v1", 1)[0] + "/v2/user/info", headers={"Authorization": "Bearer " + kunci},
                         timeout=15.0).json()
        return round(float(info["max_budget"]) - float(info["spend"]), 4)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def warna_ok(teks: str) -> bool:
    return any(kata in (teks or "").lower() for kata in ("oranye", "orange", "jingga"))


def gambar_probe() -> bytes:
    canvas = np.zeros((240, 320, 3), np.uint8)
    canvas[:] = (0, 128, 255)                                    # BGR: oranye
    for cx in (100, 220):                                        # dua orang-kerangka sederhana
        cv2.circle(canvas, (cx, 70), 18, (0, 0, 0), 3)
        cv2.line(canvas, (cx, 88), (cx, 170), (0, 0, 0), 3)
        cv2.line(canvas, (cx - 35, 120), (cx + 35, 120), (0, 0, 0), 3)
        cv2.line(canvas, (cx, 170), (cx - 25, 220), (0, 0, 0), 3)
        cv2.line(canvas, (cx, 170), (cx + 25, 220), (0, 0, 0), 3)
    return cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


def probe(models: list[str], kunci: str) -> list[dict]:
    content = ai_penilai.isi_gambar([gambar_probe()], "Jawab satu kata saja: apa warna latar gambar ini?")
    out = []
    for model in models:
        try:
            text, tin, tout, secs = ai_penilai.panggil(model, content, kunci)
            out.append({"model": model, "ok": True, "paham_gambar": warna_ok(text), "jawaban": text.strip()[:40],
                        "detik": round(secs, 1), "biaya": round(biaya(model, tin, tout), 6)})
        except Exception as exc:                                  # satu model gagal tidak boleh menghentikan yang lain
            out.append({"model": model, "ok": False, "paham_gambar": False, "galat": type(exc).__name__})
    return out


def ringkas(hasil: list[dict], ambang: float = ai_penilai.AMBANG_REDAM) -> dict:
    """Metrik satu model dari daftar {label, kejadian, keyakinan, detik, biaya}."""
    def redam(h: dict) -> bool:
        return ai_penilai.keputusan(ai_penilai.Jawaban(h["kejadian"], h["keyakinan"]), ambang) == "redam"
    pos = [h for h in hasil if h["label"] == "positif"]
    neg = [h for h in hasil if h["label"] == "negatif"]
    hilang = sum(redam(h) for h in pos)
    teredam = sum(redam(h) for h in neg)
    detik = sorted(h["detik"] for h in hasil if h["kejadian"] != "galat")
    out = {"kejadian": len(hasil), "positif": len(pos), "negatif": len(neg),
           "kejadian_benar_hilang": f"{hilang}/{len(pos)}", "alarm_keliru_teredam": f"{teredam}/{len(neg)}",
           "ragu": sum(h["kejadian"] == "tidak_yakin" for h in hasil), "galat": sum(h["kejadian"] == "galat" for h in hasil),
           "detik_median": round(detik[len(detik) // 2], 1) if detik else None,
           "detik_p95": round(detik[min(len(detik) - 1, int(0.95 * len(detik)))], 1) if detik else None,
           "biaya_total": round(sum(h["biaya"] for h in hasil), 5)}
    if pos and neg:
        out["lulus_aturan_keputusan"] = bool((1 - hilang / len(pos)) >= LULUS_KEJADIAN_BENAR
                                             and teredam / len(neg) >= LULUS_ALARM_KELIRU)
    return out


def nilai(folder: Path, models: list[str], kunci: str, anggaran: float, ambang: float) -> dict:
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    items = [m for m in manifest["kejadian"] if m.get("frame") and m.get("jenis") == "kekerasan"]
    sisa = saldo(kunci)
    if sisa is not None and sisa < anggaran:
        raise SystemExit(f"Sisa saldo ${sisa} lebih kecil dari anggaran ${anggaran}; turunkan --anggaran atau isi saldo.")
    out, terpakai = {}, 0.0
    for model in models:
        rows = []
        for m in items:
            if terpakai >= anggaran:
                break
            frames = [p.read_bytes() for p in sorted((folder / m["id"]).glob("*.jpg"))]
            j = ai_penilai.tanya(frames, model, kunci)
            cost = biaya(model, j.token_masuk, j.token_keluar)
            terpakai += cost
            rows.append({"id": m["id"], "label": m["label"], "kejadian": j.kejadian, "keyakinan": j.keyakinan,
                         "alasan": j.alasan, "detik": j.detik, "biaya": cost})
        out[model] = {"ringkas": ringkas(rows, ambang), "hasil": rows}
    out["_terpakai_dolar"] = round(terpakai, 5)
    out["_anggaran_habis"] = terpakai >= anggaran
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("siapkan", "probe", "nilai"))
    parser.add_argument("paths", nargs="*", type=Path, metavar="[RIWAYAT] KELUAR")
    parser.add_argument("--model", help="model dipisah koma (bawaan: semua kandidat untuk probe)")
    parser.add_argument("--anggaran", type=float, default=0.30, help="batas perkiraan biaya (dolar) untuk mode nilai")
    parser.add_argument("--ambang", type=float, default=ai_penilai.AMBANG_REDAM)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--tingkat", choices=TINGKAT, default="kepala")
    parser.add_argument("--n", type=int, default=6)
    parser.add_argument("--lebar", type=int, default=640)
    args = parser.parse_args(argv)
    if args.mode in ("probe", "nilai"):
        kunci = ai_penilai.baca_kunci()
        if kunci is None:
            parser.error("kunci API tidak ditemukan di ~/.config/sahabat/ai.key")
        models = args.model.split(",") if args.model else list(KANDIDAT)
        if args.mode == "probe":
            for row in probe(models, kunci):
                print(json.dumps(row, ensure_ascii=False))
            return 0
        if not args.paths or not args.out:
            parser.error("mode nilai butuh FOLDER (hasil siapkan) dan --out")
        result = nilai(args.paths[0], models, kunci, args.anggaran, args.ambang)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps({k: (v["ringkas"] if isinstance(v, dict) and "ringkas" in v else v) for k, v in result.items()},
                         indent=2, ensure_ascii=False))
        return 0
    if len(args.paths) > 2:
        parser.error("paling banyak dua jalur: [RIWAYAT] KELUAR")
    riwayat, keluar = (DATA_DIR / "riwayat", args.paths[0]) if len(args.paths) == 1 else args.paths
    print(json.dumps(siapkan(riwayat, keluar, args.tingkat, args.n, args.lebar), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
