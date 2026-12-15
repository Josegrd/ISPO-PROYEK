# Memasang layanan cloud SAHABAT di VPS

Yang dipasang di sini baru **akun sekolah, pairing perangkat, dan penerimaan kejadian**. Pemrosesan kamera lewat browser
dan unggah klip belum ada. Jangan membuka layanan ini ke siswa atau orang tua sebelum bagian itu selesai dan ada
persetujuan orang tua.

## Jalur cepat dengan Docker (disarankan)
Menghindari urusan `apt`, `venv`, dan paket sistem di VPS. Prasyarat: Docker Engine dengan plugin Compose di VPS
(`curl -fsSL https://get.docker.com | sh`; skrip itu menjalankan perintah sebagai root, jadi baca dulu bila ragu).
```
cd /root/projects/ispo-project && git pull
make undangan          # membuat secrets/undangan dan menampilkan kodenya (catat)
make up-caddy JARINGAN=<jaringan docker milik Caddy Anda>     # VPS yang SUDAH punya Caddy (langkah di bawah)
# make up-proxy        # HANYA untuk VPS tanpa proxy: menjalankan Caddy baru di port 80/443 (akan bentrok bila sudah ada)
make log               # ikuti log
make uji-beban         # ukur kapasitas dengan batas CPU yang sama dengan layanan
make cadang            # cadangan basis data ke cadangan/
```
**VPS yang sudah punya Caddy (seperti `srv1031640`).** Jangan jalankan `make up-proxy`: port 80/443 sudah dipegang.
1. Cari jaringan Docker milik Caddy dan cara Caddyfile-nya dipasang:
   ```
   docker inspect caddy --format '{{json .NetworkSettings.Networks}}'
   docker inspect caddy --format '{{json .Mounts}}'
   ```
2. `make up-caddy JARINGAN=<nama jaringan dari langkah 1>` (kontainer bernama `sahabat-cloud` ikut ke jaringan itu).
3. Tambahkan satu blok ke Caddyfile yang dipakai Caddy tersebut (blok situs lain tidak diubah), dan simpan cadangannya dulu:
   ```
   cp /root/Caddyfile /root/Caddyfile.bak
   cat >> /root/Caddyfile <<'EOF'

   ispo.osaosi.id {
       encode gzip zstd
       reverse_proxy sahabat-cloud:8800
       header {
           Strict-Transport-Security "max-age=31536000"
           -Server
       }
   }
   EOF
   docker exec caddy caddy validate --config /etc/caddy/Caddyfile      # periksa dulu; sesuaikan jalur dari langkah 1
   docker exec caddy caddy reload   --config /etc/caddy/Caddyfile
   ```
   Bila `validate` gagal, kembalikan dengan `cp /root/Caddyfile.bak /root/Caddyfile`. `reload` tidak memutus situs lain.
4. Record DNS A `ispo.osaosi.id` harus sudah mengarah ke IP VPS; Caddy mengurus sertifikatnya sendiri.
- `SAHABAT_TARGET=ringan make up` hanya menjalankan akun/pairing/kejadian (gambar kecil); bawaannya `penuh` (dengan kamera).
- Kontainer berjalan sebagai pengguna biasa, sistem berkas baca-saja, dan dibatasi 3 CPU dan 4 GB RAM (ubah lewat
  `SAHABAT_CPUS` dan `SAHABAT_MEM`) supaya layanan lain di VPS tidak terganggu.
- **Belum diuji:** gambar Docker belum pernah saya bangun (mesin Docker tidak berjalan saat ini); hanya sintaks compose yang
  sudah divalidasi. Bila `make up` gagal di tengah pembangunan, kirim pesan galatnya.

Bagian di bawah adalah jalur manual tanpa Docker.

Prasyarat: Ubuntu 24.04, akses `root` atau `sudo`, dan **nama domain** yang diarahkan ke IP VPS (untuk HTTPS).
Tanpa domain, pakai Cloudflare Tunnel (lihat bagian bawah), jangan membuka port 8800 langsung ke internet.

## 1. Pengguna khusus dan folder
```
useradd --system --home /opt/sahabat-cloud --create-home --shell /usr/sbin/nologin sahabat
install -d -o sahabat -g sahabat -m 750 /var/lib/sahabat-cloud
install -d -o root -g sahabat -m 750 /etc/sahabat-cloud
```

## 2. Kode dan lingkungan Python (hanya folder `cloud/`)
```
cd /root/projects/ispo-project            # repo yang sudah Anda clone
git pull
cp -r cloud requirements-cloud.txt /opt/sahabat-cloud/
chown -R sahabat:sahabat /opt/sahabat-cloud
export PATH="$HOME/.local/bin:$PATH"       # uv
uv venv /opt/sahabat-cloud/venv --python 3.12
uv pip install --python /opt/sahabat-cloud/venv/bin/python -r /opt/sahabat-cloud/requirements-cloud.txt
chown -R sahabat:sahabat /opt/sahabat-cloud/venv
```

## 3. Kode undangan (hanya Anda yang tahu)
```
head -c 24 /dev/urandom | base64 | tr -d '=+/' > /etc/sahabat-cloud/undangan
chown root:sahabat /etc/sahabat-cloud/undangan && chmod 640 /etc/sahabat-cloud/undangan
cat /etc/sahabat-cloud/undangan            # catat; berikan hanya kepada sekolah yang Anda izinkan
```
Tanpa berkas ini pendaftaran **ditutup**.

