"""Lapisan data cloud: akun, sesi, pairing seperti TV, kejadian idempoten, dan isolasi antar sekolah."""
import pytest

from cloud.store import PAIRING_S, SESI_S, CloudError, Toko, cek_sandi, hash_sandi


class Jam:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def jam():
    return Jam()


@pytest.fixture
def toko(tmp_path, jam):
    t = Toko(tmp_path / "cloud.db", clock=jam)
    yield t
    t.tutup()


def masuk(toko, nama="SMP 29", email="guru@a.id", sandi="sandi-panjang-1"):
    toko.daftar_sekolah(nama, email, sandi)
    return toko.pengguna_dari_token(toko.masuk(email, sandi))


def pasang(toko, pengguna, nama="Kelas 7A"):
    kode, rahasia = toko.pairing_mulai(nama)
    toko.pairing_klaim(pengguna, kode)
    return toko.perangkat_dari_token(toko.pairing_cek(kode, rahasia)["token"])


def kejadian(id_="k1", **extra):
    return {"id": id_, "waktu": 1_800_000_100.0, "jenis": "jatuh", "kamera_nama": "Kelas 7A", "skor": 0.93, **extra}


def test_password_hash_is_salted_and_verifiable():
    a, b = hash_sandi("rahasia-panjang"), hash_sandi("rahasia-panjang")
    assert a != b and cek_sandi("rahasia-panjang", a) and not cek_sandi("salah", a) and not cek_sandi("x", "rusak")


@pytest.mark.parametrize("sekolah,email,sandi", [("", "a@b.id", "sandi-panjang-1"), ("S", "bukan-email", "sandi-panjang-1"),
                                                  ("S", "a@b.id", "pendek"), (None, "a@b.id", "sandi-panjang-1")])
def test_registration_rejects_bad_input(toko, sekolah, email, sandi):
    with pytest.raises(CloudError):
        toko.daftar_sekolah(sekolah, email, sandi)


def test_duplicate_email_is_refused_and_login_is_case_insensitive(toko):
    toko.daftar_sekolah("A", "Guru@A.id", "sandi-panjang-1")
    with pytest.raises(CloudError, match="sudah terdaftar"):
        toko.daftar_sekolah("B", "guru@a.id", "sandi-panjang-1")
    assert toko.masuk("GURU@a.id", "sandi-panjang-1")


def test_wrong_password_unknown_email_and_bad_types_give_no_token(toko):
    toko.daftar_sekolah("A", "guru@a.id", "sandi-panjang-1")
    assert toko.masuk("guru@a.id", "salah") is None and toko.masuk("tidak@ada.id", "x") is None
    assert toko.masuk(None, None) is None and toko.masuk("guru@a.id", 123) is None


def test_session_expires_and_logout_ends_it(toko, jam):
    toko.daftar_sekolah("A", "guru@a.id", "sandi-panjang-1")
    token = toko.masuk("guru@a.id", "sandi-panjang-1")
    assert toko.pengguna_dari_token(token)["peran"] == "admin"
    toko.keluar(token)
    assert toko.pengguna_dari_token(token) is None
    token = toko.masuk("guru@a.id", "sandi-panjang-1")
    jam.t += SESI_S + 1
    assert toko.pengguna_dari_token(token) is None and toko.pengguna_dari_token("") is None and toko.pengguna_dari_token(None) is None


def test_pairing_flow_gives_the_token_exactly_once(toko):
    guru = masuk(toko)
    kode, rahasia = toko.pairing_mulai("Kelas 7A")
    assert len(kode) == 8 and toko.pairing_cek(kode, rahasia) == {"status": "menunggu"}
    assert toko.pairing_klaim(guru, kode[:4].lower() + "-" + kode[4:]) == "Kelas 7A"      # huruf kecil dan tanda hubung tak masalah
    hasil = toko.pairing_cek(kode, rahasia)
    assert hasil["status"] == "siap" and hasil["sekolah"] == "SMP 29"
    assert toko.perangkat_dari_token(hasil["token"])["nama"] == "Kelas 7A"
    with pytest.raises(CloudError):                          # kode yang sudah dipakai tidak bisa menarik token lagi
        toko.pairing_cek(kode, rahasia)


def test_pairing_needs_the_devices_own_secret(toko):
    guru = masuk(toko)
    kode, rahasia = toko.pairing_mulai()
    toko.pairing_klaim(guru, kode)
    with pytest.raises(CloudError):
        toko.pairing_cek(kode, "tebakan")                    # orang lain yang tahu kode saja tidak bisa mengambil token
    assert toko.pairing_cek(kode, rahasia)["status"] == "siap"


def test_pairing_code_expires_and_cannot_be_claimed_twice(toko, jam):
    guru = masuk(toko)
    kode, rahasia = toko.pairing_mulai()
    toko.pairing_klaim(guru, kode)
    with pytest.raises(CloudError):
        toko.pairing_klaim(masuk(toko, "SMP B", "b@b.id"), kode)      # sudah diklaim sekolah lain: ditolak
    jam.t += PAIRING_S + 1
    assert toko.pairing_cek(kode, rahasia) == {"status": "kedaluwarsa"}
    with pytest.raises(CloudError):
        toko.pairing_klaim(guru, "ABCDEFGH")


