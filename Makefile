# Perintah sehari-hari layanan cloud SAHABAT. Jalankan `make` untuk melihat daftarnya.
.DEFAULT_GOAL := bantuan
.PHONY: bantuan uji css build up up-caddy up-proxy up-ruview ruview-lokal down log undangan cadang uji-beban bersih superadmin buat-superadmin

PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
COMPOSE ?= docker compose
CADDY ?= caddy

bantuan: ## daftar perintah
	@grep -E "^[a-z-]+:.*## " $(MAKEFILE_LIST) | sed -E "s/^([a-z-]+):.*## (.*)/  make \1\t\2/"

css: ## buat ulang tema.css (lokal dan cloud) dari kelas yang dipakai; tanpa Node
	sh scripts/tailwind.sh

uji: ## jalankan seluruh tes proyek
	$(PYTHON) -m pytest -q

undangan: ## buat kode undangan pendaftaran (secrets/undangan, hanya bisa dibuka root)
	@test -f secrets/undangan || (mkdir -p secrets && chmod 700 secrets && head -c 24 /dev/urandom | base64 | tr -d "=+/" > secrets/undangan && chmod 444 secrets/undangan && echo "Dibuat: secrets/undangan")
	@echo "Kode undangan:" && cat secrets/undangan

build: ## bangun gambar (SAHABAT_TARGET=ringan atau penuh, bawaan penuh)
	$(COMPOSE) build cloud

up: undangan ## jalankan layanan di 127.0.0.1:8800 (tanpa proxy)
	$(COMPOSE) up -d --build cloud

up-ruview: ## dasbor RuView di server (setelah up-caddy; butuh SAHABAT_RUVIEW_TOKEN dan baris SAHABAT_RUVIEW_* di .env; lihat cloud/DEPLOY.md)
	@grep -Eq '^SAHABAT_RUVIEW_TOKEN=.{32,}' .env || { echo 'Isi SAHABAT_RUVIEW_TOKEN di .env dulu (minimal 32 karakter, mis. dari: openssl rand -hex 32). Lihat cloud/DEPLOY.md.'; exit 1; }
	$(COMPOSE) --profile ruview up -d ruview cloud
	@docker network connect sahabat-network $(CADDY) 2>/dev/null || true

ruview-lokal: ## dasbor RuView di komputer ini (butuh Docker/OrbStack): http://localhost:3000/ui/index.html
	docker compose -f docker-compose.ruview-lokal.yml up -d

up-caddy: undangan ## jalankan layanan, lalu sambungkan Caddy yang SUDAH ada ke jaringannya (CADDY=nama kontainer)
	$(COMPOSE) up -d --build cloud
	@docker network connect sahabat-network $(CADDY) 2>/dev/null || true
	@docker inspect $(CADDY) --format '{{range $$k,$$v := .NetworkSettings.Networks}}{{$$k}} {{end}}' | tr ' ' '\n' | grep -qx sahabat-network \
		&& echo "Caddy '$(CADDY)' tersambung ke sahabat-network. Tambahkan blok situs ke Caddyfile (lihat cloud/DEPLOY.md)." \
		|| (echo "GAGAL menyambungkan '$(CADDY)'. Cek nama kontainer Caddy: docker ps" && exit 1)

up-proxy: undangan ## jalankan layanan + Caddy BARU (port 80/443; JANGAN bila VPS sudah punya Caddy)
	$(COMPOSE) --profile proxy up -d --build

down: ## hentikan semuanya (data tetap ada di volume)
	$(COMPOSE) --profile proxy down

log: ## ikuti log layanan
	$(COMPOSE) logs -f --tail=100 cloud

cadang: ## salin cadangan basis data ke cadangan/cloud-TANGGAL.db
	@mkdir -p cadangan && chmod 700 cadangan
	$(COMPOSE) exec -T cloud python -c "import sqlite3; s = sqlite3.connect(\"/data/cloud.db\"); d = sqlite3.connect(\"/data/cadangan.db\"); s.backup(d); d.close()"
	$(COMPOSE) cp cloud:/data/cadangan.db cadangan/cloud-$$(date +%F).db
	@chmod 600 cadangan/*.db && ls -l cadangan

uji-beban: ## ukur berapa kamera muat di server ini (batas CPU sama dengan layanan; MAKS=8 bawaan; MODE=satu-proses atau satu-proses-kelompok meniru server)
	$(COMPOSE) run --rm --no-deps -e SAHABAT_CLOUD_PEMROSES=0 cloud python -m cloud.uji_beban --maks $(or $(MAKS),8) --detik 20 --mode $(or $(MODE),proses)

superadmin: ## jadikan akun yang sudah ada superadmin: make superadmin EMAIL=nama@sekolah.id
	@test -n "$(EMAIL)" || { echo 'Pakai: make superadmin EMAIL=nama@sekolah.id'; exit 1; }
	$(COMPOSE) exec cloud python -m cloud.admin superadmin "$(EMAIL)"

buat-superadmin: ## buat akun superadmin baru: make buat-superadmin EMAIL=... NAMA="Pusat Sahabat Sekolah" (kata sandi ditanyakan)
	@test -n "$(EMAIL)" -a -n "$(NAMA)" || { echo 'Pakai: make buat-superadmin EMAIL=... NAMA="Pusat Sahabat Sekolah"'; exit 1; }
	$(COMPOSE) exec cloud python -m cloud.admin buat-superadmin "$(EMAIL)" "$(NAMA)"

bersih: ## hapus gambar yang tak terpakai (data TIDAK dihapus)
	docker image prune -f
