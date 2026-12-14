from sahabat.ai_ringkasan import MIN_BERTANDA, ringkas_ai


def item(i, kejadian, tanda="", diredam=False, ai=True):
    out = {"id": f"id{i}", "waktu": 1.0 + i, "jenis": "kekerasan", "kamera_nama": "K", "tanda": tanda, "catatan": "rahasia"}
    if ai:
        out["ai"] = {"kejadian": kejadian, "keyakinan": 0.9, "alasan": "x", "model": "m", "diredam": diredam, "waktu_habis": False}
    return out


def test_counts_and_cross_check_with_teacher_marks():
    items = [item(1, "kekerasan", "benar"), item(2, "bukan", "benar", diredam=True), item(3, "bukan", "keliru", diredam=True),
             item(4, "tidak_yakin", ""), item(5, "galat", "keliru"), item(6, "x", ai=False)]
    r = ringkas_ai(items)
    assert (r["total"], r["kekerasan"], r["bukan"], r["ragu"], r["galat"], r["diredam"]) == (5, 1, 2, 1, 1, 2)
    s = r["silang"]
    assert (s["nyata"], s["nyata_diredam"], s["keliru"], s["keliru_teredam"]) == (2, 1, 2, 1)
    assert s["bahaya"] is True and s["lolos_aturan"] is None and s["cukup_data"] is False      # belum cukup tanda guru


def test_rule_is_judged_only_with_enough_marked_events_and_both_kinds():
    good = [item(i, "kekerasan", "benar") for i in range(15)] + [item(100 + i, "bukan", "keliru", diredam=True) for i in range(6)] \
        + [item(200 + i, "kekerasan", "keliru") for i in range(4)]
    assert len(good) >= MIN_BERTANDA
    s = ringkas_ai(good)["silang"]
    assert s["cukup_data"] is True and s["lolos_aturan"] is True and s["bahaya"] is False
    lossy = good + [item(300, "bukan", "benar", diredam=True)]                          # 1 dari 16 kejadian benar diredam: 93,75%
    assert ringkas_ai(lossy)["silang"]["lolos_aturan"] is False and ringkas_ai(lossy)["silang"]["bahaya"] is True
    assert ringkas_ai([item(i, "kekerasan", "benar") for i in range(30)])["silang"]["lolos_aturan"] is None   # tanpa contoh keliru


def test_latest_list_is_capped_keeps_order_and_never_includes_teacher_notes():
    items = [item(i, "kekerasan") for i in range(50)]
    r = ringkas_ai(items, maks_terbaru=30)
    assert len(r["terbaru"]) == 30 and r["terbaru"][0]["id"] == "id0"
    assert "rahasia" not in str(r) and "catatan" not in r["terbaru"][0]
    assert ringkas_ai([])["total"] == 0 and ringkas_ai([])["silang"]["lolos_aturan"] is None
