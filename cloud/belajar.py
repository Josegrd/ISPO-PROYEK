"""Belajar di latar: melatih ulang penilai kekerasan dari label pemeriksa yang terkumpul, lalu menilainya dengan gerbang.

    python -m cloud.belajar --data /data          (dijalankan server tiap malam sebagai proses terpisah)

Bahan:
- Bekal latih (dibuat sekali di laptop oleh `latih.bekal`): baris latih persis model terpasang dan tolok ukur lama
  (RLVS uji, AIRTLab uji, bus uji, UT) dalam bentuk putar-ulang. Dimuat hanya bila SHA-256-nya cocok dengan yang
  dicatat di sini, karena berkas joblib adalah pickle.
- Bahan latih sekolah (cloud/data_latih.py): urutan kerangka di sekitar tiap penilaian pemeriksa beserta labelnya.

Kejadian 7 hari terakhir disisihkan untuk menilai; yang lebih lama dipakai melatih. Model baru disimpan sebagai versi
(sahabat.paket_model) dan TIDAK dipasang: superadmin yang memasang, dan hanya bila gerbang lolos:
- tiap tolok ukur lama: kekerasan yang terdeteksi tidak turun dan alarm keliru tidak naik dibanding model terpasang;
- data sekolah yang disisihkan: kecocokan dengan pemeriksa naik (alarm keliru turun tanpa kekerasan terlewat bertambah, atau
  kekerasan terdeteksi naik tanpa alarm keliru bertambah).
Semua penilaian memakai History, pasangan, penyaring gerak, dan AlarmManager yang sama dengan aplikasi.
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

NAMA_BEKAL = "bekal-kekerasan-1.joblib"
SHA_BEKAL = "52aaffc79a94d27c42df0c4ed7b97b4a3b0f23269304b5821ae4743ce684af05"   # bekal 17 Des 2026 (latih.bekal); kosong = semua ditolak
VERSI_BEKAL = 1
NAMA_STATUS = "belajar.json"
KEYAKINAN_MIN = 0.8
HARI_UJI = 7
MIN_LATIH, MIN_LATIH_POS, MIN_UJI = 30, 5, 10
BOBOT_SEKOLAH = 3.0                # setara bobot RLVS pada resep model terpasang
PUNCAK = 10                        # jendela puncak per kejadian kekerasan (sama dengan PEAK_ROWS pelatihan)
GERAK_MIN = 1.0                    # jendela positif harus bergerak (sama dengan MOTION_MIN pelatihan)
LABEL_KEKERASAN = "kekerasan"
LABEL_NEGATIF = ("bukan", "jatuh")
NAMA_MODEL = "violence_model.joblib"
SUMBER = "belajar"


class BelajarError(RuntimeError):
    """Alasan yang boleh ditampilkan ke superadmin."""


@dataclass
class Klip:
    """Satu klip yang sudah diputar ulang lewat jalur aplikasi."""
    nama: str
    kekerasan: bool
    t: list[float]
    rows: list[tuple]              # (frame, nomor A, nomor B, ciri A->B, ciri B->A)
    ticks: list[tuple]             # (mode tiap orang, isyarat, nomor terlihat, nomor keluar) per frame


# ---- jalur penilaian (sama dengan latih.latih_kekerasan_baru) ---------------------------------------------------------

def putar(nama: str, kekerasan: bool, frames: list, ukuran_hw: tuple[int, int], cfg) -> Klip:
    from sahabat.engine import Engine
    from sahabat.gestures import GestureDetector
    from sahabat.history import History
    from sahabat.pair_features import close_pairs, pair_windows
    history, gestures = History(cfg), GestureDetector(cfg)
    rows, ticks = [], []
    for i, (t, people) in enumerate(frames):
        people = history.update(t, people)
        tracks = history.tracks
        modes = {tid: tr.mode for tid, tr in tracks.items()}
        seen = {p.track_id for p in people}
        exiting = Engine._exiting(t, tracks, seen, ukuran_hw) if seen else set()
        for a, b in close_pairs(tracks, cfg.pair_max_dist):
            both = pair_windows(a, b, cfg.violence_window_s)
            if both is not None:
                rows.append((i, a.track_id, b.track_id, *both))
        ticks.append((modes, gestures.tick(t, tracks), seen, exiting))
    return Klip(nama, kekerasan, [t for t, _ in frames], rows, ticks)


def peluang(model, klips: list[Klip]) -> list[np.ndarray]:
    """Peluang per baris (arah terbesar dari dua arah); model dipanggil sekali untuk semuanya."""
    ab = [r[3] for k in klips for r in k.rows]
    ba = [r[4] for k in klips for r in k.rows]
    if not ab:
        return [np.zeros(0) for _ in klips]
    p = np.maximum(model.predict_proba(np.array(ab))[:, 1], model.predict_proba(np.array(ba))[:, 1])
    out, i = [], 0
    for k in klips:
        out.append(p[i:i + len(k.rows)])
        i += len(k.rows)
    return out


def saring_gerak(klips: list[Klip], probs: list[np.ndarray], cfg) -> list[np.ndarray]:
    from sahabat.pair_features import MOTION_FEATURES
    out = []
    for k, p in zip(klips, probs, strict=True):
        if not len(p):
            out.append(p)
            continue
        rows = np.asarray([(ab, ba) for _, _, _, ab, ba in k.rows])
        aktif = rows[:, :, MOTION_FEATURES].max(axis=(1, 2)) >= cfg.violence_min_motion
        out.append(np.where(aktif, p, 0.0))
    return out


def alarm_klip(k: Klip, p: np.ndarray, cfg) -> bool:
    from sahabat.alarm import AlarmManager
    from sahabat.violence import PairScore
    jendela: dict[int, list] = {}
    for (i, a, b, _, _), v in zip(k.rows, p, strict=True):
        jendela.setdefault(i, []).append(PairScore((a, b), float(v)))
    manager = AlarmManager(cfg)
    for i, (t, (modes, hits, seen, exiting)) in enumerate(zip(k.t, k.ticks, strict=True)):
        if manager.tick(t, [], jendela.get(i, []), modes, hits, seen=seen if cfg.gesture_enabled else None, exiting=exiting):
            return True
    return False


def metrik(model, klips: list[Klip], cfg, puncak: bool = False) -> dict:
    """tp/pos: klip kekerasan yang beralarm; fp/neg: klip biasa yang beralarm. `puncak`: klip pendek bahan latih sekolah
    (3-4 dtk, terlalu pendek untuk konfirmasi alarm) dinilai dari skor puncak yang melewati ambang aplikasi, sama dengan
    "kecocokan model kita dengan pemeriksa" di panel."""
    probs = saring_gerak(klips, peluang(model, klips), cfg)
    if puncak:
        kena = [bool(len(p)) and float(np.max(p)) >= cfg.violence_threshold for p in probs]
    else:
        kena = [alarm_klip(k, p, cfg) for k, p in zip(klips, probs, strict=True)]
    return {"tp": sum(h for h, k in zip(kena, klips) if k.kekerasan), "pos": sum(k.kekerasan for k in klips),
            "fp": sum(h for h, k in zip(kena, klips) if not k.kekerasan), "neg": sum(not k.kekerasan for k in klips)}


def fit(X: np.ndarray, y: np.ndarray, w: np.ndarray | None = None):
    """Resep yang sama dengan latih.violence_train.fit."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    return HistGradientBoostingClassifier(max_iter=300, learning_rate=0.1, max_leaf_nodes=31, class_weight="balanced",
                                          random_state=0).fit(X, y, sample_weight=w)


