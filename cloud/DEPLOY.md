# Memasang layanan cloud SAHABAT di VPS

Layanan ini memuat akun sekolah dan superadmin, kamera lewat browser/HP dan CCTV (lewat penghubung), Riwayat beserta klip,
notifikasi WhatsApp, AI penentu, pendengar kata kasar, pengenalan wajah, sensor WiFi, dan belajar di latar. Klip dan data wajah
siswa hanya boleh dipakai setelah sekolah memperoleh persetujuan orang tua/wali.

## Pindah ke repo baru (sekali saja)
Kode sekarang diambil dari `https://github.com/naufaldenta/ISPO-PROYEK`. Riwayatnya bukan lanjutan repo lama, jadi `git pull`
biasa akan menolak. Di folder yang sama (agar `.env` dan `secrets/` tetap ada):
```
cd /root/projects/ispo-project
make cadang                                   # cadangan basis data dulu
git remote set-url origin https://github.com/naufaldenta/ISPO-PROYEK.git
git fetch origin && git reset --hard origin/main
```
`git reset --hard` hanya mengganti berkas yang dilacak git; `.env`, `secrets/`, `cadangan/`, dan data di volume Docker
(`sahabat_data`) tidak tersentuh. Setelah itu lanjut ke langkah di bawah.

## Memperbarui VPS (deploy ulang)
```
cd /root/projects/ispo-project && git pull
make up-caddy          # membangun ulang image lalu menjalankan ulang layanan; pertama kali lebih lama (unduh Whisper dan model wajah)
make log               # tunggu sampai tidak ada galat, lalu buka situsnya
```
- Model penilai, model pose, dan bekal belajar di latar (`models/bekal`, ±97 MB) sudah ikut repo dan image. Tidak ada berkas yang
  perlu disalin manual. Whisper dan model wajah diunduh saat image dibangun.
- Kunci dan token diisi di berkas `.env` di samping `docker-compose.yml` (tidak masuk git): `SAHABAT_FONNTE_TOKEN` (WhatsApp),
  `SAHABAT_AI_KEY` (SumoPod) dan/atau `SAHABAT_OPENAI_KEY` / `SAHABAT_QWEN_KEY` (AI), serta
  `SAHABAT_CLOUD_URL_PUBLIK=https://ispo.osaosi.id` (tautan di pesan WhatsApp). Kosong = fitur itu mati; layanan tetap jalan.
- Tenaga: bawaan layanan memakai paling banyak 6 CPU dan 10 GB RAM (cocok untuk VPS 8 CPU / 16 GB; sisanya untuk Caddy dan
  proyek lain). Ubah dengan `SAHABAT_CPUS` dan `SAHABAT_MEM` di `.env`.
- Superadmin pertama (sekali saja): `make buat-superadmin EMAIL=... NAMA="Pusat Sahabat Sekolah"`.

## Jalur cepat dengan Docker (disarankan)
Menghindari urusan `apt`, `venv`, dan paket sistem di VPS. Prasyarat: Docker Engine dengan plugin Compose di VPS
(`curl -fsSL https://get.docker.com | sh`; skrip itu menjalankan perintah sebagai root, jadi baca dulu bila ragu).
```
cd /root/projects/ispo-project && git pull
make undangan          # membuat secrets/undangan dan menampilkan kodenya (catat)
make up-caddy          # VPS yang SUDAH punya Caddy (langkah di bawah)
# make up-proxy        # HANYA untuk VPS tanpa proxy: menjalankan Caddy baru di port 80/443 (akan bentrok bila sudah ada)
make log               # ikuti log
make uji-beban         # ukur kapasitas dengan batas CPU yang sama dengan layanan
make cadang            # cadangan basis data ke cadangan/
```
**VPS yang sudah punya Caddy (seperti `srv1031640`).** Jangan jalankan `make up-proxy`: port 80/443 sudah dipegang.
Pola di VPS itu: tiap proyek punya jaringan Docker sendiri dan kontainer `caddy` bergabung ke semuanya; Caddyfile di-mount dari
`/root/Caddyfile` (baca-saja) ke `/etc/caddy/Caddyfile`. SAHABAT mengikuti pola yang sama dan **tidak** masuk ke jaringan proyek lain
(layanan ini memegang data anak sekolah).
1. `make up-caddy` menjalankan layanan di jaringan sendiri (`sahabat-network`) lalu menyambungkan kontainer `caddy` ke jaringan itu
   (`CADDY=nama-lain make up-caddy` bila kontainernya bernama lain). Penyambungan lewat `docker network connect` bertahan saat Caddy
   di-restart, tetapi **hilang bila kontainer Caddy dibuat ulang** oleh compose-nya sendiri. Supaya permanen, tambahkan di compose Caddy
   Anda (yang memuat volume `root_caddy_data`):
   ```
   services:
     caddy:
       networks: [..., sahabat-network]     # tambahkan ke daftar yang sudah ada
   networks:
     sahabat-network:
       external: true
   ```
