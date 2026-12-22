"""Penyalaan otomatis Penyambung: isi berkas layanan benar dan pemasangan/penghapusan tidak menyentuh komputer sungguhan (pelaksana palsu, rumah palsu)."""
import plistlib
from pathlib import Path

import pytest

from penghubung import otomatis


@pytest.fixture
def rumah(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SAHABAT_PENGHUBUNG_DIR", raising=False)
    return tmp_path


class Pelaksana:
    def __init__(self, gagal=()):
        self.panggilan, self.gagal = [], gagal

    def __call__(self, cmd, boleh_gagal=False):
        self.panggilan.append(cmd)
        kode = 1 if cmd[0] in self.gagal else 0
        if kode and not boleh_gagal:
            raise otomatis.OtomatisError("gagal")
        return type("H", (), {"returncode": kode})()


def test_plist_mac_membuka_terminal_dan_skrip_mengulang_penyambung():
    d = plistlib.loads(otomatis.plist_mac(Path("/data/Penyambung.command")).encode())
    assert d["Label"] == otomatis.LABEL_MAC and d["RunAtLoad"] is True and "KeepAlive" not in d
    assert d["ProgramArguments"] == ["/usr/bin/open", "-a", "Terminal", "/data/Penyambung.command"]    # bukan launchd langsung: dilarang menjangkau jaringan lokal
    k = otomatis.skrip_mac("/py dir/python", Path("/proyek a&b"), Path("/log/p.log"), "/data x")
    assert k.startswith("#!/bin/zsh") and "while true" in k and "sleep 10" in k and "-m penghubung jalan" in k
    assert "'/py dir/python'" in k and "'/proyek a&b'" in k and "SAHABAT_PENGHUBUNG_DIR='/data x'" in k      # kutip aman untuk spasi dan &


def test_unit_linux_dan_tugas_windows():
    u = otomatis.unit_linux("/usr/bin/python3", Path("/proyek"), Path("/log/p.log"))
    assert "ExecStart=/usr/bin/python3 -u -m penghubung jalan" in u and "Restart=always" in u and "WantedBy=default.target" in u
    w = otomatis.perintah_windows(r"C:\py\python.exe", Path(r"C:\sahabat"))
    assert w[:2] == ["schtasks", "/Create"] and "ONLOGON" in w and "LIMITED" in w                      # tanpa hak admin
    assert w[-1] == r'cmd /c cd /d "C:\sahabat" && "C:\py\python.exe" -m penghubung jalan'


def test_pasang_dan_hapus_mac(rumah):
    pel = Pelaksana()
    assert "Terminal" in otomatis.pasang(pel, python="/py", akar=Path("/proyek"), os_="mac")
    berkas = rumah / "Library" / "LaunchAgents" / f"{otomatis.LABEL_MAC}.plist"
    skrip = rumah / ".sahabat-penghubung" / "Penyambung.command"
    assert plistlib.loads(berkas.read_bytes())["Label"] == otomatis.LABEL_MAC and skrip.stat().st_mode & 0o111
    perintah = [c[0] if c[0] != "launchctl" else c[1] for c in pel.panggilan]
    assert perintah == ["bootout", "pkill", "pkill", "bootstrap"]                # yang lama dihentikan dulu: tidak ada dua Penyambung
    assert "Dihapus" in otomatis.hapus(pel, os_="mac") and not berkas.exists() and not skrip.exists()
    assert "Belum dipasang" in otomatis.status(pel, os_="mac")


def test_pasang_linux_menyalakan_layanan_pengguna(rumah):
    pel = Pelaksana()
    otomatis.pasang(pel, python="/py", akar=Path("/proyek"), os_="linux")
    assert (rumah / ".config" / "systemd" / "user" / "sahabat-penghubung.service").exists()
    assert pel.panggilan[-1] == ["systemctl", "--user", "enable", "--now", "sahabat-penghubung"]


def test_pasang_windows_dan_galat_dijelaskan(rumah):
    pel = Pelaksana()
    otomatis.pasang(pel, python="py.exe", akar=Path("."), os_="windows")
    assert pel.panggilan[0][:2] == ["schtasks", "/Create"] and pel.panggilan[1][:2] == ["schtasks", "/Run"]
    with pytest.raises(otomatis.OtomatisError):
        otomatis.pasang(Pelaksana(gagal=("schtasks",)), python="py.exe", akar=Path("."), os_="windows")


def test_status_terpasang_tapi_mati(rumah):
    otomatis.pasang(Pelaksana(), python="/py", akar=Path("/p"), os_="mac")
    assert "belum menyala" in otomatis.status(Pelaksana(gagal=("pgrep",)), os_="mac")
    assert "sedang menyala" in otomatis.status(Pelaksana(), os_="mac")


def test_perintah_otomatis_terdaftar_di_cli():
    from penghubung.__main__ import PERINTAH, buat_parser
    assert "otomatis" in PERINTAH and buat_parser().parse_args(["otomatis", "status"]).aksi == "status"


def test_bootstrap_mac_diulang_bila_gagal_sekali(rumah):
    class Sekali(Pelaksana):
        def __call__(self, cmd, boleh_gagal=False):
            if len(cmd) > 1 and cmd[1] == "bootstrap" and not any(c[1:2] == ["bootstrap"] for c in self.panggilan):
                self.panggilan.append(cmd)
                raise otomatis.OtomatisError("Input/output error")
            return super().__call__(cmd, boleh_gagal)
    pel, jeda = Sekali(), []
    otomatis.pasang(pel, python="/py", akar=Path("/p"), os_="mac", jeda=jeda.append)
    assert [c[1] for c in pel.panggilan if c[0] == "launchctl"].count("bootstrap") == 2 and jeda == [2]