def baris_klip(k: Klip, p_puncak: np.ndarray | None) -> np.ndarray:
    """Baris latih satu klip: kekerasan = jendela puncak yang bergerak; biasa = semua jendela dua arah."""
    from sahabat.pair_features import MOTION_FEATURES, WINDOW_FEATURE_NAMES
    n = len(WINDOW_FEATURE_NAMES)
    if not k.rows:
        return np.zeros((0, n), np.float32)
    if not k.kekerasan:
        return np.array([f for _, _, _, ab, ba in k.rows for f in (ab, ba)], np.float32).reshape(-1, n)
    urut = np.argsort(-np.asarray(p_puncak), kind="stable")[:PUNCAK]
    rows = [f for j in urut for f in (k.rows[j][3], k.rows[j][4]) if max(f[i] for i in MOTION_FEATURES) >= GERAK_MIN]
    return np.array(rows, np.float32).reshape(-1, n)


# ---- bahan latih sekolah -------------------------------------------------------------------------------------------

def frames_dari_pose(pose: list[dict]) -> tuple[list, tuple[int, int]]:
    """Urutan kerangka bahan latih -> frame berisi Person (kotak dari titik yang terlihat)."""
    from sahabat.types import Person
    frames, hw = [], (0, 0)
    for f in pose:
        if f.get("ukuran") and len(f["ukuran"]) == 2:
            hw = (int(f["ukuran"][1]), int(f["ukuran"][0]))
        orang = []
        for o in f.get("orang") or []:
            try:
                kp = np.asarray(o["kp"], np.float32).reshape(17, 2)
                conf = np.asarray(o["conf"], np.float32).reshape(17)
                tid = int(o["id"])
            except (KeyError, TypeError, ValueError):
                continue
            ok = kp[conf >= 0.3]
            if not len(ok):
                continue
            orang.append(Person(tid, kp, conf, (float(ok[:, 0].min()), float(ok[:, 1].min()), float(ok[:, 0].max()),
                                                float(ok[:, 1].max()))))
        frames.append((float(f.get("t") or 0.0), orang))
    frames.sort(key=lambda x: x[0])
    return frames, hw