2. Pastikan layanan sehat: `docker ps --filter name=sahabat-cloud` (harus `healthy`), dan `make log` tidak menampilkan galat.
3. Tambahkan satu blok ke `/root/Caddyfile` (blok situs lain tidak diubah), dan simpan cadangannya dulu. Gunakan `cat >>` seperti di bawah:
   berkas itu di-mount satu per satu, jadi penyunting yang membuat berkas baru (mis. `sed -i`) membuat Caddy tetap membaca versi lama
   sampai kontainernya di-restart.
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
   docker exec caddy caddy validate --config /etc/caddy/Caddyfile      # periksa dulu
   docker exec caddy caddy reload   --config /etc/caddy/Caddyfile
   ```
   Bila `validate` gagal, kembalikan dengan `cp /root/Caddyfile.bak /root/Caddyfile`. `reload` tidak memutus situs lain.
4. Record DNS A `ispo.osaosi.id` harus sudah mengarah ke IP VPS; Caddy mengurus sertifikatnya sendiri.
- `SAHABAT_TARGET=ringan make up` hanya menjalankan akun/pairing/kejadian (gambar kecil); bawaannya `penuh` (dengan kamera).
- Kontainer berjalan sebagai pengguna biasa, sistem berkas baca-saja, dan dibatasi 3 CPU dan 4 GB RAM (ubah lewat
  `SAHABAT_CPUS` dan `SAHABAT_MEM`, bawaan 6 CPU dan 10 GB) supaya layanan lain di VPS tidak terganggu.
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

## Tingkat hak, pengelolaan pengguna, log, dan analitik
Hanya tiga tingkat hak (grup akun BUKAN tingkat hak):
- **Superadmin**: semuanya, di semua akun. Hanya bisa diberikan dari baris perintah di server (`make superadmin` / `make buat-superadmin`).
- **Admin sekolah** (peran `admin`): mengatur semua di sekolahnya, termasuk menambah, mengubah, menonaktifkan, dan menghapus akun admin dan guru
  (tombol **Pengguna**), pengaturan, perangkat, dan notifikasi. Sekolah wajib punya minimal satu admin aktif.
- **Guru** (peran `guru`, mis. satu akun per kelas): melihat kamera dan Riwayat, memeriksa alarm, dan **memasang Penyambung** untuk akunnya (unduh paket
  Windows/Mac/Linux dari dialog Kamera; setiap unduhan tercatat di log). Tidak bisa mengubah pengaturan, perangkat yang sudah ada, atau pengguna.
Semua pengguna bisa mengganti kata sandinya sendiri lewat tombol **Akun saya**.

Panel **Superadmin** (menu samping, dibuka-tutup dengan tombol hamburger): Ringkasan (analitik dengan rentang waktu, perbandingan periode lalu,
tren, jam tersibuk, peta panas, peringkat akun, perangkat, IP, sedang aktif), Aktivitas (log siapa melakukan apa dan dari mana, bisa disaring
dan diunduh CSV), Akun sekolah (ubah nama, nonaktifkan, hapus dengan mengetik nama akun), Pengguna, Grup, Pemeriksa, Belajar otomatis, Data wajah.
- Basis data lama diperbarui otomatis saat layanan menyala (kolom dan tabel baru ditambahkan); tidak perlu migrasi manual. Lakukan `make cadang` dulu.
- Log aktivitas disimpan 90 hari lalu dibuang sendiri. Yang dicatat: masuk, gagal masuk, keluar, dan perubahan pengaturan atau pengguna beserta alamat IP
  dan jenis perangkat. Kata sandi dan token tidak pernah dicatat.
- Menonaktifkan pengguna atau akun langsung mengeluarkan semua sesinya; menghapus akun menghapus permanen pengguna, perangkat, kejadian, klip, dan data wajahnya.

## Superadmin, grup akun, dan banyak kamera

- **Superadmin pertama** (sekali saja; kata sandi ditanyakan dan tidak tampil di layar):
  `make buat-superadmin EMAIL=pusat@contoh.id NAMA="Pusat Sahabat Sekolah"`. Akun yang sudah ada dijadikan superadmin dengan
  `make superadmin EMAIL=anda@contoh.id`. Tanpa Docker: `python -m cloud.admin buat-superadmin EMAIL NAMA` / `superadmin EMAIL` /
  `bukan-superadmin EMAIL` (dengan `SAHABAT_CLOUD_DB` menunjuk ke basis data).
- Setelah masuk, superadmin melihat tombol **Superadmin**: membuat akun, mengganti kata sandi akun, membuat grup, dan memasukkan akun ke grup.
- **Bawaan tiap akun berdiri sendiri.** Akun dalam satu grup dipantau sebagai satu sistem: kamera semua anggota tampil di halaman tiap
  anggota (nama kamera diawali nama akunnya), Riwayat digabung, dan notifikasi WhatsApp dikirim ke nomor semua anggota. Pengaturan kamera
  (zona, posisi) tetap hanya bisa diubah oleh admin akun pemilik kamera. Mengeluarkan akun dari grup langsung memutus tampilan gabungannya.
- **Banyak kamera dalam satu akun:** buka situs di beberapa HP/laptop dengan akun yang sama (tiap perangkat satu kamera), atau di laptop
  dengan kamera internal + USB buka **Kamera → Kamera tambahan di perangkat ini**. CCTV tetap lewat penghubung.
- Batas kamera yang dinilai serentak: `SAHABAT_CLOUD_MAKS_KAMERA` (bawaan 16, seluruh server) dan `SAHABAT_CLOUD_MAKS_PER_SEKOLAH`
  (bawaan 6, per akun) di `.env`. Setelah VPS dipasang, ukur dengan `make uji-beban`: alat itu menunjukkan berapa kamera yang masih
  mencapai target (bawaan 5 penilaian per detik tiap kamera); isi batas sesuai hasilnya, atau tambah CPU. `make uji-beban MAKS=12`
  mencoba sampai 12 kamera.
- **Laju penilaian per kamera (FPS):** `SAHABAT_CLOUD_FPS` (bawaan 15, boleh 5-30). Browser mengikuti angka yang diumumkan server saat sambung, dan
  konfirmasi alarm (jatuh 3 dari 5, kekerasan 6 dari 10, dilatih pada 10 Hz) ikut diskalakan supaya lamanya tetap sama. Angka ini hanya BATAS ATAS:
  kapasitas server dibagi semua kamera yang menyala, jadi kalau FPS di layar (chip FPS) lebih rendah dari ini, servernya sudah penuh. Cek dulu angka
  "proses server / jeda jaringan" di chip: proses besar (mis. di atas 80 ms) = CPU server kewalahan. Cara menambah laju, berurutan dari yang termurah:
  (1) `make uji-beban` untuk tahu kapasitas sebenarnya; (2) kurangi kamera yang menyala serentak (`SAHABAT_CLOUD_MAKS_KAMERA`); (3)
  tambah `SAHABAT_CPUS`. Ukuran masukan model (`SAHABAT_CLOUD_IMGSZ`) sengaja dibiarkan 416: menurunkannya membuat orang yang jauh kurang terdeteksi.
- **Thread inferensi:** kuota `cpus` Docker tidak membatasi jumlah inti yang dilihat OpenVINO, sehingga thread saling menunggu dan laju anjlok.
  Saat menyala, server membaca kuota cgroup dan membatasi thread sebanyak itu (log: `[cpu] thread inferensi: N`). `SAHABAT_CLOUD_CPU=<n>` memaksa angkanya.
- **Pose per kamera di proses sendiri (`SAHABAT_CLOUD_POSE_PROSES=1`, bawaan mati):** uji beban VPS 8 vCPU menunjukkan semua model dalam SATU proses hanya
  15-21 penilaian/detik total, sedangkan satu proses per kamera 43-63 (OpenVINO berbagi satu kolam thread dalam proses). Dengan saklar ini tiap sesi kamera
  memakai proses pekerja sendiri yang dipasangkan ke kelompok inti miliknya (`cloud/pose_proses.py`); memori naik sekitar 0,5-1 GB per kamera dan kamera baru
  butuh waktu memuat model (model cadangan disiapkan lebih dulu). Cara memakainya: ubah `.env`, `docker compose up -d cloud`, lalu bandingkan angka chip FPS
  sebelum dan sesudah. Kembali ke perilaku lama cukup dengan menghapus baris itu. Ukur bersih dengan `docker compose stop cloud` lalu `make uji-beban`
  (mode `proses` = gambaran target saklar ini; mode `satu-proses` = perilaku bawaan).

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
Environment=SAHABAT_CLOUD_MAKS_KAMERA=16
Environment=SAHABAT_CLOUD_MAKS_PER_SEKOLAH=6
Environment=YOLO_CONFIG_DIR=/var/lib/sahabat-cloud/ultralytics
```
```
systemctl daemon-reload && systemctl restart sahabat-cloud
```
Buka `https://ispo.osaosi.id`, masuk, centang persetujuan, lalu **Mulai kamera**. Caddy meneruskan WebSocket (`/ws/kamera`)
tanpa setelan tambahan.

