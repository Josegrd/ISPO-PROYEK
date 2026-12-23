// Ringkasan (analitik) dan Aktivitas (log) di panel Superadmin. Pola dasbornya mengikuti Djuara-Web-V2.0: rentang waktu, perbandingan dengan
// periode sebelumnya, tren harian, jam tersibuk, peta panas hari x jam, peringkat, dan "sedang aktif". Grafik digambar sendiri (SVG dan CSS),
// tanpa pustaka. Semua teks dari server lewat textContent. Semua jam WIB.
(() => {
  "use strict";
  const UI = window.SahabatUI, node = UI.node;
  const NS = "http://www.w3.org/2000/svg";
  const JENIS = { jatuh: "Jatuh", kekerasan: "Indikasi kekerasan", kerumunan: "Kerumunan", kata_kasar: "Kata kasar", suara_darurat: "Suara darurat", terlewat: "Terlewat" };
  const LABEL_NILAI = { kekerasan: "kekerasan", jatuh: "jatuh", bukan: "bukan", tidak_yakin: "ragu", galat: "galat", kerumunan: "kerumunan", kata_kasar: "kata kasar",
    ejekan: "ejekan", ancaman: "ancaman", pengucilan: "pengucilan", minta_tolong: "minta tolong", teriak: "jeritan", tangis: "tangisan" };
  const AKSI = {
    masuk: "Masuk", masuk_gagal: "Gagal masuk", masuk_ditolak: "Masuk ditolak (nonaktif)", keluar: "Keluar", daftar_sekolah: "Pendaftaran sekolah",
    sandi_sendiri: "Ganti sandi sendiri", perangkat_pasang: "Pasang perangkat", perangkat_cabut: "Cabut perangkat", sekolah_alarm: "Ubah alarm",
    sekolah_suara: "Ubah rekam suara", sekolah_pemeriksa: "Ubah pemeriksa kedua", sekolah_pengaturan: "Ubah pengaturan sekolah", sekolah_wa: "Ubah WhatsApp",
    sekolah_wa_tes: "Tes WhatsApp", pengguna_tambah: "Tambah pengguna", pengguna_ubah: "Ubah pengguna", pengguna_sandi: "Ganti sandi pengguna",
    pengguna_hapus: "Hapus pengguna", akun_buat: "Buat akun", akun_ubah: "Ubah akun", akun_hapus: "Hapus akun", akun_sandi: "Ganti sandi akun",
    akun_grup: "Atur grup akun", akun_pemeriksa: "Atur mode pemeriksa", grup_buat: "Buat grup", grup_hapus: "Hapus grup", wajah_tambah: "Tambah data wajah",
    wajah_hapus: "Hapus data wajah", model_latih: "Latih model", model_pasang: "Pasang model", model_kembali: "Kembalikan model", log_ekspor: "Ekspor log",
  };
  const BAHAYA = new Set(["masuk_gagal", "masuk_ditolak", "akun_hapus", "pengguna_hapus", "wajah_hapus", "perangkat_cabut", "grup_hapus"]);
  const RENTANG = [["hari_ini", "Hari ini"], ["7h", "7 hari"], ["30h", "30 hari"], ["90h", "90 hari"]];
  const ZONA = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Jakarta"; } catch (e) { return "Asia/Jakarta"; } })();
  const angka = (n) => new Intl.NumberFormat("id-ID").format(n || 0);

  function svg(tag, atribut) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(atribut || {})) e.setAttribute(k, v);
    return e;
  }

  function kartu(judul, petunjuk, ...isi) {
    const k = node("section", undefined, "an-kartu");
    k.append(node("h4", judul));
    if (petunjuk) k.append(node("p", petunjuk, "catatan"));
    k.append(...isi);
    return k;
  }

  function kosong(teks) { return node("p", teks || "Belum ada data pada rentang ini.", "rinci"); }

  // ---- komponen ----
  function kpi(label, nilai, lalu, opsi = {}) {
    const k = node("div", undefined, "an-kpi");
    k.append(node("div", label, "an-kpi-label"), node("div", opsi.teks ?? angka(nilai), "an-kpi-nilai"));
    let d = node("div", "", "an-kpi-selisih");
    if (lalu !== undefined && lalu !== null && nilai !== null) {
      if (lalu === 0 && nilai === 0) d.textContent = "sama seperti periode lalu";
      else if (lalu === 0) { d.textContent = "baru (periode lalu 0)"; d.dataset.arah = "naik"; }
      else {
        const p = Math.round(((nilai - lalu) / lalu) * 100);
        d.textContent = (p > 0 ? "▲ " : p < 0 ? "▼ " : "") + Math.abs(p) + "% dari periode lalu";
        d.dataset.arah = p > 0 ? "naik" : p < 0 ? "turun" : "tetap";
      }
    }
    k.append(d);
    if (opsi.catatan) k.append(node("div", opsi.catatan, "rinci"));
    return k;
  }

  function batang(daftar, { warna } = {}) {
    // daftar: [{nama, n}] -> batang mendatar dengan angka
    const maks = Math.max(1, ...daftar.map((x) => x.n));
    const ul = node("ul", undefined, "an-batang");
    for (const x of daftar) {
      const li = node("li");
      const bar = node("span", undefined, "an-isi"); bar.style.width = Math.max(2, (x.n / maks) * 100) + "%";
      if (warna) bar.dataset.warna = warna;
      li.append(node("span", x.nama, "an-nama"), node("span", undefined, "an-jalur"), node("span", angka(x.n), "an-angka"));
      li.children[1].append(bar);
      ul.append(li);
    }
    return ul;
  }

  function grafikTren(tren) {
    const W = 640, H = 200, kiri = 34, bawah = 22, atas = 10, lebar = W - kiri - 8, tinggi = H - bawah - atas;
    const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "an-svg", role: "img", "aria-label": "Tren kejadian dan login per hari" });
    const maks = Math.max(1, ...tren.map((t) => Math.max(t.kejadian, t.login)));
    for (let i = 0; i <= 4; i++) {
      const y = atas + (tinggi * i) / 4;
      s.append(svg("line", { x1: kiri, x2: W - 8, y1: y, y2: y, class: "an-garis" }));
      const t = svg("text", { x: kiri - 6, y: y + 4, "text-anchor": "end", class: "an-teks" }); t.textContent = Math.round(maks * (1 - i / 4)); s.append(t);
    }
    const lb = lebar / tren.length, bw = Math.max(2, Math.min(28, lb * 0.62));
    const titik = [];
    tren.forEach((t, i) => {
      const x = kiri + lb * i + lb / 2, h = (t.kejadian / maks) * tinggi;
      const r = svg("rect", { x: x - bw / 2, y: atas + tinggi - h, width: bw, height: Math.max(h, t.kejadian ? 2 : 0), rx: 3, class: "an-bar" });
      const ttl = svg("title"); ttl.textContent = `${t.hari}: ${t.kejadian} kejadian, ${t.login} masuk`; r.append(ttl); s.append(r);
      titik.push(`${x},${atas + tinggi - (t.login / maks) * tinggi}`);
      if (tren.length <= 14 || i % Math.ceil(tren.length / 10) === 0) {
        const l = svg("text", { x, y: H - 6, "text-anchor": "middle", class: "an-teks" }); l.textContent = t.hari.slice(5); s.append(l);
      }
    });
    if (titik.length > 1) s.append(svg("polyline", { points: titik.join(" "), class: "an-garis-login", fill: "none" }));
    else if (titik.length === 1) { const [x, y] = titik[0].split(","); s.append(svg("circle", { cx: x, cy: y, r: 4, class: "an-titik-login" })); }
    return s;
  }

  function grafikJam(jam) {
    const W = 480, H = 130, bawah = 18, tinggi = H - bawah - 6, lb = W / 24;
    const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "an-svg", role: "img", "aria-label": "Kejadian menurut jam" });
    const maks = Math.max(1, ...jam);
    jam.forEach((n, i) => {
      const h = (n / maks) * tinggi;
      const r = svg("rect", { x: i * lb + 2, y: 6 + tinggi - h, width: lb - 4, height: Math.max(h, n ? 2 : 0), rx: 2, class: "an-bar" });
      const t = svg("title"); t.textContent = `Jam ${String(i).padStart(2, "0")}.00: ${n} kejadian`; r.append(t); s.append(r);
      if (i % 3 === 0) { const l = svg("text", { x: i * lb + lb / 2, y: H - 4, "text-anchor": "middle", class: "an-teks" }); l.textContent = String(i).padStart(2, "0"); s.append(l); }
    });
    return s;
  }

  const ALASAN = { ada_orang: "Ada orang di sekitar kamera", alarm: "Alarm sedang aktif", gerak_sensor: "Sensor WiFi merasakan gerak", hemat_mati: "Mode hemat tidak dinyalakan",
    sensor_tak_pasti: "Sensor hilang atau belum disetel", menunggu_sepi: "Sepi, menunggu 30 detik", sepi: "Sepi (mode hemat)", tanpa_sensor: "Kamera tanpa sensor terkait" };
  const PEMICU = { calon: "Model mendeteksi calon kekerasan", kerumunan: "Ada kerumunan", pindai: "Beberapa orang bergerak", sensor: "Sensor WiFi merasakan gerak" };

  function durasi(s) {
    const j = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
    return j ? `${j} jam ${m} menit` : (m ? `${m} menit` : `${s} detik`);
  }

  function grafikMode(perHari) {
    const W = 640, H = 170, kiri = 48, bawah = 22, atas = 10, lebar = W - kiri - 8, tinggi = H - bawah - atas;
    const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "an-svg", role: "img", "aria-label": "Waktu kamera menilai penuh dan hemat per hari" });
    const maks = Math.max(1, ...perHari.map((h) => h.penuh_s + h.hemat_s));
    for (let i = 0; i <= 4; i++) {
      const y = atas + (tinggi * i) / 4;
      s.append(svg("line", { x1: kiri, x2: W - 8, y1: y, y2: y, class: "an-garis" }));
      const t = svg("text", { x: kiri - 6, y: y + 4, "text-anchor": "end", class: "an-teks" }); t.textContent = Math.round((maks * (1 - i / 4)) / 3600 * 10) / 10 + " j"; s.append(t);
    }
    const lb = lebar / perHari.length, bw = Math.max(4, Math.min(36, lb * 0.62));
    perHari.forEach((h, i) => {
      const x = kiri + lb * i + (lb - bw) / 2, hp = (h.penuh_s / maks) * tinggi, hh = (h.hemat_s / maks) * tinggi;
      const a = svg("rect", { x, y: atas + tinggi - hp, width: bw, height: hp, class: "an-bar" });
      const b = svg("rect", { x, y: atas + tinggi - hp - hh, width: bw, height: hh, class: "an-bar-hemat" });
      for (const r of [a, b]) { const ttl = svg("title"); ttl.textContent = `${h.hari}: penuh ${durasi(h.penuh_s)}, hemat ${durasi(h.hemat_s)}`; r.append(ttl); s.append(r); }
      if (perHari.length <= 14 || i % Math.ceil(perHari.length / 10) === 0) { const l = svg("text", { x: x + bw / 2, y: H - 6, "text-anchor": "middle", class: "an-teks" }); l.textContent = h.hari.slice(5); s.append(l); }
    });
    return s;
  }

  function kartuMode(m) {
    const k = kartu("Mode kamera: penuh atau hemat", "Penuh = kamera dinilai sepenuhnya (ada orang di sekitar, ada gerak, atau alarm). Hemat = ruangan sepi dan dinilai pelan.");
    if (!m || !m.ada_data) { k.append(kosong("Belum ada rekaman. Rekaman mode kamera mulai tercatat setelah layanan diperbarui dan ada kamera yang menyala.")); return k; }
    const total = m.penuh_s + m.hemat_s, persen = (x) => (total ? Math.round((x / total) * 100) : 0);
    const ringkas = node("div", undefined, "an-total");
    for (const [l, n] of [["Penuh", `${durasi(m.penuh_s)} (${persen(m.penuh_s)}%)`], ["Hemat", `${durasi(m.hemat_s)} (${persen(m.hemat_s)}%)`]]) {
      const c = node("div", undefined, "an-total-sel"); c.append(node("b", n), node("span", l)); ringkas.append(c);
    }
    k.append(ringkas);
    if (m.per_hari.length) k.append(grafikMode(m.per_hari), node("p", "Biru = penuh, hijau = hemat.", "catatan"));
    k.append(node("p", "Alasannya:", "catatan"), batang(m.per_alasan.map((x) => ({ nama: `${ALASAN[x.alasan] || x.alasan}`, n: x.s })), { warna: "m" }).cloneNode(true));
    const ul = k.lastChild;
    [...ul.querySelectorAll(".an-angka")].forEach((e, i) => { e.textContent = durasi(m.per_alasan[i].s); });
    if (m.per_kamera.length) k.append(tabel(["Akun", "Kamera", "Penuh", "Hemat"], m.per_kamera.map((x) => [x.akun, x.kamera, durasi(x.penuh_s), durasi(x.hemat_s)])));
    return k;
  }

  function kartuPemicu(daftar) {
    const k = kartu("Pemicu pemeriksa", "Apa yang membuat pemeriksa memindai kamera, dan berapa yang ternyata benar-benar kekerasan atau jatuh. Pemicu dengan ketepatan rendah memboroskan kuota harian.");
    if (!daftar || !daftar.length) { k.append(kosong()); return k; }
    k.append(tabel(["Pemicu", "Jumlah", "Terbukti", "Bukan", "Ragu", "Ketepatan"], daftar.map((x) => [PEMICU[x.pemicu] || x.pemicu, angka(x.n), angka(x.terbukti), angka(x.bukan), angka(x.ragu),
      x.terbukti + x.bukan ? Math.round((x.terbukti / (x.terbukti + x.bukan)) * 100) + "%" : "-"])));
    return k;
  }

  function petaPanas(heat, hari) {
    const maks = Math.max(1, ...heat.flat());
    const kotak = node("div", undefined, "an-heat"); kotak.setAttribute("role", "img"); kotak.setAttribute("aria-label", "Peta panas kejadian menurut hari dan jam");
    const urut = [1, 2, 3, 4, 5, 6, 0];
    const kepala = node("div", undefined, "an-heat-baris");
    kepala.append(node("span", "", "an-heat-hari"));
    for (let j = 0; j < 24; j++) kepala.append(node("span", j % 3 === 0 ? String(j).padStart(2, "0") : "", "an-heat-jam"));
    kotak.append(kepala);
    for (const w of urut) {
      const b = node("div", undefined, "an-heat-baris");
      b.append(node("span", hari[w], "an-heat-hari"));
      for (let j = 0; j < 24; j++) {
        const n = heat[w][j], c = node("span", undefined, "an-heat-sel");
        c.style.setProperty("--k", n ? (0.18 + 0.82 * (n / maks)).toFixed(2) : "0");
        c.title = `${hari[w]} ${String(j).padStart(2, "0")}.00: ${n} kejadian`;
        b.append(c);
      }
      kotak.append(b);
    }
    return kotak;
  }

  function tabel(kolom, baris) {
    const t = node("table", undefined, "an-tabel");
    const h = node("tr"); for (const k of kolom) h.append(node("th", k)); const th = node("thead"); th.append(h); t.append(th);
    const tb = node("tbody");
    for (const b of baris) { const r = node("tr"); b.forEach((v, i) => { const td = node("td", v); td.dataset.label = kolom[i]; r.append(td); }); tb.append(r); }
    t.append(tb);
    const bungkus = node("div", undefined, "an-gulir"); bungkus.append(t);
    return bungkus;
  }

  // ---- Ringkasan ----
  function ringkasan(kontainer, api, pesan) {
    let rentang = "7h", pewaktu = 0, terlihat = false;
    const alat = node("div", undefined, "an-alat");
    const tombol = {};
    for (const [k, t] of RENTANG) {
      const b = node("button", t); b.type = "button"; b.addEventListener("click", () => { rentang = k; muat(); }); alat.append(b); tombol[k] = b;
    }
    const segar = node("button", "Segarkan"); segar.type = "button"; segar.addEventListener("click", () => muat());
    const info = node("span", "", "catatan"); alat.append(segar, info);
    const isi = node("div", undefined, "an-isi-halaman");
    kontainer.append(alat, isi);

    function gambar(d) {
      isi.textContent = "";
      for (const [k, b] of Object.entries(tombol)) b.dataset.aktif = k === d.rentang.kunci ? "1" : "0";
      info.textContent = `Periode: ${d.rentang.nama}, dibandingkan dengan ${d.rentang.hari === 1 ? "kemarin" : d.rentang.nama + " sebelumnya"}. Jam memakai zona waktu ${d.rentang.zona}.`;
      const a = d.kini, b = d.lalu, t = d.total;

      const grid = node("div", undefined, "an-kpi-grid");
      grid.append(
        kpi("Kejadian terdeteksi", a.kejadian, b.kejadian), kpi("Alarm benar", a.benar, b.benar), kpi("Alarm keliru", a.keliru, b.keliru),
        kpi("Akurasi alarm", a.akurasi, b.akurasi, { teks: a.akurasi === null ? "-" : a.akurasi + "%", catatan: `${a.belum_diperiksa} belum diperiksa guru` }),
        kpi("Masuk (login)", a.login, b.login), kpi("Gagal masuk", a.login_gagal, b.login_gagal), kpi("Pengguna aktif", a.pengguna_aktif, b.pengguna_aktif),
        kpi("Akun sekolah aktif", a.sekolah_aktif, b.sekolah_aktif), kpi("Perubahan pengaturan", a.perubahan, b.perubahan),
        kpi("Pemeriksaan lanjutan", a.pemeriksaan_lanjutan, b.pemeriksaan_lanjutan));
      isi.append(grid);

      const strip = node("div", undefined, "an-total");
      for (const [l, n] of [["Akun sekolah", t.akun], ["Pengguna", t.pengguna], ["Admin sekolah", t.admin_sekolah], ["Guru", t.guru], ["Superadmin", t.superadmin],
                            ["Nonaktif", t.pengguna_nonaktif + t.akun_nonaktif], ["Penghubung CCTV", `${t.perangkat_hidup}/${t.perangkat} menyala`], ["Kamera menyala", d.kamera_aktif], ["Grup", t.grup], ["Seluruh kejadian", t.kejadian]]) {
        const c = node("div", undefined, "an-total-sel"); c.append(node("b", typeof n === "number" ? angka(n) : n), node("span", l)); strip.append(c);
      }
      isi.append(strip);

      const aktif = d.sedang_aktif;
      const ak = kartu("Sedang aktif", "Pengguna dengan aktivitas dalam 5 menit terakhir");
      ak.append(node("div", String(aktif.length), "an-besar"));
      if (aktif.length) { const ul = node("ul", undefined, "an-daftar"); for (const u of aktif) { const li = node("li"); li.append(node("b", u.nama || u.email), document.createTextNode(` · ${u.sekolah} · ${UI.sejak(u.terakhir)}`)); ul.append(li); } ak.append(ul); }
      const bk = kartu("Pengguna baru vs kembali", "Yang masuk pada periode ini");
      bk.append(batang([{ nama: "Baru dibuat", n: d.pengguna_baru }, { nama: "Kembali", n: d.pengguna_kembali }]));
      if (d.per_peran.length) { bk.append(node("p", "Masuk menurut tingkat:", "catatan"), batang(d.per_peran.map((x) => ({ nama: { superadmin: "Superadmin", admin_sekolah: "Admin sekolah", guru: "Guru" }[x.nama] || x.nama, n: x.n })), { warna: "b" })); }
      const dua = node("div", undefined, "an-dua"); dua.append(ak, bk); isi.append(dua);

      const tr = kartu("Tren harian", "Batang = kejadian, garis = masuk (login)", d.tren.some((x) => x.kejadian || x.login) ? grafikTren(d.tren) : kosong());
      isi.append(tr);

      const jamTotal = d.jam.reduce((x, y) => x + y, 0);
      const dua2 = node("div", undefined, "an-dua");
      dua2.append(kartu("Jam tersibuk", "Kejadian menurut jam", jamTotal ? grafikJam(d.jam) : kosong()),
                  kartu("Jenis kejadian", "Jumlah dan ketepatan alarm", d.per_jenis.length
                    ? batang(d.per_jenis.map((j) => ({ nama: `${JENIS[j.jenis] || j.jenis}${j.benar + j.keliru ? ` (${j.benar} benar, ${j.keliru} keliru)` : ""}`, n: j.n })), { warna: "m" }) : kosong()));
      isi.append(dua2);
      isi.append(kartu("Peta panas hari × jam", "Makin pekat makin ramai", jamTotal ? petaPanas(d.heat, d.nama_hari) : kosong()));
      isi.append(kartuMode(d.mode), kartuPemicu(d.pemicu));

      isi.append(kartu("Akun sekolah teratas", "Menurut jumlah kejadian pada periode ini", d.top_akun.some((x) => x.kejadian || x.login)
        ? tabel(["Akun", "Kejadian", "Benar", "Keliru", "Masuk"], d.top_akun.map((x) => [x.nama, angka(x.kejadian), angka(x.benar), angka(x.keliru), angka(x.login)])) : kosong()));

      const dev = node("div", undefined, "an-tiga");
      dev.append(kartu("Perangkat", undefined, d.perangkat.length ? batang(d.perangkat) : kosong()),
                 kartu("Browser", undefined, d.browser.length ? batang(d.browser) : kosong()),
                 kartu("Sistem operasi", undefined, d.sistem.length ? batang(d.sistem) : kosong()));
      isi.append(dev);

      isi.append(kartu("Jaringan dan alamat IP", "Alamat yang paling sering dipakai masuk", d.ip_teratas.length
        ? tabel(["IP", "Masuk", "Pengguna", "Perangkat", "Terakhir"], d.ip_teratas.map((x) => [x.ip, angka(x.login), angka(x.pengguna), `${x.perangkat} · ${x.browser} · ${x.sistem}`, UI.sejak(x.terakhir)])) : kosong()));

      isi.append(kartu("Aktivitas terbanyak", "Aksi yang tercatat di log", d.per_aksi.length ? batang(d.per_aksi.map((x) => ({ nama: AKSI[x.aksi] || x.aksi, n: x.n })), { warna: "b" }) : kosong()));

      const pl = d.pemeriksaan_lanjutan;
      const dlm = kartu("Pemeriksaan lanjutan", "Pemeriksa kedua di balik layar: hasil penilaiannya pada periode ini");
      if (pl.per_label.length) {
        dlm.append(batang(pl.per_label.map((x) => ({ nama: LABEL_NILAI[x.label] || x.label, n: x.n })), { warna: "m" }));
        if (pl.per_penyedia.length) dlm.append(tabel(["Layanan", "Penilaian", "Rata-rata (dtk)", "Galat"], pl.per_penyedia.map((x) => [x.penyedia, angka(x.n), x.rata_detik ?? "-", angka(x.galat)])));
      } else dlm.append(kosong());
      isi.append(dlm);
    }

    async function muat() {
      const r = await api("/api/super/analitik?rentang=" + rentang + "&zona=" + encodeURIComponent(ZONA));
      if (r.status === 200 && r.data.ok) gambar(r.data); else pesan(r.data.error || "Gagal memuat ringkasan.", true);
    }
    return {
      tampil() { terlihat = true; muat(); clearInterval(pewaktu); pewaktu = setInterval(() => { if (terlihat && document.visibilityState === "visible") muat(); }, 30000); },
      sembunyi() { terlihat = false; clearInterval(pewaktu); },
    };
  }

  // ---- Aktivitas (log) ----
  function aktivitas(kontainer, api, pesan, token, akunDaftar) {
    const BATAS = 30;
    const f = { akun: "", aksi: "", q: "", waktu: "", offset: 0 };
    const alat = node("div", undefined, "an-alat log-alat");
    const q = node("input"); q.type = "search"; q.placeholder = "Cari email, rincian, atau IP"; q.maxLength = 60; q.setAttribute("aria-label", "Cari di log");
    const akun = node("select"); akun.setAttribute("aria-label", "Saring menurut akun");
    const aksi = node("select"); aksi.setAttribute("aria-label", "Saring menurut aksi");
    const waktu = node("select"); waktu.setAttribute("aria-label", "Saring menurut waktu");
    for (const [v, t] of [["", "Semua waktu"], ["86400", "24 jam terakhir"], ["604800", "7 hari terakhir"], ["2592000", "30 hari terakhir"]]) waktu.append(new Option(t, v));
    const unduh = node("button", "Unduh CSV"); unduh.type = "button";
    alat.append(q, akun, aksi, waktu, unduh);
    const ringkas = node("p", "", "catatan");
    const daftar = node("ul", undefined, "log-daftar");
    const pager = node("div", undefined, "baris log-pager");
    const sebelum = node("button", "← Lebih baru"); sebelum.type = "button";
    const sesudah = node("button", "Lebih lama →"); sesudah.type = "button";
    pager.append(sebelum, sesudah);
    kontainer.append(alat, ringkas, daftar, pager);
    kontainer.append(node("p", "Log menyimpan 90 hari terakhir. Kata sandi dan token tidak pernah dicatat.", "catatan"));

    function param(ekstra) {
      const p = new URLSearchParams();
      if (f.akun) p.set("akun", f.akun);
      if (f.aksi) p.set("aksi", f.aksi);
      if (f.q) p.set("q", f.q);
      p.set("zona", ZONA);
      if (f.waktu) p.set("sejak", String(Math.floor(Date.now() / 1000) - Number(f.waktu)));
      for (const [k, v] of Object.entries(ekstra || {})) p.set(k, v);
      return p.toString();
    }

    function baris(b) {
      const li = node("li", undefined, "log-baris");
      li.dataset.bahaya = BAHAYA.has(b.aksi) ? "1" : "0";
      const kiri = node("div", undefined, "log-kiri");
      kiri.append(node("span", AKSI[b.aksi] || b.aksi, "lencana log-aksi"), node("span", UI.waktu(b.waktu), "rinci"));
      const tengah = node("div", undefined, "log-tengah");
      tengah.append(node("b", b.email || "(tanpa email)"));
      if (b.sekolah) tengah.append(node("span", " · " + b.sekolah, "rinci"));
      if (b.rincian) tengah.append(node("div", b.rincian, "rinci"));
      const kanan = node("div", undefined, "log-kanan rinci");
      kanan.append(node("span", b.ip || "-"), node("span", b.perangkat === "Tidak diketahui" ? "" : `${b.perangkat} · ${b.browser} · ${b.sistem}`));
      li.append(kiri, tengah, kanan);
      return li;
    }

    async function muat() {
      const r = await api(`/api/super/log?limit=${BATAS}&offset=${f.offset}&` + param());
      if (!(r.status === 200 && r.data.ok)) { pesan(r.data.error || "Gagal memuat log.", true); return; }
      const d = r.data;
      daftar.textContent = "";
      if (!d.baris.length) daftar.append(node("li", "Belum ada aktivitas yang cocok.", "rinci"));
      for (const b of d.baris) daftar.append(baris(b));
      ringkas.textContent = d.total ? `Menampilkan ${f.offset + 1}-${f.offset + d.baris.length} dari ${angka(d.total)} aktivitas` : "";
      sebelum.disabled = f.offset === 0; sesudah.disabled = f.offset + BATAS >= d.total;
      if (aksi.options.length !== d.aksi.length + 1) {
        const lama = aksi.value; aksi.textContent = ""; aksi.append(new Option("Semua aksi", ""));
        for (const a of d.aksi) aksi.append(new Option(AKSI[a] || a, a));
        aksi.value = lama;
      }
    }
    function isiAkun() {
      const lama = akun.value; akun.textContent = ""; akun.append(new Option("Semua akun", ""));
      for (const a of akunDaftar()) akun.append(new Option(a.nama, String(a.id)));
      akun.value = [...akun.options].some((o) => o.value === lama) ? lama : "";
    }
    const ubah = () => { f.akun = akun.value; f.aksi = aksi.value; f.waktu = waktu.value; f.offset = 0; muat(); };
    for (const s of [akun, aksi, waktu]) s.addEventListener("change", ubah);
    let tunda = 0;
    q.addEventListener("input", () => { clearTimeout(tunda); tunda = setTimeout(() => { f.q = q.value.trim(); f.offset = 0; muat(); }, 250); });
    sebelum.addEventListener("click", () => { f.offset = Math.max(0, f.offset - BATAS); muat(); });
    sesudah.addEventListener("click", () => { f.offset += BATAS; muat(); });
    unduh.addEventListener("click", async () => {
      unduh.disabled = true;
      try {
        const r = await fetch("/api/super/log.csv?" + param(), { headers: { Authorization: "Bearer " + token() } });
        if (!r.ok) { pesan("Gagal mengunduh log.", true); return; }
        const u = URL.createObjectURL(await r.blob());
        const a = document.createElement("a"); a.href = u; a.download = "log-aktivitas.csv"; document.body.append(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(u), 2000);
        pesan("Log diunduh (maksimal 1000 baris terbaru sesuai saringan).", false);
      } finally { unduh.disabled = false; }
    });
    return {
      tampil() { isiAkun(); muat(); }, isiAkun,
      /** Membuka log yang sudah disaring ke satu pengguna (dari menu Pengguna). */
      cari(teks) { q.value = teks; f.q = teks; f.akun = ""; akun.value = ""; f.aksi = ""; aksi.value = ""; f.offset = 0; this.tampil(); },
    };
  }

  window.SahabatAnalitik = { ringkasan, aktivitas };
})();
