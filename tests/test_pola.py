from datetime import datetime, timezone

from sahabat.pola import analisis


def rec(day, hour, jenis="kekerasan", kamera="c1", nama="Kelas 7A", tanda=""):
    t = datetime(2026, 12, day, hour, 15, tzinfo=timezone.utc).timestamp()
    return {"waktu": t, "jenis": jenis, "kamera": kamera, "kamera_nama": nama, "tanda": tanda}


def test_repeated_slot_across_days_is_reported():
    out = analisis([rec(1, 10), rec(2, 10), rec(3, 10), rec(3, 14)], tz=timezone.utc)
    (point,) = out["titik_rawan"]
    assert (point["kamera"], point["jam"], point["jumlah"], point["hari"]) == ("c1", 10, 3, 3)
    assert out["per_jam"][10] == 3 and out["per_jam"][14] == 1
    assert any("10.00" in line and "Kelas 7A" in line for line in out["teks"])
    assert out["teks"][-1].startswith("Ini indikasi")


def test_same_day_burst_is_not_a_pattern():
    out = analisis([rec(1, 10), rec(1, 10), rec(1, 10)], tz=timezone.utc)
    assert out["titik_rawan"] == [] and out["teks"] == []


def test_false_alarms_marked_by_teacher_are_excluded():
    rows = [rec(1, 10), rec(2, 10), rec(3, 10, tanda="keliru")]
    out = analisis(rows, tz=timezone.utc)
    assert out["total"] == 3 and out["nyata"] == 2 and out["titik_rawan"] == []


def test_false_alarm_rate_needs_enough_marked_events():
    few = [rec(1, 9, tanda="keliru") for _ in range(4)]
    assert analisis(few, tz=timezone.utc)["kamera"][0]["laju_keliru"] is None
    many = [rec(1, 9, tanda="keliru") for _ in range(4)] + [rec(2, 9, tanda="benar")]
    out = analisis(many, tz=timezone.utc)
    assert out["kamera"][0]["laju_keliru"] == 0.8
    assert any("alarm keliru" in line for line in out["teks"])


def test_cameras_are_separated_and_empty_history_is_quiet():
    out = analisis([rec(1, 8, kamera="a"), rec(1, 8, kamera="b")], tz=timezone.utc)
    assert [k["kamera"] for k in out["kamera"]] == ["a", "b"]
    empty = analisis([], tz=timezone.utc)
    assert empty["total"] == 0 and empty["teks"] == [] and empty["per_hari"] == [0] * 7
