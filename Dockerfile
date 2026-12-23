# Layanan cloud SAHABAT.
#   docker build --target ringan -t sahabat-cloud:ringan .    akun, pairing, kejadian (kecil)
#   docker build --target penuh  -t sahabat-cloud:penuh  .    + kamera lewat browser (YOLO di server, CPU)
# Berjalan sebagai pengguna biasa; semua data ada di /data (volume). Dengar di 0.0.0.0:8800 DI DALAM kontainer:
# jangan dipetakan ke antarmuka publik, taruh di belakang proxy HTTPS (lihat docker-compose.yml).

# ---- firmware RuView untuk halaman Pasang papan (flash dari browser): rilis resmi v0.8.16-esp32 (MIT), checksum dipin; build gagal bila berkas berubah ----
FROM python:3.12-slim AS firmware
ADD --checksum=sha256:75b4d274a90bb9a25f995b6a4a5bdae479116ad52886a696f9f904c2521afccc https://github.com/ruvnet/RuView/releases/download/v0.8.16-esp32/esp32-csi-node-firmware-8mb.tar.gz /tmp/8mb.tar.gz
ADD --checksum=sha256:d9305ff9c9e9d0d736eb06c166c82e73a0aeef5c2377c63daff74426f9ceb53c https://github.com/ruvnet/RuView/releases/download/v0.8.16-esp32/esp32-csi-node-firmware-4mb.tar.gz /tmp/4mb.tar.gz
RUN mkdir -p /opt/sahabat-firmware/8mb /opt/sahabat-firmware/4mb \
    && tar xzf /tmp/8mb.tar.gz -C /opt/sahabat-firmware/8mb && tar xzf /tmp/4mb.tar.gz -C /opt/sahabat-firmware/4mb \
    && cd /opt/sahabat-firmware/8mb && sha256sum -c SHA256SUMS.txt && cd ../4mb && sha256sum -c SHA256SUMS.txt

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
COPY --from=firmware /opt/sahabat-firmware /opt/sahabat-firmware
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
# WHISPER_MODEL=base (bawaan, ±150 MB) atau small (±460 MB, lebih teliti untuk Mandarin dan Thai); dipilih lewat SAHABAT_WHISPER_MODEL di .env.
ARG WHISPER_MODEL=base
RUN --mount=type=cache,target=/root/.cache/huggingface \
    for i in 1 2 3 4 5 6; do \
      HF_HOME=/root/.cache/huggingface python -c "import os; from faster_whisper import download_model; n = os.environ['WHISPER_MODEL']; download_model(n, output_dir='/app/models/whisper-' + n)" && ok=1 && break; \
      echo "unduh Whisper gagal (percobaan $i dari 6), mengulang..."; sleep 10; \
    done \
    && [ "$ok" = 1 ] \
    && test -s /app/models/whisper-$WHISPER_MODEL/model.bin && test -s /app/models/whisper-$WHISPER_MODEL/config.json \
    && test -s /app/models/whisper-$WHISPER_MODEL/tokenizer.json && test -s /app/models/whisper-$WHISPER_MODEL/vocabulary.txt
# Model pengenalan wajah dari opencv/opencv_zoo (YuNet: MIT, SFace: Apache-2.0), commit dan checksum dipin; build gagal bila berkas berubah.
ADD --chmod=644 --checksum=sha256:8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4 \
    https://github.com/opencv/opencv_zoo/raw/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet/face_detection_yunet_2023mar.onnx /app/models/wajah/face_detection_yunet_2023mar.onnx
ADD --chmod=644 --checksum=sha256:0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79 \
    https://github.com/opencv/opencv_zoo/raw/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_recognition_sface/face_recognition_sface_2021dec.onnx /app/models/wajah/face_recognition_sface_2021dec.onnx
COPY kata-kasar*.txt ./
COPY sahabat ./sahabat
COPY penghubung ./penghubung
COPY requirements-penghubung.txt ./
COPY cloud ./cloud
COPY --from=firmware /opt/sahabat-firmware /opt/sahabat-firmware
COPY models/fall_model.joblib models/violence_model.joblib ./models/
COPY models/yolo11n-pose_416_openvino_model ./models/yolo11n-pose_416_openvino_model
COPY models/bekal ./models/bekal
ENV SAHABAT_WHISPER_MODEL=$WHISPER_MODEL SAHABAT_CLOUD_PEMROSES=1 SAHABAT_CLOUD_MAKS_KAMERA=3 SAHABAT_CLOUD_MAKS_PER_SEKOLAH=2 SAHABAT_CLOUD_SUARA=1 SAHABAT_CLOUD_MAKS_SUARA=2
USER sahabat
CMD ["python", "-m", "cloud"]
