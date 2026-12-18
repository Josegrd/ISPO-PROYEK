"""Layanan firmware untuk halaman Pasang papan: manifes hanya dari berkas yang cocok SHA-256, hanya admin yang boleh, dan berkas di luar manifes tidak pernah disajikan."""
import hashlib

import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.firmware import TATA_LETAK, baca_manifes, pasang_firmware
from cloud.store import Toko

UNDANGAN = "undangan-rahasia-sekolah"


def siapkan(folder, varian="8mb", rusak=None, tanpa=None):
    sub = folder / varian
    sub.mkdir(parents=True)
    baris = []
    for nama, _ in TATA_LETAK[varian]:
        isi = f"isi-{nama}".encode() * 50
        if nama != tanpa:
            (sub / nama).write_bytes(isi if nama != rusak else isi + b"x")        # berkas rusak: tidak cocok dengan SHA256SUMS
        baris.append(f"{hashlib.sha256(isi).hexdigest()}  {nama}")
    (sub / "SHA256SUMS.txt").write_text("\n".join(baris) + "\n")
    (sub / "version.txt").write_text("0.8.16\n")


def test_manifes_memuat_alamat_flash_ukuran_dan_checksum(tmp_path):
    siapkan(tmp_path)
    m = baca_manifes(tmp_path)
    assert m["versi"] == "0.8.16" and set(m["varian"]) == {"8mb"} and m["alamat_nvs"] == 0x9000 and m["ukuran_nvs"] == 0x6000
    assert [(b["nama"], b["alamat"]) for b in m["varian"]["8mb"]] == [("bootloader.bin", 0), ("partition-table.bin", 0x8000), ("ota_data_initial.bin", 0xF000),
                                                                      ("esp32-csi-node.bin", 0x20000)]
    assert all(len(b["sha256"]) == 64 and b["ukuran"] > 0 for b in m["varian"]["8mb"])


def test_varian_dengan_berkas_rusak_atau_hilang_tidak_dimuat(tmp_path):
    siapkan(tmp_path / "a", rusak="esp32-csi-node.bin")
    assert baca_manifes(tmp_path / "a")["varian"] == {}                          # checksum tidak cocok: tidak ada firmware yang disajikan
    siapkan(tmp_path / "b", tanpa="bootloader.bin")
    assert baca_manifes(tmp_path / "b")["varian"] == {}
    assert baca_manifes(tmp_path / "kosong")["varian"] == {}


def test_dua_varian_dan_versi(tmp_path):
    siapkan(tmp_path, "8mb")
    siapkan(tmp_path, "4mb")
    assert set(baca_manifes(tmp_path)["varian"]) == {"8mb", "4mb"}


@pytest.fixture
def lingkungan(tmp_path):
    siapkan(tmp_path / "fw")
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_firmware(app, toko, tmp_path / "fw")
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "SMP 29", "email": "a@b.id", "sandi": "sandi-panjang-1", "undangan": UNDANGAN})
        token = c.post("/api/masuk", json={"email": "a@b.id", "sandi": "sandi-panjang-1"}).json()["token"]
        yield c, {"Authorization": "Bearer " + token}, tmp_path / "fw"
    toko.tutup()


def test_manifes_dan_berkas_hanya_untuk_pengguna_masuk(lingkungan):
    c, h, _ = lingkungan
    c.cookies.clear()
    assert c.get("/api/firmware/manifes").status_code == 401
    assert c.get("/api/firmware/berkas/8mb/bootloader.bin").status_code == 401
    r = c.get("/api/firmware/manifes", headers=h)
    assert r.status_code == 200 and r.json()["ok"] and r.json()["varian"]["8mb"][0]["nama"] == "bootloader.bin"


def test_berkas_sama_dengan_isi_dan_diterima_lewat_cookie_sesi(lingkungan):
    c, h, folder = lingkungan
    asli = (folder / "8mb" / "esp32-csi-node.bin").read_bytes()
    assert c.get("/api/firmware/berkas/8mb/esp32-csi-node.bin", headers=h).content == asli
    c.cookies.clear()
    c.post("/api/masuk", json={"email": "a@b.id", "sandi": "sandi-panjang-1"})            # cookie HttpOnly dari masuk; halaman Pasang papan memakainya
    assert c.get("/api/firmware/berkas/8mb/esp32-csi-node.bin").content == asli


@pytest.mark.parametrize("jalur", ["8mb/tidak-ada.bin", "8mb/SHA256SUMS.txt", "8mb/version.txt", "4mb/bootloader.bin", "8mb/..%2f..%2fcloud.db", "8mb/%2e%2e%2fcloud.db",
                                   "../8mb/bootloader.bin", "8mb/bootloader.bin%00.png"])
def test_berkas_di_luar_manifes_atau_jalur_aneh_tidak_disajikan(lingkungan, jalur):
    c, h, _ = lingkungan
    assert c.get("/api/firmware/berkas/" + jalur, headers=h).status_code in (404, 400, 422)


def test_tanpa_firmware_di_server_manifes_tetap_memberi_alamat_nvs_untuk_ganti_wifi(tmp_path):
    toko = Toko(tmp_path / "cloud.db")
    app = create_app(toko, kode_daftar=UNDANGAN)
    pasang_firmware(app, toko, tmp_path / "tidak-ada")
    with TestClient(app) as c:
        c.post("/api/daftar", json={"sekolah": "SMP 29", "email": "a@b.id", "sandi": "sandi-panjang-1", "undangan": UNDANGAN})
        h = {"Authorization": "Bearer " + c.post("/api/masuk", json={"email": "a@b.id", "sandi": "sandi-panjang-1"}).json()["token"]}
        r = c.get("/api/firmware/manifes", headers=h)
        d = r.json()
        assert r.status_code == 200 and d["ok"] and d["varian"] == {} and d["alamat_nvs"] > 0 and d["ukuran_nvs"] > 0
    toko.tutup()