def test_revoked_device_loses_access_and_other_schools_cannot_revoke(toko):
    guru = masuk(toko)
    pasang(toko, guru)
    perangkat = toko.daftar_perangkat(guru["sekolah_id"])[0]
    assert not toko.cabut_perangkat(999, perangkat["id"])               # sekolah lain tidak bisa mencabut
    assert toko.cabut_perangkat(guru["sekolah_id"], perangkat["id"])
    assert toko.daftar_perangkat(guru["sekolah_id"])[0]["dicabut"] == 1


def test_revoked_device_token_is_no_longer_accepted(toko):
    guru = masuk(toko)
    kode, rahasia = toko.pairing_mulai()
    toko.pairing_klaim(guru, kode)
    token = toko.pairing_cek(kode, rahasia)["token"]
    assert toko.perangkat_dari_token(token)
    toko.cabut_perangkat(guru["sekolah_id"], toko.daftar_perangkat(guru["sekolah_id"])[0]["id"])
    assert toko.perangkat_dari_token(token) is None


def test_events_are_idempotent_and_listed_newest_first(toko):
    guru = masuk(toko)
    dev = pasang(toko, guru)
    assert toko.simpan_kejadian(dev, kejadian("k1")) is True
    assert toko.simpan_kejadian(dev, kejadian("k1")) is False             # pengiriman ulang tidak menggandakan
    toko.simpan_kejadian(dev, kejadian("k2", waktu=1_800_000_500.0, jenis="kekerasan", tanda="benar", ai={"kejadian": "kekerasan"}))
    rows = toko.daftar_kejadian(guru["sekolah_id"])
    assert [r["id"] for r in rows] == ["k2", "k1"] and rows[0]["ai"] == {"kejadian": "kekerasan"} and rows[0]["ada_klip"] is False
    assert rows[0]["perangkat"] == "Kelas 7A"


@pytest.mark.parametrize("ubah", [{"id": "../x"}, {"id": ""}, {"waktu": "kemarin"}, {"waktu": True}, {"waktu": -1}, {"jenis": "api"},
                                   {"tanda": "mungkin"}, {"skor": 2}, {"skor": True}, {"catatan": "x" * 301}, {"kamera_nama": "a\nb"},
                                   {"ai": "teks"}, {"ai": {"x": "y" * 3000}}])
def test_bad_event_fields_are_refused(toko, ubah):
    dev = pasang(toko, masuk(toko))
    with pytest.raises(CloudError):
        toko.simpan_kejadian(dev, kejadian(**ubah))


def test_non_dict_event_is_refused(toko):
    dev = pasang(toko, masuk(toko))
    with pytest.raises(CloudError):
        toko.simpan_kejadian(dev, "bukan dict")


def test_one_school_never_sees_anothers_events_or_devices(toko):
    a, b = masuk(toko), masuk(toko, "SMP B", "b@b.id")
    toko.simpan_kejadian(pasang(toko, a), kejadian("rahasia-a"))
    assert toko.daftar_kejadian(b["sekolah_id"]) == [] and toko.daftar_perangkat(b["sekolah_id"]) == []
    assert [r["id"] for r in toko.daftar_kejadian(a["sekolah_id"])] == ["rahasia-a"]


def test_browser_device_is_created_once_and_its_token_is_unusable(toko):
    guru = masuk(toko)
    a = toko.perangkat_browser(guru["sekolah_id"])
    b = toko.perangkat_browser(guru["sekolah_id"])
    assert a == b and a["nama"] == "Browser" and len(toko.daftar_perangkat(guru["sekolah_id"])) == 1
    assert toko.perangkat_dari_token("browser:" + "0" * 16) is None and toko.perangkat_dari_token("") is None


def test_school_settings_validate_types_and_ranges(toko):
    guru = masuk(toko)
    sid = guru["sekolah_id"]
    assert toko.sekolah(sid) == {"id": sid, "nama": "SMP 29", "unggah_klip": False, "samarkan_klip": False, "retensi_hari": 30,
                                "ai_aktif": False, "rekam_suara": False, "alarm_otomatis": False, "bahasa": "id", "zona_waktu": "Asia/Jakarta"}
    assert toko.atur_sekolah(sid, retensi_hari=90)["retensi_hari"] == 90
    for buruk in ({"unggah_klip": 1}, {"samarkan_klip": "ya"}, {"retensi_hari": 0}, {"retensi_hari": 366}, {"retensi_hari": 1.5}):
        with pytest.raises(CloudError):
            toko.atur_sekolah(sid, **buruk)
    assert toko.sekolah(sid)["retensi_hari"] == 90
    with pytest.raises(CloudError):
        toko.sekolah(999)
