# Memasang layanan cloud SAHABAT di VPS

Yang dipasang di sini baru **akun sekolah, pairing perangkat, dan penerimaan kejadian**. Pemrosesan kamera lewat browser
dan unggah klip belum ada. Jangan membuka layanan ini ke siswa atau orang tua sebelum bagian itu selesai dan ada
persetujuan orang tua.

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

## 5. HTTPS dengan Caddy (ganti `sahabat.contoh.id` dengan domain Anda)
Pasang Caddy dari repositori resminya (mirror apt bawaan VPS Anda sempat menolak, jadi pakai petunjuk di caddyserver.com),
lalu `/etc/caddy/Caddyfile`:
```
sahabat.contoh.id {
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
curl -s https://sahabat.contoh.id/api/daftar -H 'Content-Type: application/json' \
  -d '{"sekolah":"SMP N 29 Semarang","email":"anda@contoh.id","sandi":"<sandi panjang>","undangan":"<isi berkas undangan>"}'
```

## Yang belum ada (jangan dijanjikan)
Kamera lewat browser, unggah klip, dasbor web, notifikasi. Kapasitas pemrosesan video pada VPS ini: ±4–5 kamera pada
10 penilaian per detik (perkiraan dari uji beban, belum dengan beban nyata).

## Tanpa domain: Cloudflare Tunnel
Pasang `cloudflared` dan arahkan tunnel ke `http://127.0.0.1:8800`. Port tetap tertutup, dan HTTPS ditangani Cloudflare.
Kebijakan privasi Cloudflare ikut berlaku untuk lalu lintasnya, jadi pertimbangkan itu sebelum anak sekolah dilayani.
