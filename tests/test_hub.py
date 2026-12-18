"""Hub penyiaran status: isolasi antar sekolah, pembatasan laju, perubahan penting, dan penonton yang lambat."""
import asyncio

from cloud.hub import MAKS_ANTREAN, Hub


class Jam:
    t = 100.0

    def __call__(self):
        return self.t


def status(bar="aman", alarm=0, **extra):
    return {"ok": True, "bar": bar, "text": bar.upper(), "fps": 9.0, "people": 1, "slow": False, "alarm_seq": alarm,
            "slow_text": "", **extra}


def kosongkan(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def jalankan(coro_fn):
    return asyncio.run(coro_fn())


def test_viewer_gets_the_current_picture_and_then_updates():
    async def uji():
        hub = Hub(clock=Jam())
        hub.kamera_muncul(1, "cctv:1:0", "Kelas 7A", "cctv")
        q = hub.daftar_penonton(1)
        assert hub.snapshot(1) == [{"kunci": "cctv:1:0", "nama": "Kelas 7A", "jenis": "cctv", "status": None}]
        hub.status(1, "cctv:1:0", status())
        pesan = kosongkan(q)
        assert pesan[0]["tipe"] == "status" and pesan[0]["nama"] == "Kelas 7A" and pesan[0]["bar"] == "aman"
        assert hub.snapshot(1)[0]["status"]["bar"] == "aman"
    jalankan(uji)


def test_saved_mode_from_the_wifi_sensor_reaches_viewers_and_the_snapshot():
    async def uji():
        hub = Hub(clock=Jam())
        hub.kamera_muncul(1, "k", "Kelas 7A", "cctv")
        q = hub.daftar_penonton(1)
        kosongkan(q)
        hub.status(1, "k", status(hemat=True))
        assert kosongkan(q)[0]["hemat"] is True
        assert hub.snapshot(1)[0]["status"]["hemat"] is True
    jalankan(uji)


def test_a_school_never_sees_another_schools_cameras_or_status():
    async def uji():
        hub = Hub(clock=Jam())
        q_b = hub.daftar_penonton(2)
        hub.kamera_muncul(1, "cctv:1:0", "Rahasia A", "cctv")
        hub.status(1, "cctv:1:0", status("kekerasan", 1))
        assert kosongkan(q_b) == [] and hub.snapshot(2) == []
    jalankan(uji)


def test_routine_updates_are_throttled_but_important_changes_are_not():
    async def uji():
        jam = Jam()
        hub = Hub(clock=jam, jeda_s=0.5)
        hub.kamera_muncul(1, "k", "K", "cctv")
        q = hub.daftar_penonton(1)
        kosongkan(q)
        hub.status(1, "k", status())
        for _ in range(10):                                   # banjir pembaruan biasa dalam waktu yang sama
            hub.status(1, "k", status())
        assert len(kosongkan(q)) == 1
        jam.t += 0.6
        hub.status(1, "k", status())                          # sudah lewat jeda: diteruskan
        assert len(kosongkan(q)) == 1
        hub.status(1, "k", status("kekerasan"))               # bar berubah: seketika, walau belum lewat jeda
        hub.status(1, "k", status("kekerasan", alarm=1))      # alarm baru: seketika
        assert [m["bar"] for m in kosongkan(q)] == ["kekerasan", "kekerasan"]
    jalankan(uji)


def test_failed_frames_and_unknown_cameras_are_ignored():
    async def uji():
        hub = Hub(clock=Jam())
        hub.kamera_muncul(1, "k", "K", "cctv")
        q = hub.daftar_penonton(1)
        kosongkan(q)
        hub.status(1, "k", {"ok": False, "error": "gambar rusak"})
        hub.status(1, "tidak-ada", status())
        hub.status(9, "k", status())
        assert kosongkan(q) == [] and hub.snapshot(1)[0]["status"] is None
    jalankan(uji)


def test_removed_cameras_disappear_and_viewers_are_told():
    async def uji():
        hub = Hub(clock=Jam())
        hub.kamera_muncul(1, "k", "K", "cctv")
        q = hub.daftar_penonton(1)
        kosongkan(q)
        hub.kamera_hilang(1, "k")
        hub.kamera_hilang(1, "k")                             # dua kali tidak membuat pesan ganda
        assert kosongkan(q) == [{"tipe": "hilang", "kunci": "k"}] and hub.snapshot(1) == []
    jalankan(uji)


def test_a_slow_viewer_loses_old_messages_not_server_memory():
    async def uji():
        jam = Jam()
        hub = Hub(clock=jam, jeda_s=0)
        hub.kamera_muncul(1, "k", "K", "cctv")
        q = hub.daftar_penonton(1)
        for i in range(MAKS_ANTREAN + 50):
            hub.status(1, "k", status(alarm=i))
        assert q.qsize() == MAKS_ANTREAN
        assert kosongkan(q)[-1]["alarm_seq"] == MAKS_ANTREAN + 49          # yang terbaru yang bertahan
    jalankan(uji)


def test_viewer_bookkeeping():
    async def uji():
        hub = Hub(clock=Jam())
        a, b = hub.daftar_penonton(1), hub.daftar_penonton(1)
        assert hub.jumlah_penonton(1) == 2
        hub.lepas_penonton(1, a)
        hub.lepas_penonton(1, b)
        hub.lepas_penonton(1, b)
        assert hub.jumlah_penonton(1) == 0
    jalankan(uji)
