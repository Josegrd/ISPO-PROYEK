# Layanan cloud SAHABAT.
#   docker build --target ringan -t sahabat-cloud:ringan .    akun, pairing, kejadian (kecil)
#   docker build --target penuh  -t sahabat-cloud:penuh  .    + kamera lewat browser (YOLO di server, CPU)
# Berjalan sebagai pengguna biasa; semua data ada di /data (volume). Dengar di 0.0.0.0:8800 DI DALAM kontainer:
# jangan dipetakan ke antarmuka publik, taruh di belakang proxy HTTPS (lihat docker-compose.yml).

FROM python:3.12-slim AS dasar
# PIP_DEFAULT_TIMEOUT/PIP_RETRIES: koneksi VPS ke files.pythonhosted.org kadang lambat; bawaan pip (15 dtk, 5 kali) tidak cukup.
# PIP_CACHE_DIR: HOME=/data (untuk layanan), jadi tanpa ini pip memakai /data/.cache/pip yang tak bisa ditulis dan cache-nya mati.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=8 PIP_CACHE_DIR=/root/.cache/pip \
    HOME=/data SAHABAT_CLOUD_HOST=0.0.0.0 SAHABAT_CLOUD_PORT=8800 SAHABAT_CLOUD_DB=/data/cloud.db \
    SAHABAT_CLOUD_PROXY=1 YOLO_CONFIG_DIR=/data/ultralytics
RUN useradd --system --uid 10001 --home-dir /data --shell /usr/sbin/nologin sahabat \
    && mkdir -p /data /app && chown sahabat:sahabat /data
WORKDIR /app
VOLUME ["/data"]
EXPOSE 8800
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import http.client as h, sys; c = h.HTTPConnection('127.0.0.1', 8800, timeout=4); c.request('GET', '/api/saya'); sys.exit(0 if c.getresponse().status == 401 else 1)"

# ---- ringan: hanya fastapi dan uvicorn ----
FROM dasar AS ringan
COPY requirements-cloud.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements-cloud.txt
COPY cloud ./cloud
USER sahabat
CMD ["python", "-m", "cloud"]

# ---- penuh: torch CPU, OpenVINO, ultralytics, OpenCV headless, dan model pose ----
FROM dasar AS penuh
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
# torch hanya dari indeks CPU PyTorch (tanpa paket CUDA). Lapisan sendiri: bila langkah berikutnya gagal, torch (±200 MB)
# tidak diunduh ulang. Satu indeks saja: tidak ada jalan bagi torch versi CUDA (beberapa GB) untuk ikut terpasang.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --index-url https://download.pytorch.org/whl/cpu torch==2.15.0 torchvision==0.29.2
COPY requirements.lock .
# Sisanya dari PyPI, TANPA dependensi (--no-deps): requirements.lock sudah himpunan lengkap (diperiksa 15 Desember 2026; yang tak
# ada hanya paket CUDA milik torch, yang memang tidak dipakai). Ini penting: ultralytics MENUNTUT opencv-python (versi penuh, butuh
# libxcb/libGL) dan dengan dependensi pip menariknya (79 MB) lalu menimpa cv2 versi headless; kontainer mati "libxcb.so.1 not found".
# Diulang sampai 6 kali: koneksi VPS ke files.pythonhosted.org lambat dan sering terputus (cache pip menyimpan yang sudah selesai).
RUN --mount=type=cache,target=/root/.cache/pip \
    grep -v -E '^(torch|torchvision|opencv-python)==' requirements.lock > /tmp/sisa.txt \
    && for i in 1 2 3 4 5 6; do \
         pip install --no-deps -r /tmp/sisa.txt opencv-python-headless==5.0.0.93 && ok=1 && break; \
         echo "pip gagal (percobaan $i dari 6), mengulang..."; sleep 10; \
       done \
    && [ "$ok" = 1 ] \
    && rm /tmp/sisa.txt
# Pemeriksaan saat membangun: gagal di sini, bukan saat kontainer sudah berjalan. HOME dan YOLO_CONFIG_DIR sementara supaya berkas
# pengaturan Ultralytics tidak dibuat oleh root di /data. Hanya OpenCV headless yang boleh ada.
RUN HOME=/tmp YOLO_CONFIG_DIR=/tmp/yolo python -c "import cv2, numpy, torch, openvino, sklearn, ultralytics; print('cv2', cv2.__version__)" \
    && pip show opencv-python-headless >/dev/null \
    && ! pip show opencv-python >/dev/null 2>&1
# Model Whisper base untuk peringatan kata kasar (±150 MB). Lapisan sendiri sebelum kode, supaya tidak diunduh ulang tiap kode berubah.
# Diulang sampai 6 kali: koneksi VPS ke luar sering terputus. Berkas yang kurang membuat pembangunan gagal di sini, bukan saat dipakai.
RUN --mount=type=cache,target=/root/.cache/huggingface \
    for i in 1 2 3 4 5 6; do \
      HF_HOME=/root/.cache/huggingface python -c "from faster_whisper import download_model; download_model('base', output_dir='/app/models/whisper-base')" && ok=1 && break; \
      echo "unduh Whisper gagal (percobaan $i dari 6), mengulang..."; sleep 10; \
    done \
    && [ "$ok" = 1 ] \
    && test -s /app/models/whisper-base/model.bin && test -s /app/models/whisper-base/config.json \
    && test -s /app/models/whisper-base/tokenizer.json && test -s /app/models/whisper-base/vocabulary.txt
COPY kata-kasar.txt ./
COPY sahabat ./sahabat
COPY cloud ./cloud
COPY models/fall_model.joblib models/violence_model.joblib ./models/
COPY models/yolo11n-pose_416_openvino_model ./models/yolo11n-pose_416_openvino_model
ENV SAHABAT_CLOUD_PEMROSES=1 SAHABAT_CLOUD_MAKS_KAMERA=3 SAHABAT_CLOUD_MAKS_PER_SEKOLAH=2 SAHABAT_CLOUD_SUARA=1 SAHABAT_CLOUD_MAKS_SUARA=2
USER sahabat
CMD ["python", "-m", "cloud"]
