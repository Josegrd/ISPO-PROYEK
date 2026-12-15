"""Penyambung menyala sendiri saat komputer dihidupkan (dan hidup lagi bila berhenti), supaya guru tidak perlu mengurusnya.

  python -m penghubung otomatis pasang | hapus | status

Windows: tugas terjadwal "saat masuk akun". macOS: LaunchAgent (jalan setelah masuk akun, dihidupkan ulang bila berhenti).
Linux: layanan systemd tingkat pengguna. Semua dipasang untuk akun yang sedang dipakai: tanpa hak admin, tanpa mengubah sistem.
Pembangun isi berkas/perintah dipisah dari pelaksanaannya supaya bisa diuji tanpa menyentuh sistem.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

NAMA = "sahabat-penghubung"
LABEL_MAC = "id.osaosi.sahabat-penghubung"
AKAR = Path(__file__).resolve().parent.parent


class OtomatisError(Exception):
    pass


def sistem() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    if sys.platform.startswith("linux"):
        return "linux"
    raise OtomatisError("Sistem ini belum didukung untuk penyalaan otomatis.")


def folder_data(env: dict | None = None) -> Path:
    e = os.environ if env is None else env
    return Path(e.get("SAHABAT_PENGHUBUNG_DIR") or (Path.home() / ".sahabat-penghubung"))


def _xml(teks: str) -> str:
    return teks.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def plist_mac(python: str, akar: Path, log: Path, env_dir: str | None = None) -> str:
    """LaunchAgent: jalan saat masuk akun, dihidupkan ulang 10 detik setelah berhenti, log ke berkas."""
    env = f"\n  <key>EnvironmentVariables</key>\n  <dict><key>SAHABAT_PENGHUBUNG_DIR</key><string>{_xml(env_dir)}</string></dict>" if env_dir else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LABEL_MAC}</string>
  <key>ProgramArguments</key>
  <array><string>{_xml(python)}</string><string>-u</string><string>-m</string><string>penghubung</string><string>jalan</string></array>
  <key>WorkingDirectory</key><string>{_xml(str(akar))}</string>{env}
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>{_xml(str(log))}</string>
  <key>StandardErrorPath</key><string>{_xml(str(log))}</string>
</dict>
</plist>
"""


def unit_linux(python: str, akar: Path, log: Path) -> str:
    return f"""[Unit]
Description=Penyambung SAHABAT (mengirim gambar CCTV ke server)
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory={akar}
ExecStart={python} -u -m penghubung jalan
Restart=always
RestartSec=10
StandardOutput=append:{log}
StandardError=append:{log}

[Install]
WantedBy=default.target
"""


def perintah_windows(python: str, akar: Path) -> list[str]:
    """Tugas terjadwal saat masuk akun. cmd /c cd: modul penghubung dicari dari folder proyek."""
    isi = f'cmd /c cd /d "{akar}" && "{python}" -m penghubung jalan'
    return ["schtasks", "/Create", "/F", "/SC", "ONLOGON", "/RL", "LIMITED", "/TN", NAMA, "/TR", isi]


def _jalankan(cmd: list[str], boleh_gagal: bool = False) -> subprocess.CompletedProcess:
    hasil = subprocess.run(cmd, capture_output=True, text=True)
    if hasil.returncode != 0 and not boleh_gagal:
        raise OtomatisError((hasil.stderr or hasil.stdout or "perintah gagal").strip()[:300])
    return hasil


def _berkas_mac() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL_MAC}.plist"


def _berkas_linux() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / f"{NAMA}.service"


def pasang(jalankan=_jalankan, python: str | None = None, akar: Path = AKAR, os_: str | None = None) -> str:
    python = python or sys.executable
    os_ = os_ or sistem()
    data = folder_data(); data.mkdir(parents=True, exist_ok=True)
    log = data / "penghubung.log"
    env_dir = os.environ.get("SAHABAT_PENGHUBUNG_DIR")
    if os_ == "mac":
        p = _berkas_mac(); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(plist_mac(python, akar, log, env_dir))
        uid = str(os.getuid())
        jalankan(["launchctl", "bootout", f"gui/{uid}/{LABEL_MAC}"], True)       # bila sudah ada: diganti
        jalankan(["launchctl", "bootstrap", f"gui/{uid}", str(p)])
        return f"Terpasang. Penyambung menyala sekarang dan setiap kali Anda masuk ke komputer ini. Catatan kegiatan: {log}"
    if os_ == "linux":
        p = _berkas_linux(); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(unit_linux(python, akar, log))
        jalankan(["systemctl", "--user", "daemon-reload"])
        jalankan(["systemctl", "--user", "enable", "--now", NAMA])
        return f"Terpasang. Penyambung menyala sekarang dan setiap kali komputer dihidupkan. Catatan kegiatan: {log}"
    jalankan(perintah_windows(python, akar))
    jalankan(["schtasks", "/Run", "/TN", NAMA], True)
    return "Terpasang. Penyambung menyala sekarang dan setiap kali Anda masuk ke komputer ini."


def hapus(jalankan=_jalankan, os_: str | None = None) -> str:
    os_ = os_ or sistem()
    if os_ == "mac":
        jalankan(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL_MAC}"], True)
        _berkas_mac().unlink(missing_ok=True)
    elif os_ == "linux":
        jalankan(["systemctl", "--user", "disable", "--now", NAMA], True)
        _berkas_linux().unlink(missing_ok=True)
    else:
        jalankan(["schtasks", "/End", "/TN", NAMA], True)
        jalankan(["schtasks", "/Delete", "/F", "/TN", NAMA], True)
    return "Dihapus. Penyambung tidak lagi menyala sendiri."


def status(jalankan=_jalankan, os_: str | None = None) -> str:
    os_ = os_ or sistem()
    if os_ == "mac":
        ada = _berkas_mac().exists()
        hidup = jalankan(["launchctl", "print", f"gui/{os.getuid()}/{LABEL_MAC}"], True).returncode == 0
    elif os_ == "linux":
        ada = _berkas_linux().exists()
        hidup = jalankan(["systemctl", "--user", "is-active", NAMA], True).returncode == 0
    else:
        ada = hidup = jalankan(["schtasks", "/Query", "/TN", NAMA], True).returncode == 0
    if not ada:
        return "Belum dipasang. Pasang dengan: python -m penghubung otomatis pasang"
    return "Terpasang dan sedang menyala." if hidup else "Terpasang, tetapi belum menyala. Coba: python -m penghubung otomatis pasang"
