import json
import zipfile

import cv2
import numpy as np

from latih.ai_uji import pilih_frame, siapkan
from sahabat.riwayat import CLIP_DIR, LOG_FILE, META_FILE, OVERLAY_FILE, TIMES_FILE

RNG = np.random.default_rng(5)


def jpeg(h=120, w=160):
    ok, buf = cv2.imencode(".jpg", RNG.integers(0, 255, (h, w, 3), dtype=np.uint8))
    return buf.tobytes()


def person(cx=80.0, cy=40.0, head=True):
    kp, conf = np.zeros((17, 2)), np.zeros(17)
    if head:
        for i, (dx, dy) in enumerate([(0, 0), (-5, -5), (5, -5), (-10, -2), (10, -2)]):
            kp[i], conf[i] = (cx + dx, cy + dy), 0.9
    kp[5], kp[6], conf[5], conf[6] = (cx - 20, cy + 30), (cx + 20, cy + 30), 0.9, 0.9
    return {"id": 1, "kp": kp.tolist(), "conf": conf.tolist(), "warna": "green", "label": ""}


def write_clip(root, rec_id, overlay, kejadian_t=3.0):
    (root / CLIP_DIR).mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(root / CLIP_DIR / f"{rec_id}.zip", "w") as z:
        z.writestr(TIMES_FILE, "\n".join(f"{i * 0.5:.3f}" for i in range(len(overlay))))
        for i in range(len(overlay)):
            z.writestr(f"{i:05d}.jpg", jpeg())
        z.writestr(OVERLAY_FILE, json.dumps([None if o is None else {"orang": o, "skor": {}} for o in overlay]))
        z.writestr(META_FILE, json.dumps({"versi": 2, "lebar": 160, "tinggi": 120, "kejadian_t": kejadian_t}))


def write_log(root, rows):
    (root / LOG_FILE).write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def row(rec_id, tanda):
    return {"id": rec_id, "waktu": 1.0, "jenis": "kekerasan", "mode": "full", "orang": [1], "sumber": "aturan+suara",
            "klip": True, "kamera": "Kelas 7A", "kamera_nama": "Kelas 7A", "tanda": tanda, "catatan": "nama siswa"}


def test_frame_selection_spreads_around_the_event_without_repeats_and_clamps_to_the_clip():
    times = [i * 0.5 for i in range(14)]                       # 0 .. 6,5 detik
    picked = pilih_frame(times, 3.0, 6)
    assert picked == sorted(set(picked)) and len(picked) == 6
    assert times[picked[0]] >= 1.5 - 0.25 and times[picked[-1]] <= 5.5 + 0.25
    assert pilih_frame(times, 0.0, 4)[0] == 0 and pilih_frame(times, 99.0, 4)[-1] == len(times) - 1
    assert pilih_frame([], 1.0) == [] and len(pilih_frame([0.0], 0.0, 6)) == 1


def test_only_safe_anonymized_frames_are_written_and_nothing_identifying_leaks(tmp_path):
    src, out = tmp_path / "riwayat", tmp_path / "keluar"
    src.mkdir()
    overlay = [[person()], [person()], None, [person(), person(head=False, cx=30.0)], [person()], [person()],
               [{"id": 9, "kp": np.zeros((17, 2)).tolist(), "conf": np.zeros(17).tolist(), "warna": "out", "label": ""}],
               [person()]]
    write_clip(src, "a", overlay, kejadian_t=1.75)
    write_log(src, [row("a", "benar"), row("b", "")])
    result = siapkan(src, out, n=8)
    assert result["kejadian_siap"] == 1 and result["dilewati"]["belum_ditandai"] == 1
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    item = manifest["kejadian"][0]
    assert item["label"] == "positif" and item["dilewati"]["tanpa_kerangka"] == 1
    assert item["dilewati"]["orang_tak_tersamarkan"] == 1             # frame ber-orang tanpa titik tidak ditulis
    assert len(list((out / "a").glob("*.jpg"))) == item["frame"] < 8
    leaked = json.dumps(manifest) + "".join(p.name for p in out.rglob("*"))
    assert "nama siswa" not in leaked and "Kelas 7A" not in leaked


def test_event_with_no_safe_frame_writes_no_images(tmp_path):
    src, out = tmp_path / "riwayat", tmp_path / "keluar"
    src.mkdir()
    write_clip(src, "a", [None, None, None])
    write_log(src, [row("a", "keliru")])
    result = siapkan(src, out)
    assert result["kejadian_siap"] == 0 and result["dilewati"]["tanpa_frame_aman"] == 1
    assert not (out / "a").exists()