Privasi bawaan: klip **tidak disimpan** sampai admin sekolah menyalakannya dan menyatakan persetujuan orang tua; bila disimpan,
wajah dan video TIDAK disamarkan (barang bukti; syaratnya persetujuan orang tua). Layanan mematikan telemetri OpenVINO dan Ultralytics saat menyala (`sahabat/privasi.py`).
Batas kapasitas (3 kamera total, 2 per sekolah) sengaja konservatif: uji beban VPS ini menunjukkan ±4–5 kamera pada 10
penilaian per detik, tetapi itu perkiraan dari gambar tanpa orang.

## Mikrofon dan kata kasar (Whisper)
Gambar `penuh` membawa model Whisper base (±150 MB, **diunduh saat `make up` membangun gambar**, diulang sampai 6 kali bila koneksi
putus) dan `kata-kasar.txt`. Tombol **Kata kasar** di halaman membuka mikrofon perangkat dan mengirim suara ke `/ws/suara`.
- Suara dikenali di memori lalu **dibuang**: tidak direkam, teks ucapan tidak disimpan, dan yang kembali ke halaman hanya kata
  tersensor (`a***u`). Tidak ada berkas atau log suara di server (dibuktikan tes).
- Model dimuat sekali dan dipakai bersama semua sesi. Batas bawaan 4 pendengar total dan 2 per sekolah (`SAHABAT_CLOUD_MAKS_SUARA`, `SAHABAT_CLOUD_MAKS_SUARA_SEKOLAH`).
  Satu pendengar = satu perangkat atau tab yang menyalakan kamera. Pesan 'Pendengar kata kasar sedang penuh' berarti batas itu tercapai (mis. laptop dan HP sekaligus).
  Matikan fiturnya dengan menghapus `SAHABAT_CLOUD_SUARA=1`.