## 4. Layanan systemd
`/etc/systemd/system/sahabat-cloud.service`:
```
[Unit]
Description=SAHABAT Cloud
After=network.target

[Service]
User=sahabat
Group=sahabat
WorkingDirectory=/opt/sahabat-cloud
Environment=HOME=/var/lib/sahabat-cloud
Environment=SAHABAT_CLOUD_DB=/var/lib/sahabat-cloud/cloud.db
Environment=SAHABAT_CLOUD_UNDANGAN_FILE=/etc/sahabat-cloud/undangan
Environment=SAHABAT_CLOUD_PROXY=1
ExecStart=/opt/sahabat-cloud/venv/bin/python -m cloud
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=/var/lib/sahabat-cloud

[Install]
WantedBy=multi-user.target
```
```
systemctl daemon-reload && systemctl enable --now sahabat-cloud
systemctl status sahabat-cloud --no-pager
curl -s http://127.0.0.1:8800/api/saya        # harus menjawab {"ok":false,"error":"Belum masuk."}
```

## 5. HTTPS dengan Caddy (domain: `ispo.osaosi.id`; arahkan record A domain itu ke IP VPS lebih dulu)
Pasang Caddy dari repositori resminya (mirror apt bawaan VPS Anda sempat menolak, jadi pakai petunjuk di caddyserver.com),
lalu `/etc/caddy/Caddyfile`:
```
ispo.osaosi.id {
    reverse_proxy 127.0.0.1:8800
}
```
```
systemctl reload caddy
```
`SAHABAT_CLOUD_PROXY=1` hanya aman karena layanan mendengarkan `127.0.0.1` dan hanya Caddy yang bisa menjangkaunya.

## 6. Firewall (jangan memutus SSH Anda sendiri)
```
ufw allow OpenSSH
ufw allow 80,443/tcp
ufw enable
```
Port 8800 **tidak** dibuka.

## 7. Daftar sekolah pertama
```
curl -s https://ispo.osaosi.id/api/daftar -H 'Content-Type: application/json' \
  -d '{"sekolah":"SMP N 29 Semarang","email":"anda@contoh.id","sandi":"<sandi panjang>","undangan":"<isi berkas undangan>"}'
```

## 8. Mengaktifkan kamera lewat browser (opsional, butuh paket penuh)
Fitur ini menjalankan YOLO di server, jadi butuh lingkungan Python penuh (torch CPU, OpenVINO, ultralytics), bukan yang ringan.
```
# kode dan model (kecuali data dan lingkungan lokal)
cp -r /root/projects/ispo-project/{sahabat,cloud,models,requirements.lock} /opt/sahabat-cloud/
rm -rf /opt/sahabat-cloud/models/whisper-base
chown -R sahabat:sahabat /opt/sahabat-cloud

# lingkungan penuh, terpisah dari yang ringan
export PATH="$HOME/.local/bin:$PATH"
uv venv /opt/sahabat-cloud/venv-penuh --python 3.12
uv pip install --python /opt/sahabat-cloud/venv-penuh/bin/python --index-url https://download.pytorch.org/whl/cpu torch==2.15.0 torchvision==0.29.2
grep -v -E '^(torch|torchvision|opencv-python)==' /opt/sahabat-cloud/requirements.lock > /tmp/lock-sisa.txt
uv pip install --python /opt/sahabat-cloud/venv-penuh/bin/python -r /tmp/lock-sisa.txt opencv-python-headless==5.0.0.93
chown -R sahabat:sahabat /opt/sahabat-cloud/venv-penuh
```
Lalu di `/etc/systemd/system/sahabat-cloud.service` ganti `ExecStart` ke `/opt/sahabat-cloud/venv-penuh/bin/python -m cloud`
dan tambahkan:
```
Environment=SAHABAT_CLOUD_PEMROSES=1
Environment=SAHABAT_CLOUD_MAKS_KAMERA=3
Environment=SAHABAT_CLOUD_MAKS_PER_SEKOLAH=2
Environment=YOLO_CONFIG_DIR=/var/lib/sahabat-cloud/ultralytics
```
```
systemctl daemon-reload && systemctl restart sahabat-cloud
```
Buka `https://ispo.osaosi.id`, masuk, centang persetujuan, lalu **Mulai kamera**. Caddy meneruskan WebSocket (`/ws/kamera`)
tanpa setelan tambahan.

Privasi bawaan: klip **tidak disimpan** sampai admin sekolah menyalakannya dan menyatakan persetujuan orang tua; bila disimpan,
kepala dipikselkan. Layanan mematikan telemetri OpenVINO dan Ultralytics saat menyala (`sahabat/privasi.py`).
Batas kapasitas (3 kamera total, 2 per sekolah) sengaja konservatif: uji beban VPS ini menunjukkan ±4–5 kamera pada 10
penilaian per detik, tetapi itu perkiraan dari gambar tanpa orang.

## Yang belum ada (jangan dijanjikan)
Menonton klip lewat dasbor (klip tersimpan di `/var/lib/sahabat-cloud/klip/<id sekolah>/` tetapi belum ada halaman untuk
membukanya), notifikasi, penghubung untuk CCTV, dan unggah audio.

## Tanpa domain: Cloudflare Tunnel
Pasang `cloudflared` dan arahkan tunnel ke `http://127.0.0.1:8800`. Port tetap tertutup, dan HTTPS ditangani Cloudflare.
Kebijakan privasi Cloudflare ikut berlaku untuk lalu lintasnya, jadi pertimbangkan itu sebelum anak sekolah dilayani.
