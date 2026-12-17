"""Mesin: merangkai sumber video -> pose -> riwayat -> penilai -> alarm, 10 kali per detik."""
from __future__ import annotations

import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from .asisten_kamera import Asisten
from . import ai_penilai
from .alarm import AlarmManager, Event
from .config import Config
from .fall import FallDetector
from .gestures import GestureDetector
from .history import History
from .pose import PoseProvider
from .predlog import PredLog
from .source import VideoSource
from .types import SKELETON_EDGES
from .violence import ViolenceScorer
from . import zone as zones

BarState = Literal["aman", "jatuh", "kekerasan", "tidak_dinilai", "kamera_terputus"]
BAR_TEXT: dict[str, str] = {
    "aman": "AMAN",
    "jatuh": "JATUH TERDETEKSI",
    "kekerasan": "INDIKASI KEKERASAN TERDETEKSI",
    "tidak_dinilai": "TIDAK DAPAT DINILAI",
    "kamera_terputus": "KAMERA TERPUTUS",
}
SLOW_TEXT = "laptop ini terlalu lambat, deteksi bisa meleset"
CAMERA_SLOW_TEXT = "kamera hanya mengirim {} gambar per detik (ruangan kurang terang?), deteksi bisa meleset"
RATE_SLOW_TEXT = "penilaian hanya {} kali per detik, pukulan bisa terlewat: matikan Kata kasar (M), tutup aplikasi lain"
CAMERA_LOST_NOTE = "kamera terputus; alarm sebelumnya belum diperiksa"

_BGR = {"green": (89, 199, 52), "red": (48, 59, 255), "gray": (160, 160, 160), "out": (125, 125, 125)}
_DRAW_CONF = 0.5
_FPS_WINDOW_S = 2.0


@dataclass(frozen=True, eq=False)
class Overlay:
    track_id: int
    kp: np.ndarray
    conf: np.ndarray
    color: Literal["green", "red", "gray", "out"]   # out = di luar zona pantau, tidak dinilai
    label: str


@dataclass(frozen=True, eq=False)
class Snapshot:
    bar: str
    text: str
    fps: float
    people: int
    slow: bool
    alarm_seq: int                 # naik 1 tiap kejadian baru; klien memakainya untuk memulai bunyi
    overlays: tuple[Overlay, ...]
    slow_text: str = ""            # peringatan untuk layar; kosong bila tidak ada
    recording: bool = False        # perekam uji sedang menyimpan video


def _label(track_id: int, color: str, mode: str) -> str:
    if color == "gray":
        return f"#{track_id} tidak dapat dinilai"
    if mode == "upper":
        return f"#{track_id} setengah badan (tendangan tidak dinilai)"
    return f"#{track_id}"


