import json

import httpx

from latih.ai_uji import biaya, gambar_probe, ringkas, warna_ok
from sahabat import ai_penilai
from sahabat.ai_penilai import Jawaban, baca_kunci, keputusan, parse_jawaban, tanya


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def reply(content, usage=(100, 20)):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                     "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}})


def test_valid_json_is_parsed_even_with_text_around_it_and_values_are_clamped():
    assert parse_jawaban('Berikut: {"kejadian": "kekerasan", "keyakinan": 1.7, "alasan": "memukul"} selesai') == \
        ("kekerasan", 1.0, "memukul")
    assert parse_jawaban('{"kejadian": "bukan", "keyakinan": "tinggi"}') == ("bukan", 0.0, "")
    for bad in ("", "tidak ada json", '{"kejadian": "mungkin"}', "{rusak", None):
        assert parse_jawaban(bad)[0] == "tidak_yakin"
    assert len(parse_jawaban(json.dumps({"kejadian": "bukan", "keyakinan": 0.9, "alasan": "x" * 999}))[2]) == 300


def test_alarm_is_suppressed_only_when_ai_is_confident_it_is_not_violence():
    assert keputusan(Jawaban("bukan", 0.85)) == "redam"
    assert keputusan(Jawaban("bukan", 0.79)) == "bunyi"                 # kurang yakin
    for other in (Jawaban("kekerasan", 0.99), Jawaban("tidak_yakin", 0.99), Jawaban("galat")):
        assert keputusan(other) == "bunyi"                              # bila ragu, bunyikan
    assert keputusan(Jawaban("bukan", 0.7), ambang=0.6) == "redam"


def test_request_carries_images_and_key_and_answer_is_read():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return reply('{"kejadian": "bukan", "keyakinan": 0.9, "alasan": "saling merangkul"}')

    j = tanya([b"\xff\xd8abc", b"\xff\xd8def"], "claude-haiku-5-5", "kunci-uji", client=client(handler))
    assert (j.kejadian, j.keyakinan, j.token_masuk, j.token_keluar) == ("bukan", 0.9, 100, 20)
    content = seen["body"]["messages"][0]["content"]
    assert seen["auth"] == "Bearer kunci-uji" and len([c for c in content if c["type"] == "image_url"]) == 2
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert seen["body"]["temperature"] == 0


def test_model_that_rejects_temperature_is_retried_with_completion_token_limit():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        return httpx.Response(400, json={"error": "unsupported parameter"}) if "temperature" in body else \
            reply('{"kejadian": "kekerasan", "keyakinan": 0.9, "alasan": "mendorong"}')

    j = tanya([b"x"], "model-tolak-suhu", "k", client=client(handler))
    assert j.kejadian == "kekerasan" and len(bodies) == 3 and "max_completion_tokens" in bodies[2]


def test_thinking_is_turned_off_first_and_dropped_for_models_that_reject_it():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": "unknown parameter"})
        return reply('{"kejadian": "bukan", "keyakinan": 0.9, "alasan": "tos"}')

    http = client(handler)
    assert tanya([b"x"], "model-tanpa-pikir", "k", client=http).kejadian == "bukan"
    assert bodies[0]["reasoning_effort"] == "none" and "reasoning_effort" not in bodies[1] and len(bodies) == 2
    assert tanya([b"x"], "model-tanpa-pikir", "k", client=http).kejadian == "bukan"
    assert len(bodies) == 3 and "reasoning_effort" not in bodies[2]          # cara yang berhasil diingat: tidak 400 lagi


def test_answer_cut_off_by_token_limit_is_a_failure_not_a_verdict():
    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}],
                                         "usage": {"prompt_tokens": 1880, "completion_tokens": 500}})

    j = tanya([b"x"], "model-pikir-panjang", "k", client=client(handler))
    assert j.kejadian == "galat" and j.galat == "ValueError"


def test_failures_never_raise_and_never_leak_the_key():
    j500 = tanya([b"x"], "m", "RAHASIA-123", client=client(lambda r: httpx.Response(500, text="RAHASIA-123 gagal")))
    assert j500.kejadian == "galat" and "RAHASIA" not in repr(j500)
    boom = tanya([b"x"], "m", "RAHASIA-123", client=client(lambda r: (_ for _ in ()).throw(httpx.ConnectError("mati"))))
    assert boom.kejadian == "galat" and boom.galat == "ConnectError"
    empty = tanya([b"x"], "m", "k", client=client(lambda r: httpx.Response(200, json={"choices": []})))
    assert empty.kejadian == "galat"
    assert tanya([b"x"], "m", "k", client=client(lambda r: reply("bukan json"))).kejadian == "tidak_yakin"


def test_key_file_is_read_stripped_and_missing_or_empty_gives_none(tmp_path):
    f = tmp_path / "ai.key"
    assert baca_kunci(f) is None
    f.write_text("  sk-abc\n", encoding="utf-8")
    assert baca_kunci(f) == "sk-abc"
    f.write_text("\n", encoding="utf-8")
    assert baca_kunci(f) is None
    f.write_text("sk-env", encoding="utf-8")
    assert baca_kunci(env={"SAHABAT_AI_KEY_FILE": str(f)}) == "sk-env"


def test_metrics_count_lost_true_events_and_suppressed_false_alarms_and_apply_the_acceptance_rule():
    def row(label, kejadian, keyakinan=0.9, detik=2.0):
        return {"label": label, "kejadian": kejadian, "keyakinan": keyakinan, "detik": detik, "biaya": 0.001}
    good = [row("positif", "kekerasan")] * 20 + [row("negatif", "bukan")] * 6 + [row("negatif", "kekerasan")] * 4
    out = ringkas(good)
    assert out["kejadian_benar_hilang"] == "0/20" and out["alarm_keliru_teredam"] == "6/10"
    assert out["lulus_aturan_keputusan"] is True and out["biaya_total"] == 0.03
    lossy = [row("positif", "bukan")] * 2 + [row("positif", "kekerasan")] * 18 + [row("negatif", "bukan")] * 10
    assert ringkas(lossy)["lulus_aturan_keputusan"] is False              # 2/20 kejadian benar hilang melanggar 95%
    unsure = [row("positif", "tidak_yakin")] * 5 + [row("negatif", "galat")] * 5
    summary = ringkas(unsure)
    assert summary["ragu"] == 5 and summary["galat"] == 5 and summary["lulus_aturan_keputusan"] is False


def test_probe_image_is_a_valid_small_jpeg_and_color_check_accepts_indonesian_and_english():
    data = gambar_probe()
    assert data[:2] == b"\xff\xd8" and len(data) < 20_000
    assert warna_ok("Oranye") and warna_ok("orange.") and warna_ok("jingga") and not warna_ok("biru")


def test_cost_estimate_uses_the_price_table_and_unknown_models_cost_nothing():
    assert abs(biaya("claude-haiku-5-5", 3500, 100) - (3500 * 0.10 + 100 * 0.50) / 1e6) < 1e-12
    assert biaya("model-asing", 10_000, 10_000) == 0.0
