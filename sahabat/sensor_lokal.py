"""Sensor WiFi (ESP32 + esp-csi atau firmware RuView) di aplikasi lokal: tampil sebagai chip di layar guru, sama dengan versi cloud.

Daftar sensor dibaca dari konfigurasi penghubung (`python -m penghubung sensor tambah ...`), jadi satu pengaturan melayani aplikasi lokal dan
penghubung cloud. Aplikasi lokal hanya MENAMPILKAN: sensor tidak pernah membunyikan alarm dan tidak mengubah status kamera. Hanya satu program
boleh membaca satu port/UDP: jangan jalankan penghubung dengan sensor yang sama bersamaan dengan aplikasi lokal.
"""
from __future__ import annotations

from typing import Callable


class SensorLokal:
    def __init__(self, sensors: dict[int, object]) -> None:
        self._sensors = sensors

    @classmethod
    def dari_konfigurasi(cls, muat: Callable | None = None, buat: Callable | None = None, log=print) -> "SensorLokal | None":
        """None bila tidak ada sensor terdaftar atau semuanya gagal dibuka (aplikasi tetap berjalan tanpa sensor)."""
        if muat is None or buat is None:
            from penghubung import inti
            muat, buat = muat or inti.muat, buat or inti.buat_sensor_nyata
        try:
            daftar = muat().get("sensor", [])
        except Exception as exc:                          # berkas rusak: aplikasi tetap menyala
            log(f"Konfigurasi sensor tidak terbaca ({exc.__class__.__name__}); sensor WiFi dilewati.")
            return None
        sensors: dict[int, object] = {}
        for cfg in daftar:
            try:
                sensors[int(cfg["id"])] = buat(cfg)
            except Exception as exc:
                log(f"Sensor WiFi '{cfg.get('nama', '?')}' tidak bisa dibuka ({str(exc)[:120] or exc.__class__.__name__}); dilewati.")
        if not sensors:
            return None
        log("Sensor WiFi: " + ", ".join(s.nama for s in sensors.values()) + " (hanya ditampilkan, tidak membunyikan alarm).")
        return cls(sensors)

    def snapshot(self) -> list[dict]:
        """Satu ringkasan per sensor untuk status layar (bentuk sama dengan yang dikirim penghubung ke cloud)."""
        out = []
        for sid, sn in self._sensors.items():
            r = sn.status()
            out.append({"id": sid, "nama": sn.nama, "tingkat": r["tingkat"], "skor": r["skor"], "paket": r["paket"], "rssi": r["rssi"],
                        "rv": r.get("rv")})
        return out

    def tutup(self) -> None:
        for sn in self._sensors.values():
            try:
                sn.tutup()
            except Exception:
                pass