- Beberapa detik pertama setelah tombol dinyalakan (status "memuat") suara belum dikenali; tunggu tulisan **HIDUP**.
- Akurasi Whisper base terbatas untuk logat daerah dan ucapan pendek; terbaik dengan pembicara dekat mikrofon.
- CPU: tiap ucapan memakai ±1–2 detik satu inti. Jangan menyalakan banyak pendengar di VPS yang juga memproses kamera.

## Notifikasi WhatsApp (Fonnte)
Saat alarm jatuh, indikasi kekerasan, atau kata kasar (mikrofon browser maupun audio CCTV) berbunyi, server mengirim pesan singkat ke nomor guru yang diatur admin sekolah
(Pengaturan → Notifikasi WhatsApp). Isi pesan hanya jenis kejadian, nama kamera/sumber, waktu, tautan, dan nama orang yang wajahnya dikenali (bila data wajah diisi); tanpa gambar, tanpa kata yang diucapkan.
1. Di folder proyek pada VPS, buat berkas `.env` (izin ketat, **jangan di-commit**; sudah ada di `.gitignore`):
   ```
   printf 'SAHABAT_FONNTE_TOKEN=ISI_TOKEN_FONNTE\nSAHABAT_CLOUD_URL_PUBLIK=https://ispo.osaosi.id\n' > .env && chmod 600 .env
   ```
2. `make up-caddy` (atau perintah `up` yang Anda pakai) agar kontainer membaca env baru.
3. Masuk sebagai admin → Pengaturan → isi nomor (mis. `081234567890`, maks. 5) → **Kirim pesan tes**.
- Tanpa token, fitur mati dan halaman memberi tahu. Token tidak pernah disimpan di basis data, tidak dicetak ke log, dan tidak lewat browser.
- Satu pesan per kamera dan jenis tiap 60 detik (kata kasar tiap 120 detik); pengiriman di thread terpisah, jadi internet putus tidak mengganggu deteksi.
- Perangkat WhatsApp di dashboard Fonnte harus berstatus *connect*; kuota pesan mengikuti paket Fonnte pemilik layanan.

## AI penentu (SumoPod, OpenAI, Qwen)
Mati sampai dua hal terpenuhi: minimal satu kunci penyedia ada di server, dan admin sekolah menyalakan AI.
1. Isi kunci di `.env` VPS (kunci BARU khusus server; `chmod 600 .env`), lalu `make up-caddy`:
   `SAHABAT_AI_KEY=` (SumoPod), `SAHABAT_OPENAI_KEY=` (OpenAI), `SAHABAT_QWEN_KEY=` (Qwen/DashScope internasional). Penyedia tanpa kunci
   dilewati. Urutan coba: `SAHABAT_AI_URUTAN=sumopod,openai,qwen` (bawaan). Model per penyedia: `SAHABAT_AI_MODEL` (bawaan claude-haiku-5-5) / `SAHABAT_AI_MODEL_KUAT` (gemini/gemini-3.5-flash),
   `SAHABAT_OPENAI_MODEL` (bawaan gpt-4.1-mini) / `SAHABAT_OPENAI_MODEL_KUAT` (gpt-4.1), `SAHABAT_QWEN_MODEL` (qwen-vl-plus) / `SAHABAT_QWEN_MODEL_KUAT`
   (qwen-vl-max). Batas harian hanya bila diisi: `SAHABAT_AI_BATAS_SEKOLAH`, `SAHABAT_AI_BATAS_TOTAL`, `SAHABAT_AI_BATAS_KATA_SEKOLAH` (kosong = tanpa batas).
