# Perintah sehari-hari layanan cloud SAHABAT. Jalankan `make` untuk melihat daftarnya.
.DEFAULT_GOAL := bantuan
.PHONY: bantuan uji build up up-caddy up-proxy down log undangan cadang uji-beban bersih

PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
COMPOSE ?= docker compose

bantuan: ## daftar perintah
	@grep -E "^[a-z-]+:.*## " $(MAKEFILE_LIST) | sed -E "s/^([a-z-]+):.*## (.*)/  make \1\t\2/"

uji: ## jalankan seluruh tes proyek
	$(PYTHON) -m pytest -q

undangan: ## buat kode undangan pendaftaran (secrets/undangan, hanya bisa dibuka root)
	@test -f secrets/undangan || (mkdir -p secrets && chmod 700 secrets && head -c 24 /dev/urandom | base64 | tr -d "=+/" > secrets/undangan && chmod 444 secrets/undangan && echo "Dibuat: secrets/undangan")
	@echo "Kode undangan:" && cat secrets/undangan

build: ## bangun gambar (SAHABAT_TARGET=ringan atau penuh, bawaan penuh)
	$(COMPOSE) build cloud

up: undangan ## jalankan layanan di 127.0.0.1:8800 (tanpa proxy)
	$(COMPOSE) up -d --build cloud

up-caddy: undangan ## jalankan di jaringan Docker milik Caddy yang SUDAH ada (JARINGAN=nama)
	@test -n "$(JARINGAN)" || (echo "Isi JARINGAN=<nama jaringan Docker milik Caddy>. Cari: docker inspect caddy --format '{{json .NetworkSettings.Networks}}'" && exit 1)
	SAHABAT_JARINGAN_PROXY=$(JARINGAN) $(COMPOSE) -f docker-compose.yml -f deploy/caddy-ada.yml up -d --build cloud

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

uji-beban: ## ukur berapa kamera muat di server ini (memakai batas CPU yang sama dengan layanan)
	$(COMPOSE) run --rm --no-deps -e SAHABAT_CLOUD_PEMROSES=0 cloud python -m cloud.uji_beban --maks 4 --detik 20

bersih: ## hapus gambar yang tak terpakai (data TIDAK dihapus)
	docker image prune -f