def baca_kejadian(folder: Path) -> list[dict]:
    """Penilaian pemeriksa yang layak jadi label kekerasan: yakin, bukan dari suara, dan punya kerangka."""
    out = []
    for berkas in sorted(Path(folder).glob("*/*.jsonl.gz")):
        try:
            with gzip.open(berkas, "rt", encoding="utf-8") as f:
                for baris in f:
                    try:
                        d = json.loads(baris)
                    except ValueError:
                        continue
                    ai, yakin = d.get("ai"), d.get("keyakinan")
                    if ai != LABEL_KEKERASAN and ai not in LABEL_NEGATIF:
                        continue
                    if not isinstance(yakin, (int, float)) or yakin < KEYAKINAN_MIN:
                        continue
                    if str(d.get("pemicu") or "").startswith("suara") or not d.get("pose"):
                        continue
                    out.append(d)
        except (OSError, EOFError):
            continue                                   # berkas hari ini bisa sedang ditulis; sisanya tetap dipakai
    return out


def klip_sekolah(kejadian: list[dict], cfg) -> list[Klip]:
    out = []
    for d in kejadian:
        frames, hw = frames_dari_pose(d["pose"])
        if len(frames) < 3 or not hw[0]:
            continue
        out.append(putar(f"{d.get('sekolah')}-{d.get('id')}", d["ai"] == LABEL_KEKERASAN, frames, hw, cfg))
    return out


# ---- bekal ---------------------------------------------------------------------------------------------------------

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blok in iter(lambda: f.read(1 << 20), b""):
            h.update(blok)
    return h.hexdigest()


BEKAL_BAWAAN: Path | None = None       # None = models/bekal di samping model bawaan (ikut image Docker)


def folder_bekal(data_dir: Path, bawaan: Path | None = None) -> Path:
    """Folder bekal yang dipakai: salinan pemilik server di <data>/bekal bila ada, selain itu bekal bawaan image (models/bekal)."""
    disalin = Path(data_dir) / "bekal"
    if (disalin / NAMA_BEKAL).is_file():
        return disalin
    if bawaan is None:
        bawaan = BEKAL_BAWAAN
    if bawaan is None:
        from sahabat.config import MODELS_DIR
        bawaan = MODELS_DIR / "bekal"
    return Path(bawaan) if (Path(bawaan) / NAMA_BEKAL).is_file() else disalin


def muat_bekal(folder_bekal: Path, sha: str | None = None) -> dict:
    path = Path(folder_bekal) / NAMA_BEKAL
    if not path.is_file():
        raise BelajarError(f"Bekal latih belum dipasang (salin {NAMA_BEKAL} ke {folder_bekal}).")
    harap = SHA_BEKAL if sha is None else sha
    if not harap or sha256(path) != harap:
        raise BelajarError("Bekal latih tidak cocok dengan versi yang dikenal server. Salin ulang berkasnya.")
    import joblib
    bekal = joblib.load(path)
    if not isinstance(bekal, dict) or bekal.get("versi") != VERSI_BEKAL:
        raise BelajarError("Format bekal latih tidak dikenal.")
    return bekal