2. Admin tiap akun: Pengaturan → nyalakan **Simpan klip** (dengan persetujuan orang tua); AI ikut menyala (bisa dimatikan terpisah).
3. Superadmin memilih cara AI dipakai per akun (panel Superadmin → daftar Akun):
   - **AI memutuskan + memindai saat ramai** (bawaan): alarm kekerasan model kita ditahan sampai AI menjawab (paling lama ±10 dtk) dan hanya
     dibatalkan bila AI yakin ≥0,8 itu bukan kekerasan. Selain itu kamera dipindai tiap ±3 dtk saat ada ≥2 orang yang bergerak (dan segera
     bila skor model kita mulai naik); AI bisa membunyikan alarm kekerasan atau jatuh yang terlewat model kita (sumber "AI" di Riwayat).
   - **AI hanya memeriksa alarm model kita:** tanpa pindai. **Model kita memutuskan, AI mencatat:** perilaku lama.
- **Bertingkat:** model murah menilai dulu; jawaban mencurigakan atau ragu dikonfirmasi model kuat, sebisa mungkin di penyedia lain.
- **Pindah otomatis:** penyedia yang galat langsung diganti penyedia berikutnya; tiga galat beruntun mengistirahatkan penyedia itu 2 menit.
  Semua penyedia gagal: alarm model kita tetap berbunyi seperti biasa (bila ragu, bunyikan).
- Yang dikirim: 4–6 gambar per penilaian, **kepala dipikselkan** dulu, resolusi rendah (`SAHABAT_AI_DETAIL=low`); gambar yang kepalanya tak bisa
  dipastikan atau tanpa orang terdeteksi tidak dikirim. Tubuh dan pakaian tetap terlihat, jadi persetujuan orang tua tetap wajib.
- **Bahan latih:** tiap jawaban AI disimpan di tabel `penilaian_ai` dan `data/latih_ai/<akun>/<tanggal>.jsonl.gz` (kerangka tubuh ±3 dtk, skor
  model kita, label AI; tanpa gambar). Panel superadmin menampilkan kecocokan model kita dengan AI, kejadian yang terlewat model kita, dan alarm
  keliru model kita. Model baru dari bahan ini hanya dipasang bila lolos gerbang (tidak boleh turun di tolok ukur lama).
- Biaya kira-kira sebanding dengan jumlah kamera × lama ramai × 20 penilaian/menit. Bila terlalu mahal: ganti cara AI ke "hanya memeriksa alarm",
  atau isi batas harian.
- **Pengenalan wajah (`cloud/wajah.py`, hanya paket penuh):** YuNet (menemukan wajah) + SFace (ciri wajah) dari OpenCV, di CPU server
  sendiri; wajah TIDAK dikirim ke AI. Berkas model `face_detection_yunet_2023mar.onnx` dan `face_recognition_sface_2021dec.onnx` (repositori
  opencv/opencv_zoo) di `SAHABAT_WAJAH_DIR` (bawaan `models/wajah`; image Docker mengunduhnya sendiri dengan checksum). Tanpa berkas itu fitur ini mati rapi: panel superadmin menulis
  "Model wajah belum terpasang" dan bagian lain tetap jalan.
  - Daftar: panel Superadmin -> Data wajah: pilih akun, nama, kelas, 1 atau 3 foto, centang persetujuan orang tua/wali. Foto dicek
    (satu wajah, lebar wajah >= 80 piksel, tidak buram, tidak terlalu gelap/terang); yang tidak layak ditolak dengan alasannya. Dari tiap foto
    dibuat 5 variasi buatan (cermin, terang, gelap, buram, kecil seperti CCTV). Foto disimpan di `/data/wajah/<akun>/<orang>/` (0600);
    Hapus = foto dan ciri dihapus permanen. Data wajah satu akun dipakai juga oleh anggota lain satu grup.
  - Dikenali: (1) guru memperbesar kartu kamera lalu mengeklik orang -> nama dari wajah di sekitar kepalanya pada frame yang sama;
    (2) saat alarm jatuh, kekerasan, atau kerumunan -> wajah di frame 2 detik terakhir; namanya tampil di kartu kamera, Riwayat
    ("Terlihat: Budi (7A)"), dan pesan WhatsApp. Tidak dijalankan tiap frame.
  - Nama hanya diberikan bila kemiripan >= 0,42 dan selisih dari orang kedua >= 0,05; selain itu "tidak dikenal". Kecocokan yang sangat
    yakin (>= 0,60) menambah ciri dari kamera (paling banyak 10 per orang, sekali per jam), tanpa menyimpan gambarnya.
  - Ambang ini belum diukur pada kamera sekolah; ukur dulu dengan foto beberapa siswa (yang sudah setuju) sebelum dipakai untuk WhatsApp.
