import json
import zipfile

import numpy as np

from latih.dari_riwayat import export, main
from latih.putar import PoseTrace
from sahabat.riwayat import CLIP_DIR, LOG_FILE, META_FILE, OVERLAY_FILE, TIMES_FILE


def person(pid, x, warna="green", conf=0.9):
    kp = [[x + i, 100.0 + 2 * i] for i in range(17)]
    return {"id": pid, "kp": kp, "conf": [conf] * 17, "warna": warna, "label": ""}


def write_clip(root, rec_id, frames, overlay=True):
    (root / CLIP_DIR).mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(root / CLIP_DIR / f"{rec_id}.zip", "w") as z:
        z.writestr(TIMES_FILE, "\n".join(f"{i * 0.1:.3f}" for i in range(len(frames))))
        for i in range(len(frames)):
            z.writestr(f"{i:05d}.jpg", b"jpg")
        if overlay:
            z.writestr(OVERLAY_FILE, json.dumps([None if f is None else {"orang": f, "skor": {}} for f in frames]))
            z.writestr(META_FILE, json.dumps({"versi": 2, "lebar": 640, "tinggi": 480, "kejadian_t": 0.2,
                                              "orang": [1], "zona": None}))


def write_log(root, rows):
    (root / LOG_FILE).write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def row(rec_id, tanda, jenis="kekerasan"):
    return {"id": rec_id, "waktu": 1.0, "jenis": jenis, "mode": "full", "orang": [1], "sumber": "model",
            "klip": True, "kamera": "c1", "kamera_nama": "", "tanda": tanda, "catatan": "nama siswa"}


def test_marked_events_become_labelled_traces_and_unmarked_are_skipped(tmp_path):
    src, out = tmp_path / "riwayat", tmp_path / "keluar"
    src.mkdir()
    frames = [[person(1, 10.0), person(2, 50.0, warna="out")], None, [person(1, 12.0)]]
    for rec_id in ("a", "b", "c", "d", "e"):
        write_clip(src, rec_id, frames, overlay=rec_id != "d")
    write_log(src, [row("a", "benar"), row("b", "keliru", "jatuh"), row("c", ""), row("d", "tindak"),
                    row("gone", "benar")])
    result = export(src, out)
    assert result == {"diekspor": 2, "positif": 1, "negatif": 1,
                      "dilewati": {"belum_ditandai": 1, "tanpa_klip": 1, "tanpa_kerangka": 1}}
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))["kejadian"]
    assert [(m["id"], m["label"], m["jenis"], m["frame"]) for m in manifest] == [
        ("a", "positif", "kekerasan", 3), ("b", "negatif", "jatuh", 3)]
    assert "catatan" not in json.dumps(manifest) and "siswa" not in json.dumps(manifest)
    trace = PoseTrace.load(out / "a.npz")
    assert (trace.frame_h, trace.frame_w) == (480, 640)
    assert [len(p) for p in trace.people] == [1, 0, 1]            # orang di luar zona dan frame kosong
    assert np.allclose(trace.t, [0.0, 0.1, 0.2])
    p = trace.people[0][0]
    assert p.track_id == 1 and p.kp.shape == (17, 2) and p.box == (10.0, 100.0, 26.0, 132.0)


def test_export_never_modifies_source_and_is_repeatable(tmp_path):
    src, out = tmp_path / "riwayat", tmp_path / "keluar"
    src.mkdir()
    write_clip(src, "a", [[person(1, 10.0)]])
    write_log(src, [row("a", "benar")])
    before = {p.name: p.read_bytes() for p in src.rglob("*") if p.is_file()}
    export(src, out)
    export(src, out)
    assert {p.name: p.read_bytes() for p in src.rglob("*") if p.is_file()} == before
    assert sorted(p.name for p in out.iterdir()) == ["a.npz", "manifest.json"]


def test_missing_history_and_cli(tmp_path, capsys):
    assert export(tmp_path / "tidak-ada", tmp_path / "k")["diekspor"] == 0
    assert main([str(tmp_path / "tidak-ada"), str(tmp_path / "k2")]) == 0
    assert '"diekspor": 0' in capsys.readouterr().out