# ---- latih + gerbang -----------------------------------------------------------------------------------------------

def gerbang(lama: dict, baru: dict, uji_lama: dict, uji_baru: dict) -> tuple[bool, list[str]]:
    alasan = []
    for nama, m in lama.items():
        b = baru[nama]
        if b["tp"] < m["tp"]:
            alasan.append(f"{nama}: kekerasan terdeteksi turun {m['tp']}/{m['pos']} -> {b['tp']}/{b['pos']}")
        if b["fp"] > m["fp"]:
            alasan.append(f"{nama}: alarm keliru naik {m['fp']}/{m['neg']} -> {b['fp']}/{b['neg']}")
    lebih_baik = ((uji_baru["fp"] < uji_lama["fp"] and uji_baru["tp"] >= uji_lama["tp"])
                  or (uji_baru["tp"] > uji_lama["tp"] and uji_baru["fp"] <= uji_lama["fp"]))
    if not lebih_baik:
        alasan.append(f"data sekolah: tidak lebih cocok dengan pemeriksa (kena {uji_lama['tp']}->{uji_baru['tp']}, "
                      f"alarm keliru {uji_lama['fp']}->{uji_baru['fp']})")
    return not alasan, alasan


def latih(bekal: dict, folder_latih: Path, model_terpasang, sekarang: float, catat=print):
    """(model baru atau None, hasil). Hasil berisi jumlah data, angka gerbang, dan alasan."""
    cfg = bekal["cfg"]
    kejadian = baca_kejadian(folder_latih)
    batas = sekarang - HARI_UJI * 86400
    k_latih = klip_sekolah([d for d in kejadian if float(d.get("waktu") or 0) < batas], cfg)
    k_uji = klip_sekolah([d for d in kejadian if float(d.get("waktu") or 0) >= batas], cfg)
    data = {"kejadian": len(kejadian), "latih": len(k_latih), "latih_kekerasan": sum(k.kekerasan for k in k_latih),
            "uji": len(k_uji), "uji_kekerasan": sum(k.kekerasan for k in k_uji)}
    hasil = {"data": data}
    if len(k_latih) < MIN_LATIH or data["latih_kekerasan"] < MIN_LATIH_POS or len(k_uji) < MIN_UJI:
        hasil.update(status="kurang_data", pesan=(
            f"Belum cukup data: perlu {MIN_LATIH} kejadian latih (minimal {MIN_LATIH_POS} kekerasan) yang berumur lebih dari "
            f"{HARI_UJI} hari dan {MIN_UJI} kejadian uji. Sekarang {len(k_latih)} latih ({data['latih_kekerasan']} kekerasan), "
            f"{len(k_uji)} uji."))
        return None, hasil
    catat(f"latih {len(k_latih)} kejadian, uji {len(k_uji)}")
    puncak = peluang(model_terpasang, k_latih)
    bagian = [(baris_klip(k, p), k) for k, p in zip(k_latih, puncak, strict=True)]
    bagian = [(x, k) for x, k in bagian if len(x)]
    X0, y0, w0 = bekal["latih"]["X"], bekal["latih"]["y"], bekal["latih"]["w"]
    if bagian:
        Xn = np.concatenate([x for x, _ in bagian])
        yn = np.concatenate([np.full(len(x), int(k.kekerasan)) for x, k in bagian])
        X, y = np.concatenate([X0, Xn]), np.concatenate([y0, yn])
        w = np.concatenate([w0, np.full(len(yn), BOBOT_SEKOLAH)])
    else:
        X, y, w = X0, y0, w0
    data["baris_sekolah"] = int(len(X) - len(X0))
    catat(f"latih model: {len(y)} baris ({data['baris_sekolah']} dari sekolah)")
    model = fit(X, y, w)
    lama = {n: metrik(model_terpasang, ks, cfg) for n, ks in bekal["tolok"].items()}
    baru = {n: metrik(model, ks, cfg) for n, ks in bekal["tolok"].items()}
    uji_lama, uji_baru = metrik(model_terpasang, k_uji, cfg, puncak=True), metrik(model, k_uji, cfg, puncak=True)
    lolos, alasan = gerbang(lama, baru, uji_lama, uji_baru)
    hasil.update(status="lolos" if lolos else "tidak_lolos", alasan=alasan,
                 gerbang={"tolok_lama": lama, "tolok_baru": baru, "sekolah_lama": uji_lama, "sekolah_baru": uji_baru},
                 pesan="Lolos gerbang; siap dipasang dari superadmin." if lolos else "Tidak lolos gerbang: " + "; ".join(alasan))
    return model, hasil