- **Kerumunan (`cloud/ai_penentu.py`, hanya mode "penuh"):** >= 4 orang yang pusat badannya dalam sekitar satu tinggi badan dari satu
  orang (dengan ukuran badan sebanding) selama >= 4 detik -> AI ditanya khusus: apakah ada yang dikerubungi, dipojokkan, dipalak, atau
  dikeroyok. Jawaban "kerumunan" (>= 0,6, dikonfirmasi model kuat) membunyikan alarm: bilah merah bertuliskan KERUMUNAN MENCURIGAKAN,
  Riwayat berjenis `kerumunan`, dan WhatsApp. Kerumunan yang tetap ada (kelas, kantin) dipindai lagi sesudah 1, 2, 4, ... sampai 10 menit;
  sesudah bubar 10 detik jedanya kembali 1 menit. Penilaian kerumunan tidak ikut dihitung dalam kecocokan model kita (model kita tidak
  punya kelas kerumunan); panel superadmin menampilkannya terpisah.
- **Kata kasar, bullying verbal, dan suara darurat (AI pendengar, `cloud/ai_suara.py`):** Whisper di server tetap menjadi pemicu murah;
  AI yang bisa **mendengar** (bawaan `gemini/gemini-3.5-flash` lewat SumoPod, `SAHABAT_AI_MODEL_SUARA`) dipanggil hanya saat ada pemicu:
  1. Kata terdaftar dikenali -> AI mendengar ucapan itu + teks 30 detik terakhir. Peringatan dibuang hanya bila AI yakin >=0,7 itu bukan kata
     kasar; AI galat, ragu, atau mode "catat" = tetap diumumkan. Penjaga *salinan petunjuk* lama tetap jalan lebih dulu (tanpa biaya).
  2. Kata minta tolong ("tolong", "ampun", "lepasin", ...) -> AI mendengar ±5 detik + gambar kamera di tempat yang sama (kepala dipikselkan).
  3. Bunyi keras mendadak (>=15 dB di atas kebisingan ruangan) -> 2 detik kemudian AI mendengar 5 detik terakhir (+ gambar). Tertawa dan sorak
     dijawab "bukan".
  4. Percakapan biasa: tiap 15 detik teks 30 detik terakhir dibaca model murah (ejekan, ancaman, pengucilan); yang dicurigai dikonfirmasi
     dengan mendengar suaranya.
  Pemicu 2-4 hanya pada mode AI "penuh". Hasil: pita peringatan di halaman, Riwayat (jenis `kata_kasar` atau `suara_darurat`), dan WhatsApp.
  Bila AI mendengar minta tolong/jeritan DAN melihat kekerasan atau orang jatuh di kamera itu, alarm kamera ikut berbunyi (sumber "ai").
  Yang dikirim ke AI: potongan suara asli (paling lama 10 detik), teks pengenal, dan gambar berkepala terpikselkan. Yang disimpan sebagai
  bahan latih (hanya saat AI aktif): teks pengenal 30 detik + label AI; suaranya tidak. Persetujuan orang tua harus mencakup suara.
  Biaya: sekitar 30 token per detik suara; teks berkala ±500 token per 15 detik percakapan. Hanya penyedia dengan model pendengar yang
  dipakai untuk mendengar (Haiku dan GPT-4.1 tidak bisa); bila tidak ada yang menjawab, AI membaca teksnya saja.
  Kuota terpisah (bila diisi): `SAHABAT_AI_BATAS_KATA_SEKOLAH`. Belum diukur ulang pada set suara 96 kata kasar / 36 bersih (73/96): set itu
  tidak ada di server ini.
- Mematikan Simpan klip otomatis mematikan AI. Kuota habis = tidak ada gambar yang keluar, dan alarm model kita berbunyi seperti biasa.

## Belajar di latar (latih ulang penilai kekerasan tiap malam)

- Tiap malam pukul 02.00 WIB server melatih ulang penilai kekerasan dari bahan latih AI (`/data/latih_ai`), di proses terpisah dengan
  2 thread. Hanya jawaban AI yang yakin (>= 0,8) dan bukan dari suara yang dipakai. Kejadian 7 hari terakhir disisihkan untuk menguji.
  Latih baru jalan bila ada minimal 30 kejadian latih berumur lebih dari 7 hari (5 di antaranya kekerasan) dan 10 kejadian uji.
- **Bekal latih ikut repo dan image** (`models/bekal/bekal-kekerasan-1.joblib`, ±97 MB, dibuat di laptop dengan
  `python -m latih.bekal D:/sahabat-data --cek-ulang`). Bekal pengganti boleh disalin ke `/data/bekal/` dan dipakai lebih dulu.
  Server hanya memuat bekal yang SHA-256-nya sama dengan `SHA_BEKAL` di `cloud/belajar.py` (berkas joblib = pickle).
- Gerbang: di tiap tolok ukur lama (RLVS uji, AIRTLab uji, bus uji, UT) kekerasan yang terdeteksi tidak boleh turun dan alarm keliru tidak boleh
  naik dibanding model terpasang, dan di data sekolah 7 hari terakhir model baru harus lebih cocok dengan AI. Replay sesi webcam lama dan regresi
  NTU tidak ikut (hanya di laptop).