class Engine:
    def __init__(self, cfg: Config, source: VideoSource | None, pose: PoseProvider,
                 log: PredLog | None = None, slow: bool = False,
                 violence_model: Path | None = None, fall_model: Path | None = None,
                 recorder=None, riwayat=None, *, kamera: tuple[str, str] = ("", ""), ruview=None, suara=None, ai=None) -> None:
        self.cfg = cfg
        self.source = source           # None hanya untuk uji lewat step()
        self.pose = pose
        self.log = log
        self.slow = slow
        self.recorder = recorder       # sahabat.recorder.Recorder; None = tidak merekam
        self.riwayat = riwayat         # sahabat.riwayat.Riwayat; None = tanpa riwayat kejadian
        self.kamera = kamera           # Mode CCTV: (ID, nama) kamera ini; ("", "") = Mode Pameran
        self.ruview = ruview           # sahabat.ruview.RuViewValidator; None = tanpa validator WiFi
        self.suara = suara             # sahabat.suara.ValidatorSuara; None = tanpa validator suara
        self.ai = ai                   # sahabat.ai_verifikasi.Verifikator; None = tanpa pendapat kedua AI
        self._ai_kunci = 0
        self._ai_kerja: dict[int, dict] = {}     # kejadian kekerasan yang sedang diperiksa AI (ditahan atau hanya dicatat)
        self.zone = zones.load(cfg.zone)   # None = seluruh gambar
        self.history = History(cfg)
        self.fall = FallDetector(cfg, fall_model)
        self.gestures = GestureDetector(cfg)
        self._fall_model_path = fall_model
        self.violence_model_path = violence_model
        self._input_version = 0
        self.violence = ViolenceScorer(cfg, violence_model)
        self.alarm = AlarmManager(cfg)
        self.asisten = Asisten()       # petunjuk pemasangan kamera dari pose yang terlihat
        self._dekat = False            # profil kamera dekat: laju penilaian yang rendah diperingatkan di layar
        self._alarm_seq = 0
        self._step_times: deque[float] = deque()
        self._last_t = 0.0
        self._last_report: dict[str, float] = {}
        self._lock = threading.Lock()
        self._snapshot = Snapshot("kamera_terputus", BAR_TEXT["kamera_terputus"], 0.0, 0, slow, 0, (),
                                  recording=self._recording())
        self._frame: np.ndarray | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- satu putaran penilaian -------------------------------------------------

    @property
    def fall_model_path(self):
        return self._fall_model_path

    def ganti_model(self, violence_model: Path | None, fall_model: Path | None) -> None:
        """Posisi kamera diganti (profil_kamera): penilai kekerasan dan jatuh memakai model lain mulai penilaian
        berikutnya. Model dimuat di luar kunci; pelacak, riwayat gerak, zona, dan alarm yang menyala tetap."""
        violence = ViolenceScorer(self.cfg, violence_model)
        fall = FallDetector(self.cfg, fall_model)
        with self._lock:
            self.violence, self.fall = violence, fall
            self.violence_model_path, self._fall_model_path = violence_model, fall_model

    def atur_profil(self, confirm_window_s: float | None, dekat: bool = False) -> None:
        """Bagian profil kamera di luar model: cara konfirmasi alarm, petunjuk pemasangan, dan peringatan laju."""
        with self._lock:
            self.alarm.atur_konfirmasi(confirm_window_s)
            self.asisten.dekat = dekat
            self._dekat = dekat

    def lupakan_orang(self) -> None:
        """Nomor orang dari pelacak mulai lagi dari 1 (Mode CCTV pindah dari GPU ke CPU): riwayat gerak lama
        dibuang supaya orang baru bernomor sama tidak mewarisi gerakan orang lain. Alarm yang menyala tetap."""
        if hasattr(self.pose, "reset"):
            self.pose.reset()
        with self._lock:
            self.history = History(self.cfg)
            self.fall = FallDetector(self.cfg, self._fall_model_path)
            self.gestures.reset()

    def step(self, t: float, frame: np.ndarray | None, input_version: int | None = None) -> Snapshot:
        """Satu putaran. frame None berarti kamera terputus.

        Inferensi pose (bagian terlama) berjalan di luar kunci, supaya layar dan tombol tidak ikut menunggu.
        """
        if input_version is not None:
            if self.source is not None and input_version != self.source.version:
                return self._snapshot
            if input_version != self._input_version:
                if hasattr(self.pose, "reset"):
                    self.pose.reset()
                with self._lock:
                    self.history = History(self.cfg)
                    self.fall = FallDetector(self.cfg, self._fall_model_path)
                    self.gestures.reset()
                    self.alarm.reset_input()
                    self.asisten.reset()
                    self._step_times.clear()
                    self._frame = None
                    self._input_version = input_version
                    self._snapshot = self._camera_lost_snapshot()
        if frame is None:
            with self._lock:
                self._last_t = t
                self._alarm_seq += len(self._lepas_semua_ai())      # tak ada yang boleh tertahan saat kamera mati
                snap = self._camera_lost_snapshot()
                self._snapshot = snap
            return snap

        pose_ok = True
        try:
            people = self.pose.detect(frame)
        except Exception:                          # model tersedak pada satu frame: jangan matikan sistem
            self._report("pose")
            people, pose_ok = [], False

        with self._lock:
            if input_version is not None and self.source is not None and input_version != self.source.version:
                return self._snapshot
            self._last_t = t
            scoring_ok = True
            fall_ids, pairs, events, modes = [], [], [], {}
            people, outside = zones.split(people, self.zone, frame.shape)
            try:
                if pose_ok:
                    people = self.history.update(t, people)
                    tracks = self.history.tracks
                    modes = {track_id: tr.mode for track_id, tr in tracks.items()}
                    try:                    # petunjuk pemasangan tidak boleh pernah mengganggu penilaian
                        self.asisten.amati(t, people, frame.shape[:2], modes)
                    except Exception:
                        self._report("asisten")
                    fall_ids = self.fall.tick(t, tracks, frame.shape[0])
                    pairs = self.violence.score(tracks)
                    seen = {p.track_id for p in people}
                    hits = self.gestures.tick(t, tracks)
                    exiting = self._exiting(t, tracks, seen, frame.shape[:2]) if seen else set()
                    events = self.alarm.tick(t, fall_ids, pairs, modes, hits=hits,
                                             seen=seen if self.cfg.gesture_enabled else None,
                                             fall_sources=self.fall.sources, exiting=exiting)
            except Exception:                      # penilai gagal: katakan "tidak dapat dinilai", jangan membeku di AMAN
                self._report("penilai")
                scoring_ok = False
            for name in ("ruview", "suara"):
                validator = getattr(self, name)
                if validator is not None and events:
                    try:                    # validator kedua hanya menambah keterangan sumber; tidak boleh mengganggu alarm
                        events = validator.padukan(t, events)
                    except Exception:
                        self._report(name)
            semua = events                           # semua deteksi baru: untuk Riwayat dan log
            events, ditahan = self._tahan_ai(semua)
            events = events + self._selesaikan_ai(t)  # ditambah yang boleh berbunyi sekarang (hasil AI atau tenggat)
            self._alarm_seq += len(events)

            red, overflow = self.alarm.red_ids, set(self.history.overflow_ids)
            overlays, assessable = [], 0
            for p in people:
                mode = "none" if p.track_id in overflow else modes.get(p.track_id, "none")
                if mode != "none":
                    assessable += 1
                color = "red" if p.track_id in red else ("gray" if mode == "none" else "green")
                overlays.append(Overlay(p.track_id, p.kp, p.conf, color, _label(p.track_id, color, mode)))
            overlays.extend(Overlay(p.track_id, p.kp, p.conf, "out", "") for p in outside)

            active = self.alarm.active
            if active is not None:
                bar = "jatuh" if active.kind == "fall" else "kekerasan"
            elif not pose_ok or not scoring_ok or (people and assessable == 0):
                bar = "tidak_dinilai"
            else:
                bar = "aman"

            self._step_times.append(t)
            while self._step_times and t - self._step_times[0] > _FPS_WINDOW_S:
                self._step_times.popleft()
            span = self._step_times[-1] - self._step_times[0]
            fps = (len(self._step_times) - 1) / span if span > 0 else 0.0

            camera_fps = getattr(self.source, "fps", 0.0)
            if 0.0 < camera_fps < self.cfg.fps_floor:        # webcam melambat sendiri di ruangan redup
                slow, slow_text = True, CAMERA_SLOW_TEXT.format(round(camera_fps))
            else:
                slow, slow_text = self.slow, (SLOW_TEXT if self.slow else "")
            if self._dekat and not slow and span >= _FPS_WINDOW_S / 2 and fps < self.cfg.fps_floor:
                slow, slow_text = True, RATE_SLOW_TEXT.format(round(fps))
            snap = Snapshot(bar, BAR_TEXT[bar], round(fps, 1), len(people), slow,
                            self._alarm_seq, tuple(overlays), slow_text, self._recording())
            self._snapshot = snap
            self._frame = frame

        if self.recorder is not None:
            self.recorder.write(t, frame)
        if self.riwayat is not None:
            rec_ids = self._feed_riwayat(t, frame, snap.overlays, semua, (fall_ids, pairs))
            self._catat_ruview(t)
            self._ajukan_ai(t, semua, ditahan, rec_ids)
        if self.log is not None:
            self.log.write({
                "t": round(t, 3),
                "people": [{"id": p.track_id, "mode": modes.get(p.track_id, "none")} for p in people],
                "fall_ids": [int(i) for i in fall_ids],
                "pairs": [{"ids": list(ps.ids), "prob": round(float(ps.prob), 3)} for ps in pairs],
                "alarm": semua[0].kind if semua else None,
                "sumber": [e.source for e in semua],
                "kejadian": [{"jenis": e.kind, "ids": list(e.ids), "sumber": e.source} for e in semua],
            })
        return snap

    @staticmethod
    def _exiting(t, tracks, seen, shape) -> set[int]:
        height, width = shape
        out = set()
        for i, tr in tracks.items():
            if i in seen or not tr.samples or t - tr.last_seen < 0.15:
                continue
            recent = tr.samples[-1]
            x, y = recent.center
            older = next((s for s in reversed(tr.samples) if recent.t - s.t >= 0.20), None)
            moving = (older is not None and recent.t - older.t <= 0.5
                      and np.linalg.norm(recent.center - older.center)
                      >= 1.4 * tr.ref_size * (recent.t - older.t))
            if x <= 0.12 * width or x >= 0.88 * width or y >= 0.84 * height or moving:
                out.add(i)
        return out

    def _catat_ruview(self, t) -> None:
        """Jatuh yang hanya dinyatakan RuView (kamera tidak setuju): dicatat di Riwayat tanpa alarm, untuk ditandai guru."""
        if self.ruview is None:
            return
        try:
            for _ in self.ruview.sendirian(t):
                if self.kamera[0]:
                    self.riwayat.event(t, "jatuh", "none", (), "ruview", kamera=self.kamera[0],
                                       kamera_nama=self.kamera[1])
                else:
                    self.riwayat.event(t, "jatuh", "none", (), "ruview")
        except Exception:
            self._report("ruview")

    def _feed_riwayat(self, t, frame, overlays, events, scores=((), ())) -> dict:
        """Frame untuk klip bukti, lalu kejadian baru. Gagal di sini tidak menghentikan alarm.

        Riwayat yang menerima overlay mendapat frame asli (JPEG q85) + data kerangka dan skor penilai, supaya klip bisa
        diinspeksi (kerangka disembunyikan, orang disorot). Riwayat lain mendapat frame layar berkerangka seperti dulu.
        """
        try:
            if self.riwayat.wants_frames:
                if getattr(self.riwayat, "accepts_overlay", False):
                    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                    jpeg = buf.tobytes() if ok else None
                    extra = {"overlay": _overlay_data(frame, overlays, scores, self.zone)}
                else:
                    jpeg = annotated_jpeg(frame, overlays, quality=70, zone=self.zone)
                    extra = {}
                if jpeg is not None:
                    if self.kamera[0]:
                        self.riwayat.frame(t, jpeg, kamera=self.kamera[0], **extra)
                    else:                                      # Mode Pameran
                        self.riwayat.frame(t, jpeg, **extra)
        except Exception:
            self._report("klip bukti")
        record_ids: dict[int, str | None] = {}       # id(kejadian mesin) -> id catatan Riwayat
        try:
            for e in events:
                jenis = "jatuh" if e.kind == "fall" else "kekerasan"
                if self.kamera[0]:
                    rec = self.riwayat.event(t, jenis, e.mode, e.ids, e.source, kamera=self.kamera[0],
                                             kamera_nama=self.kamera[1])
                else:
                    rec = self.riwayat.event(t, jenis, e.mode, e.ids, e.source)
                record_ids[id(e)] = getattr(rec, "id", None)
        except Exception:
            self._report("riwayat")
        return record_ids

    def tambah_alarm(self, t: float, kind: str, ai: dict | None = None, jenis: str | None = None) -> bool:
        """Alarm dari penilai luar (AI penentu yang memindai kamera, versi cloud): berbunyi seketika dan dicatat di Riwayat dengan
        sumber "ai" beserta alasan AI. False bila sudah ada alarm yang belum diperiksa (tidak menumpuk alarm untuk momen yang sama).
        `jenis` mengganti jenis kejadian di Riwayat (mis. "kerumunan"); layar tetap memakai bilah jatuh/kekerasan."""
        if kind not in ("fall", "violence"):
            return False
        with self._lock:
            if self.alarm.active is not None:
                return False
            event = Event(kind, t, (), "none", "ai")
            self.alarm.tambah(event)
            self._alarm_seq += 1
        if self.riwayat is not None:
            try:
                jenis = jenis or ("jatuh" if kind == "fall" else "kekerasan")
                if self.kamera[0]:
                    rec = self.riwayat.event(t, jenis, "none", (), "ai", kamera=self.kamera[0], kamera_nama=self.kamera[1])
                else:
                    rec = self.riwayat.event(t, jenis, "none", (), "ai")
                setter = getattr(self.riwayat, "set_ai", None)
                if rec is not None and setter is not None and ai:
                    setter(rec.id, {"kejadian": ai.get("kejadian", jenis), "keyakinan": ai.get("keyakinan", 0.0),
                                    "alasan": ai.get("alasan", ""), "model": ai.get("model", ""), "diredam": False,
                                    "waktu_habis": False, "galat": ""})
            except Exception:
                self._report("riwayat")
        return True

    # ---- pendapat kedua AI (hanya kekerasan; jatuh tidak pernah ditahan) -------------------------------------

    def _tahan_ai(self, baru: list) -> tuple[list, list]:
        """(yang berbunyi sekarang, yang ditahan). Hanya mode redam menahan, dan hanya bila AI sanggup menjawab."""
        if self.ai is None or not self.ai.menahan or not baru:
            return baru, []
        try:
            siap = self.ai.siap_menerima()
        except Exception:
            self._report("ai")
            siap = False
        if not siap:
            return baru, []
        bunyi, tahan = [], []
        for e in baru:
            (tahan if e.kind == "violence" and self.alarm.tarik(e) else bunyi).append(e)
        return bunyi, tahan

    def _ajukan_ai(self, t: float, semua: list, ditahan: list, rec_ids: dict) -> None:
        if self.ai is None:
            return
        for e in semua:
            if e.kind != "violence":
                continue
            held = any(e is h for h in ditahan)
            self._ai_kunci += 1
            key = self._ai_kunci
            try:
                accepted = self.ai.ajukan(key, self.kamera[0], t)
            except Exception:
                self._report("ai")
                accepted = False
            if accepted:
                self._ai_kerja[key] = {"event": e, "rec": rec_ids.get(id(e)), "held": held, "deadline": t + self.ai.batas_s}
            elif held and self.alarm.lepas(e):
                self._alarm_seq += 1                 # AI tidak akan menjawab: bunyikan seperti biasa

    def _selesaikan_ai(self, t: float) -> list:
        """Kejadian yang boleh berbunyi sekarang: AI tidak setuju diredam hanya bila yakin; tenggat habis = bunyi."""
        if self.ai is None:
            return []
        bunyi = []
        try:
            for job in self._ai_kerja.values():             # tenggat darurat, tidak bergantung pada utas pekerja
                if job["held"] and t >= job["deadline"]:
                    job["held"], job["habis"] = False, True
                    if self.alarm.lepas(job["event"]):
                        bunyi.append(job["event"])
            for hasil in self.ai.selesai():
                job = self._ai_kerja.pop(hasil.key, None)
                if job is None:
                    continue
                redam = job["held"] and ai_penilai.keputusan(hasil.jawaban, self.ai.ambang) == "redam"
                if job["held"]:
                    if redam:
                        self.alarm.buang(job["event"], t, self.ai.tenang_s)
                    elif self.alarm.lepas(job["event"]):
                        bunyi.append(job["event"])
                self._catat_ai(job, hasil, redam)
        except Exception:
            self._report("ai")
            bunyi += self._lepas_semua_ai()                  # kalau ada yang rusak, jangan ada yang tertahan
        return bunyi

    def _lepas_semua_ai(self) -> list:
        out = []
        for job in self._ai_kerja.values():
            if job["held"]:
                job["held"] = False
                if self.alarm.lepas(job["event"]):
                    out.append(job["event"])
        return out

    def _catat_ai(self, job: dict, hasil, redam: bool) -> None:
        setter = getattr(self.riwayat, "set_ai", None)
        if setter is None or not job.get("rec"):
            return
        j = hasil.jawaban
        try:
            setter(job["rec"], {"kejadian": j.kejadian, "keyakinan": round(j.keyakinan, 2), "alasan": j.alasan,
                                "model": hasil.model, "diredam": bool(redam), "waktu_habis": bool(job.get("habis")),
                                "galat": j.galat})
        except Exception:
            self._report("ai")

    def _camera_lost_snapshot(self) -> Snapshot:
        """Kamera terputus. Alarm yang belum diperiksa tetap merah dan tetap bisa diperiksa."""
        active = self.alarm.active
        if active is None:
            return Snapshot("kamera_terputus", BAR_TEXT["kamera_terputus"], 0.0, 0, self.slow, self._alarm_seq, (),
                            SLOW_TEXT if self.slow else "", self._recording())
        bar = "jatuh" if active.kind == "fall" else "kekerasan"
        return Snapshot(bar, BAR_TEXT[bar], 0.0, 0, True, self._alarm_seq, (), CAMERA_LOST_NOTE, self._recording())

    def _recording(self) -> bool:
        return self.recorder is not None and bool(self.recorder.active)

    def _report(self, where: str) -> None:
        """Mencetak galat paling sering sekali per 5 detik per tempat, supaya jendela hitam tidak banjir."""
        now = time.monotonic()
        if now - self._last_report.get(where, float("-inf")) >= 5.0:
            self._last_report[where] = now
            print(f"Galat di {where}:")
            traceback.print_exc()

    def snapshot(self) -> Snapshot:
        return self._snapshot                      # rujukan diganti utuh oleh step(); membaca tanpa kunci aman

    def select_camera(self, spec: int | str | None) -> None:
        # Pergantian menunggu penilaian yang sudah berjalan; inferensi pose lama
        # yang masih di luar kunci akan dibuang lewat pemeriksaan versi di step().
        with self._lock:
            if self.source is not None:
                self.source.select(spec)

    def acknowledge(self) -> bool:
        with self._lock:
            return self.alarm.acknowledge(self._last_t)

    def set_zone(self, points) -> zones.Zone | None:
        """Zona pantau baru (titik ternormalisasi) atau None untuk seluruh gambar. ValueError bila tidak sah."""
        zone = zones.normalize(points)
        with self._lock:
            self.zone = zone
        return zone

    def mark(self, label: str) -> bool:
        """Tanda adegan dari pencatat, dicatat pada waktu penilaian terakhir. False bila tidak merekam."""
        if self.recorder is None:
            return False
        return bool(self.recorder.mark(self._last_t, label))

    # ---- utas latar -------------------------------------------------------------

    def start(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="mesin", daemon=True)
            self._thread.start()

    def pause(self) -> None:
        """Mode CCTV menyala: utas berhenti, tetapi log, Riwayat, dan perekam tetap terbuka untuk resume()."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def resume(self) -> None:
        self.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        if self.log is not None:
            self.log.close()
        if self.recorder is not None:
            self.recorder.close()
        if self.riwayat is not None:
            self.riwayat.close()

    def _run(self) -> None:
        period = 1.0 / self.cfg.rate_hz
        last_frame_t = None
        next_tick = time.monotonic()
        while not self._stop.is_set():
            version, got = self.source.packet() if self.source is not None else (None, None)
            try:
                if got is None:
                    self.step(time.monotonic(), None, input_version=version)
                elif got[0] != last_frame_t:             # hanya frame baru yang dinilai
                    last_frame_t = got[0]
                    self.step(got[0], got[1], input_version=version)
            except Exception:
                traceback.print_exc()
            next_tick += period
            delay = next_tick - time.monotonic()
            if delay < -period:                          # tertinggal jauh: jangan mengejar
                next_tick = time.monotonic()
            elif delay > 0:
                self._stop.wait(delay)

    # ---- gambar untuk layar -----------------------------------------------------

    def latest_jpeg(self, width: int | None = None, quality: int = 75) -> bytes | None:
        """Frame kamera terbaru dengan kerangka dari penilaian terakhir, sebagai JPEG.
        width = lebar hasil (ubin grid Mode CCTV); kerangka digambar dulu pada ukuran asli."""
        got = self.source.read() if self.source is not None else None
        snap = self._snapshot
        frame = got[1] if got is not None else self._frame
        if frame is None or (self.source is not None and got is None):
            return annotated_jpeg(np.full((480, 640, 3), 40, dtype=np.uint8), (), quality, width=width)
        overlays = snap.overlays if self.source is None or self.source.version == self._input_version else ()
        return annotated_jpeg(frame, overlays, quality, zone=self.zone, width=width)


def _overlay_data(frame: np.ndarray, overlays, scores, zone) -> dict:
    """Data kerangka satu frame untuk klip versi 2 (titik dibulatkan supaya overlay.json kecil)."""
    fall_ids, pairs = scores
    people = [{"id": int(ov.track_id), "kp": np.round(np.asarray(ov.kp, dtype=float), 1).tolist(),
               "conf": np.round(np.asarray(ov.conf, dtype=float), 2).tolist(), "warna": ov.color, "label": ov.label}
              for ov in overlays]
    violence = max((float(p.prob) for p in pairs), default=0.0)
    return {"orang": people, "skor": {"jatuh": bool(len(fall_ids)), "kekerasan": round(violence, 3)},
            "ukuran": [int(frame.shape[1]), int(frame.shape[0])], "zona": [list(p) for p in zone] if zone else None}


def annotated_jpeg(frame: np.ndarray, overlays, quality: int = 75, zone=None, width: int | None = None) -> bytes | None:
    """Frame dengan zona pantau, kerangka, dan label tiap orang, sebagai JPEG. Frame asli tidak diubah."""
    canvas = frame.copy()
    zones.draw(canvas, zone)
    for ov in overlays:
        _draw(canvas, ov)
    if width and canvas.shape[1] > width:
        canvas = cv2.resize(canvas, (width, round(canvas.shape[0] * width / canvas.shape[1])),
                            interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else None


def _draw(canvas: np.ndarray, ov: Overlay) -> None:
    color = _BGR[ov.color]
    thick = 3 if ov.color == "red" else (1 if ov.color == "out" else 2)
    pts = ov.kp
    for a, b in SKELETON_EDGES:
        if ov.conf[a] >= _DRAW_CONF and ov.conf[b] >= _DRAW_CONF:
            cv2.line(canvas, (int(pts[a][0]), int(pts[a][1])), (int(pts[b][0]), int(pts[b][1])), color, thick,
                     cv2.LINE_AA)
    seen = [pts[i] for i in range(len(pts)) if ov.conf[i] >= _DRAW_CONF]
    for x, y in seen:
        cv2.circle(canvas, (int(x), int(y)), 3, color, -1, cv2.LINE_AA)
    if seen and ov.label:
        top = min(seen, key=lambda p: p[1])
        x = max(4, int(top[0]) - 20)
        y = max(18, int(top[1]) - 12)
        cv2.putText(canvas, ov.label, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(canvas, ov.label, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 1, cv2.LINE_AA)