# ---- folder model (volume data) ------------------------------------------------------------------------------------

@contextlib.contextmanager
def kunci_folder(folder: Path, basi_s: float = 1800.0, tunggu_s: float = 60.0):
    """Satu penulis pada satu waktu untuk folder versi model (server dan proses latih malam)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ".kunci"
    batas = time.monotonic() + tunggu_s
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > basi_s:
                    path.unlink(missing_ok=True)
                    continue
            except OSError:
                continue
            if time.monotonic() > batas:
                raise BelajarError("Folder model sedang dipakai proses lain. Coba lagi sebentar lagi.")
            time.sleep(0.2)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def siapkan_folder_model(folder: Path, bawaan: Path) -> Path:
    """Folder model di volume data: diisi dari model bawaan image bila kosong. Bila image membawa model bawaan baru dan
    yang terpasang bukan hasil belajar, model bawaan baru itu yang dipasang (deploy ulang tetap membawa perbaikan)."""
    from sahabat import paket_model as pm
    folder, bawaan = Path(folder), Path(bawaan)
    ada = {n: bawaan / n for n in pm.BERKAS if (bawaan / n).is_file()}
    if not ada:
        return folder
    with kunci_folder(folder):
        jejak = folder / "bawaan.json"
        sha_bawaan = {n: pm._sha(p) for n, p in ada.items()}
        lama = json.loads(jejak.read_text(encoding="utf-8")) if jejak.is_file() else None
        if not (folder / NAMA_MODEL).is_file():
            for n, p in ada.items():
                shutil.copyfile(p, folder / n)
        elif lama != sha_bawaan:
            meta = pm.buat_versi(folder, ada, catatan="Model bawaan image baru", asal={"sumber": "bawaan"})
            terpasang = next((m for m in pm.daftar(folder) if m["versi"] == pm.aktif(folder).get("versi")), None)
            if not terpasang or (terpasang.get("asal") or {}).get("sumber") != SUMBER:
                pm.pasang(folder, meta["versi"])
        jejak.write_text(json.dumps(sha_bawaan, indent=2), encoding="utf-8")
    return folder


def simpan_kandidat(folder: Path, model, hasil: dict) -> dict:
    """Model baru jadi versi baru (belum dipasang). Berkas profil lain disalin apa adanya dari yang terpasang."""
    import joblib
    from sahabat import paket_model as pm
    with tempfile.TemporaryDirectory() as tmp:
        jalur = Path(tmp) / NAMA_MODEL
        joblib.dump(model, jalur, compress=3)
        sumber = {n: folder / n for n in pm.BERKAS if n != NAMA_MODEL and (folder / n).is_file()}
        sumber[NAMA_MODEL] = jalur
        with kunci_folder(folder):
            return pm.buat_versi(folder, sumber, catatan=hasil.get("pesan", ""), induk=pm.aktif(folder).get("versi"),
                                 skor={"lolos": hasil["status"] == "lolos", "data": hasil["data"],
                                       "gerbang": hasil.get("gerbang", {}), "alasan": hasil.get("alasan", [])},
                                 asal={"sumber": SUMBER})


def tulis_status(folder: Path, hasil: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (NAMA_STATUS + ".part")
    tmp.write_text(json.dumps(hasil, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(folder / NAMA_STATUS)


def baca_status(folder: Path) -> dict:
    try:
        return json.loads((Path(folder) / NAMA_STATUS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def jalankan(data_dir: Path, folder_model: Path, sekarang: float | None = None, catat=print) -> dict:
    import joblib
    sekarang = time.time() if sekarang is None else sekarang
    hasil: dict = {"mulai": sekarang}
    try:
        bekal = muat_bekal(folder_bekal(data_dir))
        model_lama = joblib.load(Path(folder_model) / NAMA_MODEL)
        model, isi = latih(bekal, Path(data_dir) / "latih_ai", model_lama, sekarang, catat)
        hasil.update(isi)
        if model is not None:
            hasil["versi"] = simpan_kandidat(Path(folder_model), model, hasil)["versi"]
    except BelajarError as e:
        hasil.update(status="galat", pesan=str(e))
    except Exception as e:                       # noqa: BLE001 - dicatat ke panel, server tetap jalan
        hasil.update(status="galat", pesan=f"Latih gagal: {type(e).__name__}")
        catat(repr(e))
    hasil["selesai"] = time.time()
    tulis_status(Path(folder_model), hasil)
    return hasil


JAM_LATIH = 2                      # 02.00 WIB: kamera sekolah sepi
BATAS_PROSES_S = 3 * 3600
THREAD_LATIH = "2"                 # sisakan CPU untuk kamera yang tetap menyala


def jadwal_berikutnya(sekarang: float, jam: int = JAM_LATIH) -> float:
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    kini = datetime.fromtimestamp(sekarang, ZoneInfo("Asia/Jakarta"))
    target = kini.replace(hour=jam, minute=0, second=0, microsecond=0)
    if target <= kini:
        target += timedelta(days=1)
    return target.timestamp()


def proses_latih(data_dir: Path, folder_model: Path) -> int:
    """Latih di proses terpisah dengan thread dibatasi, supaya server dan kamera tetap lancar."""
    import subprocess
    env = {**os.environ, "OMP_NUM_THREADS": THREAD_LATIH, "OPENBLAS_NUM_THREADS": THREAD_LATIH, "MKL_NUM_THREADS": THREAD_LATIH}
    akar = Path(__file__).resolve().parent.parent
    try:
        return subprocess.run([sys.executable, "-m", "cloud.belajar", "--data", str(data_dir), "--model", str(folder_model)],
                              cwd=akar, env=env, timeout=BATAS_PROSES_S, check=False).returncode
    except subprocess.TimeoutExpired:
        tulis_status(folder_model, {"status": "galat", "pesan": "Latih dihentikan karena melebihi 3 jam.", "selesai": time.time()})
        return 1


class PenjadwalBelajar:
    """Menjalankan latih tiap malam, atau sekarang bila superadmin meminta. Satu latih pada satu waktu."""

    def __init__(self, data_dir: Path, folder_model: Path, jalankan=proses_latih, waktu=time.time) -> None:
        import threading
        self.data_dir, self.folder_model = Path(data_dir), Path(folder_model)
        self._jalankan, self._waktu = jalankan, waktu
        self._kunci = threading.Lock()
        self._jalan = False
        self._bangun = threading.Event()
        self._henti = threading.Event()
        self.berikutnya = jadwal_berikutnya(waktu())

    @property
    def berjalan(self) -> bool:
        return self._jalan

    def sekali(self) -> bool:
        """Latih satu kali (blok). False bila latih lain sedang berjalan."""
        with self._kunci:
            if self._jalan:
                return False
            self._jalan = True
        try:
            tulis_status(self.folder_model, {**baca_status(self.folder_model), "berjalan_sejak": self._waktu()})
            self._jalankan(self.data_dir, self.folder_model)
        finally:
            with self._kunci:
                self._jalan = False
        return True

    def minta_sekarang(self) -> bool:
        if self._jalan:
            return False
        import threading
        threading.Thread(target=self.sekali, name="belajar-sekarang", daemon=True).start()
        return True

    def _putaran(self) -> None:
        while not self._henti.is_set():
            tunggu = max(1.0, self.berikutnya - self._waktu())
            if self._henti.wait(min(tunggu, 600.0)):
                return
            if self._waktu() >= self.berikutnya:
                self.berikutnya = jadwal_berikutnya(self._waktu() + 60)
                try:
                    self.sekali()
                except Exception as e:          # noqa: BLE001 - penjadwal tidak boleh mati
                    print("belajar:", repr(e), flush=True)

    def mulai(self) -> None:
        import threading
        threading.Thread(target=self._putaran, name="belajar-malam", daemon=True).start()

    def henti(self) -> None:
        self._henti.set()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--model", type=Path, default=None)
    a = p.parse_args(argv)
    hasil = jalankan(a.data, a.model or a.data / "model")
    print(hasil.get("status"), hasil.get("pesan", ""), flush=True)
    return 0 if hasil.get("status") != "galat" else 1


if __name__ == "__main__":
    sys.exit(main())