- Model yang dipakai kamera ada di volume (`/data/model`, versi di `/data/model/versi`), jadi tidak hilang saat deploy ulang. Bila image membawa
  model bawaan baru, model itu dipasang otomatis kecuali yang terpasang adalah hasil belajar.
- Panel Superadmin -> Belajar di latar: hasil latih terakhir, tabel angka lama -> baru, tombol Pasang (hanya versi yang lolos gerbang),
  Latih sekarang, dan Kembalikan model sebelumnya. Memasang langsung berlaku untuk semua kamera yang menyala.
- Mematikan jadwal malam: `SAHABAT_BELAJAR=0` (tombol Latih sekarang tetap ada).

## Mengumpulkan data latih (pose bullying yang terlewat)
- **Tombol "Simpan kejadian terlewat"** (baris atas halaman guru): bila guru melihat bullying yang tidak membunyikan alarm, ±30 detik terakhir
  kamera itu disimpan sebagai klip berlabel *terlewat* dan ditandai kejadian benar. Butuh Simpan klip aktif (persetujuan orang tua). Satu kali
  tiap 10 detik per kamera. Penyangga 30 detik hanya di memori; tidak ada rekaman terus-menerus.
- **Adegan peraga:** daftar adegan, aturan keselamatan, dan alur pelatihan ada di `docs/ADEGAN-PERAGA.md`; lembar persetujuan di
  `docs/PERSETUJUAN-PERAGA.md` (semua pemeran wajib; orang tua/wali untuk anak di bawah 18 tahun).
- Klip itu masuk jalur latih lewat `python -m latih.dari_riwayat data/klip/<sekolah> keluar/` (titik tubuh saja, tanpa gambar).

## Sensor WiFi (ESP32-S3 + esp-csi)
Penghubung dapat membawa sensor WiFi (ringkasan gerak per detik, tanpa data CSI mentah). Server meneruskannya ke halaman guru sekolah itu saja
dan tidak menyimpannya. Panduan, tampilan, dan uji kelayakan: `penghubung/PANDUAN-ESP-CSI.md`. Sensor tidak pernah membunyikan alarm.

## Yang belum diuji di sekolah (jangan dijanjikan)
Pengenalan wajah dengan banyak siswa (salah kenal antarorang), penanda kerumunan pada CCTV asli, pemeriksaan AI pada adegan
kekerasan dua orang, dan belajar di latar dengan data sekolah sungguhan.

## Tanpa domain: Cloudflare Tunnel
Pasang `cloudflared` dan arahkan tunnel ke `http://127.0.0.1:8800`. Port tetap tertutup, dan HTTPS ditangani Cloudflare.
Kebijakan privasi Cloudflare ikut berlaku untuk lalu lintasnya, jadi pertimbangkan itu sebelum anak sekolah dilayani.

## Dasbor RuView di server (opsional, tombol "Dasbor RuView" untuk admin)

Menampilkan dasbor server RuView resmi (peta sinyal, klasifikasi, dan lain-lain) dari data papan ESP32. Alurnya tanpa membuka port UDP ke internet:
papan -> penghubung -> sambungan WebSocket yang sudah terautentikasi -> server cloud -> UDP di jaringan Docker -> kontainer `sahabat-ruview` -> Caddy (kata sandi) -> browser.
Diuji ujung ke ujung dengan papan ESP32-S3 asli (versi lokal dengan Caddy tiruan di loopback); **belum diuji di VPS ini**, jadi lakukan langkah di bawah berurutan dan periksa tiap langkah.

Batas yang perlu diketahui: dasbor RuView **tidak memisahkan sekolah** (semua node tampil di satu dasbor), jadi relay hanya menyala untuk sekolah yang Anda sebut. Isinya
(pose, napas, jumlah orang) adalah klaim RuView yang belum divalidasi di proyek ini: tampilan tambahan, bukan dasar keputusan, dan tidak membunyikan alarm.
Kontainer dibatasi 1 CPU dan 1 GB bawaan (`SAHABAT_RUVIEW_CPUS`, `SAHABAT_RUVIEW_MEM`); VPS yang sama menjalankan YOLO, jadi pantau bebannya.

1. **DNS:** buat record A `ruview.ispo.osaosi.id` ke IP VPS (sama dengan `ispo.osaosi.id`).
2. **`.env`** di samping `docker-compose.yml` (izin 600, tidak masuk git). Token acak: `openssl rand -hex 32`; id sekolah: lihat baris di tabel `sekolah` atau tanya saya:
   ```
   SAHABAT_RUVIEW_TOKEN=<token acak 64 hex>
   SAHABAT_RUVIEW_HOST=ruview.ispo.osaosi.id
   SAHABAT_RUVIEW_UDP=ruview:5005
   SAHABAT_RUVIEW_SEKOLAH=1
   SAHABAT_RUVIEW_URL=https://ruview.ispo.osaosi.id/ui/index.html
   ```
