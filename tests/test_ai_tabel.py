import csv
import json

from latih.ai_tabel import gabung, main, metrik, wilson


def row(label, kejadian, keyakinan=0.9):
    return {"label": label, "kejadian": kejadian, "keyakinan": keyakinan, "detik": 2.0, "biaya": 0.001}


def berkas(model="m1", pos_bukan=0, pos_kekerasan=20, neg_bukan=6, neg_kekerasan=4):
    rows = ([row("positif", "bukan")] * pos_bukan + [row("positif", "kekerasan")] * pos_kekerasan
            + [row("negatif", "bukan")] * neg_bukan + [row("negatif", "kekerasan")] * neg_kekerasan)
    return {model: {"ringkas": {}, "hasil": rows}, "_terpakai_dolar": 0.1}


def test_wilson_interval_matches_known_values_and_handles_edges():
    lo, hi = wilson(18, 20)
    assert abs(lo - 0.699) < 0.002 and abs(hi - 0.972) < 0.002
    assert wilson(0, 0) is None
    lo0, hi0 = wilson(0, 10)
    assert lo0 == 0.0 and 0.25 < hi0 < 0.30
    lo1, hi1 = wilson(10, 10)
    assert abs(hi1 - 1.0) < 1e-9 and 0.70 < lo1 < 0.75


def test_files_with_the_same_model_are_pooled_by_rows_not_by_averaging():
    pooled = gabung([berkas("m1", pos_kekerasan=10), berkas("m1", pos_kekerasan=10), berkas("m2")])
    assert len(pooled["m1"]) == 2 * 20 and set(pooled) == {"m1", "m2"}          # kunci "_terpakai_dolar" diabaikan
    m = metrik(pooled["m1"])
    assert m["positif"] == 20 and m["negatif"] == 20 and m["positif_tetap"] == 20 and m["teredam"] == 12


def test_table_output_has_intervals_the_rule_verdict_and_the_caveat(tmp_path, capsys):
    good = tmp_path / "a.json"
    good.write_text(json.dumps(berkas("model-bagus")), encoding="utf-8")
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps(berkas("model-buruk", pos_bukan=5, pos_kekerasan=15, neg_bukan=2, neg_kekerasan=8)), encoding="utf-8")
    out, csv_path = tmp_path / "t.md", tmp_path / "t.csv"
    assert main([str(good), str(bad), "--out", str(out), "--csv", str(csv_path)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "| model-bagus |" in text and "| model-buruk |" in text and "20/20 (100%;" in text
    good_row = next(line for line in text.splitlines() if line.startswith("| model-bagus"))
    bad_row = next(line for line in text.splitlines() if line.startswith("| model-buruk"))
    assert good_row.rstrip().endswith("| ya |") and bad_row.rstrip().endswith("| tidak |")
    assert "Wilson 95%" in text and "bukan kinerja di sekolah" in text
    rows = list(csv.reader(csv_path.open(encoding="utf-8")))
    assert rows[0][0] == "Model" and {r[0] for r in rows[1:]} == {"model-bagus", "model-buruk"}


def test_a_model_without_positive_or_negative_events_says_so_instead_of_inventing_a_rate(tmp_path):
    only_neg = {"m": {"ringkas": {}, "hasil": [row("negatif", "bukan")] * 3}}
    p = tmp_path / "x.json"
    p.write_text(json.dumps(only_neg), encoding="utf-8")
    out = tmp_path / "t.md"
    main([str(p), "--out", str(out)])
    line = next(l for l in out.read_text(encoding="utf-8").splitlines() if l.startswith("| m |"))
    assert "n/a" in line and "belum bisa dinilai" in line
