# Layanan cloud SAHABAT.
#   docker build --target ringan -t sahabat-cloud:ringan .    akun, pairing, kejadian (kecil)
#   docker build --target penuh  -t sahabat-cloud:penuh  .    + kamera lewat browser (YOLO di server, CPU)
# Berjalan sebagai pengguna biasa; semua data ada di /data (volume). Dengar di 0.0.0.0:8800 DI DALAM kontainer:
# jangan dipetakan ke antarmuka publik, taruh di belakang proxy HTTPS (lihat docker-compose.yml).

FROM python:3.12-slim AS dasar
# PIP_DEFAULT_TIMEOUT/PIP_RETRIES: koneksi VPS ke files.pythonhosted.org kadang lambat; bawaan pip (15 dtk, 5 kali) tidak cukup.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=8 \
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
# sisanya dari PyPI. ultralytics MENUNTUT opencv-python (versi penuh, butuh libxcb/libGL) dan pip menariknya kembali walau sudah
# disaring dari lock. Dua distribusi OpenCV berbagi folder cv2/, jadi keduanya dibuang lalu hanya versi headless yang dipasang
# ulang (tanpa dependensi). Ditemukan 15 Desember 2026: tanpa langkah ini kontainer mati dengan "libxcb.so.1 not found".
RUN --mount=type=cache,target=/root/.cache/pip \
    grep -v -E '^(torch|torchvision|opencv-python)==' requirements.lock > /tmp/sisa.txt \
    && pip install -r /tmp/sisa.txt \
    && pip uninstall -y opencv-python opencv-python-headless \
    && pip install --no-deps opencv-python-headless==5.0.0.93 \
    && rm /tmp/sisa.txt
# Pemeriksaan saat membangun: gagal di sini, bukan saat kontainer sudah berjalan. HOME dan YOLO_CONFIG_DIR sementara supaya berkas
# pengaturan Ultralytics tidak dibuat oleh root di /data.
RUN HOME=/tmp YOLO_CONFIG_DIR=/tmp/yolo python -c "import cv2, numpy, torch, openvino, sklearn, ultralytics; print('cv2', cv2.__version__)" \
    && pip list 2>/dev/null | grep -i opencv
COPY sahabat ./sahabat
COPY cloud ./cloud
COPY models/fall_model.joblib models/violence_model.joblib ./models/
COPY models/yolo11n-pose_416_openvino_model ./models/yolo11n-pose_416_openvino_model
ENV SAHABAT_CLOUD_PEMROSES=1 SAHABAT_CLOUD_MAKS_KAMERA=3 SAHABAT_CLOUD_MAKS_PER_SEKOLAH=2
USER sahabat
CMD ["python", "-m", "cloud"]