3. **Jalankan:** `make up-ruview` (membangun ulang `cloud` dengan variabel baru dan menyalakan `sahabat-ruview`; Caddy sudah tersambung ke `sahabat-network` oleh `make up-caddy`).
4. **Kata sandi dasbor** (kata sandi ini terpisah dari akun SAHABAT):
   ```
   docker exec caddy caddy hash-password          # ketik kata sandi, salin hasilnya ($2a$...)
   ```
5. **Caddyfile** (`/root/Caddyfile`; cadangkan dulu dan ikuti cara `cat >>` di langkah 3 bagian Caddy di atas). Ganti `HASH` dan `TOKEN` (sama dengan `SAHABAT_RUVIEW_TOKEN`; berkas ini hanya
   bisa dibaca root, dan token tidak pernah dikirim ke browser karena Caddy yang menyuntikkannya):
   ```
   ruview.ispo.osaosi.id {
       basic_auth {
           admin HASH
       }
       @ws path /ws/*
       handle @ws {
           reverse_proxy sahabat-ruview:3001 {
               header_up Authorization "Bearer TOKEN"
           }
       }
       handle {
           reverse_proxy sahabat-ruview:3000 {
               header_up Authorization "Bearer TOKEN"
           }
       }
   }
   ```
   `docker exec caddy caddy validate --config /etc/caddy/Caddyfile` lalu `docker exec caddy caddy reload --config /etc/caddy/Caddyfile`.
6. **Periksa:**
   - `curl -s -o /dev/null -w "%{http_code}\n" https://ruview.ispo.osaosi.id/ui/index.html` harus **401** (minta kata sandi); dengan `-u admin:KATA_SANDI` harus 200.
   - Jalankan penghubung dengan sensor (`python -m penghubung jalan`): log harus memuat "Server RuView di cloud aktif untuk sekolah ini".
   - `docker logs sahabat-ruview | tail` tidak boleh penuh galat; buka dasbor, tab **Sensing** harus menampilkan "LIVE — ESP32 HARDWARE".
   - Di halaman SAHABAT (admin), chip sensor punya tautan "Dasbor RuView ↗".
7. **Mematikan:** hapus `SAHABAT_RUVIEW_UDP` dari `.env` lalu `make up-caddy` (relay dan tombol mati), dan `docker compose --profile ruview stop ruview`.

## Pasang papan dari browser (firmware di dalam image)
Halaman `/pasang-papan` (tombol di dialog Kamera, bagian Sensor WiFi, hanya admin) menulis firmware RuView ke papan ESP32-S3 dari browser lewat Web Serial. Firmware v0.8.16 (8 MB dan 4 MB) ikut
di dalam image (`/opt/sahabat-firmware`), diunduh saat `docker build` dari rilis resmi dengan checksum yang dipin: build gagal bila berkas berubah. Server hanya menyajikan berkas yang cocok dengan
`SHA256SUMS.txt`, dan browser memeriksanya lagi sebelum menulis. Kata sandi WiFi tidak melewati server. Untuk menjalankan tanpa Docker: `SAHABAT_FIRMWARE_DIR=data/esp32`.
Permissions-Policy situs mengizinkan `serial=(self)`. Perlu HTTPS (sudah, lewat Caddy).

## Bahasa, zona waktu, dan kata kasar per negara
- Bahasa tampilan dipilih tiap pengguna (bendera di layar masuk, atau **Akun saya**): Indonesia (bawaan), English, 中文, ไทย. Kamusnya satu sumber:
  `scripts/kamus.txt`; ubah lalu jalankan `python3 scripts/buat_kamus.py`.
- **Bahasa dan zona waktu sekolah** (Pengaturan sekolah, atau superadmin per akun) menentukan: bahasa pesan WhatsApp, jam di pesan itu, bahasa
  ucapan yang dikenali Whisper, dan daftar kata kasar yang dipakai: `kata-kasar.txt` (Indonesia), `kata-kasar-en.txt`, `kata-kasar-zh.txt`,
  `kata-kasar-th.txt`. Mandarin dan Thai dicocokkan sebagai potongan teks (tanpa spasi), jadi jangan menambahkan kata yang juga bagian dari kata biasa.
  Whisper `base` mengenal keempat bahasa, tetapi Mandarin dan Thai jauh lebih akurat dengan `SAHABAT_WHISPER_MODEL=small` di `.env`; modelnya
  (±460 MB) diunduh saat image dibangun, jadi jalankan `make up-caddy` lagi setelah mengubahnya. Aplikasi lokal:
  atur `SAHABAT_BAHASA=en` (atau zh, th) sebelum menyalakannya.
- Nomor WhatsApp luar negeri ditulis dengan awalan `+` dan kode negara (mis. `+66812345678`); pengiriman lewat Fonnte untuk nomor luar negeri
  bergantung pada paket Fonnte Anda.
- Analitik dan log memakai zona waktu browser pemirsa.
