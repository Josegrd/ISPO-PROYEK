// Panel superadmin: menu samping (dibuka-tutup dengan tombol hamburger) berisi Ringkasan (analitik), Aktivitas (log), Akun sekolah, Pengguna,
// Grup, Pemeriksa, Belajar otomatis, dan Data wajah. Superadmin bisa semuanya; hak ini hanya bisa diberikan dari baris perintah di server.
// Tombolnya hanya muncul untuk superadmin; server tetap memeriksa hak di setiap permintaan. Semua teks dari server lewat textContent.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const UI = window.SahabatUI, node = UI.node;
  let token = null, data = { akun: [], grup: [], ai: null };
  const MODE = [["penuh", "Pemeriksa memutuskan dan memindai saat ramai"], ["ragu", "Pemeriksa hanya memeriksa alarm model kita"],
                ["catat", "Model kita memutuskan, pemeriksa mencatat"]];
  const BAGIAN = [["ringkasan", "Ringkasan"], ["aktivitas", "Aktivitas"], ["akun", "Akun sekolah"], ["pengguna", "Pengguna"], ["grup", "Grup"],
                  ["pemeriksa", "Pemeriksa"], ["belajar", "Belajar otomatis"], ["wajah", "Data wajah"]];
  const KUNCI_NAV = "sahabat_super_nav";
  const layarKecil = window.matchMedia("(max-width: 900px)");
  let bagian = "ringkasan", ringkasan = null, aktivitas = null, pengelola = null;

  async function api(url, body) {
    const r = await fetch(url, { method: body ? "POST" : "GET", headers: { "Content-Type": "application/json", Authorization: "Bearer " + token },
                                 body: body ? JSON.stringify(body) : undefined });
    let d = {};
    try { d = await r.json(); } catch (e) { /* kosong */ }
    return { status: r.status, data: d };
  }

  function pesan(teks, gagal) {
    const p = $("su-pesan"); p.textContent = teks || ""; p.dataset.gagal = gagal ? "1" : ""; p.hidden = !teks;
    if (teks) { clearTimeout(pesan.t); if (!gagal) pesan.t = setTimeout(() => { p.hidden = true; p.textContent = ""; }, 6000); }
  }

  function pilihGrup(nilai, kosong) {
    const s = node("select");
    s.append(new Option(kosong, ""));
    for (const g of data.grup) s.append(new Option(g.nama, String(g.id)));
    s.value = nilai === null || nilai === undefined ? "" : String(nilai);
    return s;
  }

  function terapkan(d) {
    if (!d || !d.ok) return false;
    data = { akun: d.akun || [], grup: d.grup || [], ai: d.ai || null };
    gambar();
    isiPilihanAkun();
    if (aktivitas) aktivitas.isiAkun();
    return true;
  }

  async function muat() {
    const r = await api("/api/super");
    if (!terapkan(r.data)) pesan(r.data.error || "Gagal memuat.", true);
  }

  async function kirim(url, body, berhasil) {
    const r = await api(url, body);
    if (r.status === 200 && r.data.ok) { if (r.data.akun) terapkan(r.data); pesan(berhasil); return true; }
    pesan(r.data.error || "Gagal.", true);
    return false;
  }

  // ---- menu samping ----
  function atasNav(buka) {
    $("su-badan").dataset.nav = buka ? "buka" : "tutup";
    $("su-menu").setAttribute("aria-expanded", buka ? "true" : "false");
    if (!layarKecil.matches) { try { localStorage.setItem(KUNCI_NAV, buka ? "1" : "0"); } catch (e) { /* tanpa penyimpanan */ } }
  }
  function navBuka() { return $("su-badan").dataset.nav === "buka"; }
  function navAwal() {
    if (layarKecil.matches) return false;
    try { return localStorage.getItem(KUNCI_NAV) !== "0"; } catch (e) { return true; }
  }

  function bangunNav() {
    const nav = $("su-nav"); nav.textContent = "";
    for (const [id, nama] of BAGIAN) {
      const b = node("button", nama); b.type = "button"; b.dataset.bagian = id; b.className = "su-nav-btn";
      b.addEventListener("click", () => { pilihBagian(id); if (layarKecil.matches) atasNav(false); });
      nav.append(b);
    }
  }

  function pilihBagian(id) {
    bagian = id;
    for (const b of $("su-nav").children) b.setAttribute("aria-current", b.dataset.bagian === id ? "page" : "false");
    for (const s of document.querySelectorAll("#dlg-super [data-isi]")) s.hidden = s.dataset.isi !== id;
    $("su-judul-bagian").textContent = (BAGIAN.find((x) => x[0] === id) || [])[1] || "";
    pesan("");
    if (ringkasan) { if (id === "ringkasan") ringkasan.tampil(); else ringkasan.sembunyi(); }
    if (id === "aktivitas" && aktivitas) aktivitas.tampil();
    if (id === "pengguna" && pengelola) pengelola.muat();
    if (id === "belajar") muatBelajar();
    $("su-isi").scrollTop = 0;
  }

  // ---- akun sekolah ----
  function gambar() {
    const ul = $("su-akun"); ul.textContent = "";
    $("su-akun-ringkas").textContent = `${data.akun.length} akun sekolah · ${data.akun.filter((a) => !a.aktif).length} nonaktif`;
    for (const a of data.akun) {
      const li = node("li", undefined, "pg-kartu" + (a.aktif ? "" : " mati"));
      const atas = node("div", undefined, "pg-atas");
      atas.append(node("span", a.nama, "judul"));
      if (a.super) atas.append(node("span", "Superadmin", "lencana superadmin"));
      if (!a.aktif) atas.append(node("span", "Nonaktif", "lencana nonaktif"));
      li.append(atas);
      li.append(node("div", `${a.email || "-"}`, "rinci"));
      li.append(node("div", `${a.jumlah_pengguna} pengguna · ${a.kamera_aktif} kamera menyala` + (a.grup ? ` · grup ${a.grup}` : "") +
        ` · masuk terakhir ${a.login_terakhir ? UI.sejak(a.login_terakhir) : "belum pernah"}`, "rinci"));
      const baris = node("div", undefined, "baris su-aksi");
      const s = pilihGrup(a.grup_id, "Tanpa grup (berdiri sendiri)");
      s.setAttribute("aria-label", "Grup untuk " + a.nama);
      s.addEventListener("change", () => kirim(`/api/super/akun/${a.id}/grup`, { grup_id: s.value ? Number(s.value) : null },
                                               s.value ? `${a.nama} masuk grup.` : `${a.nama} keluar dari grup.`));
      const m = node("select");
      for (const [nilai, teks] of MODE) m.append(new Option(teks, nilai));
      m.value = a.ai_mode || "penuh"; m.setAttribute("aria-label", "Cara pemeriksa dipakai untuk " + a.nama);
      m.addEventListener("change", () => kirim(`/api/super/akun/${a.id}/ai`, { mode: m.value }, `Cara pemeriksa untuk ${a.nama} diganti.`));
      baris.append(s, m);
      const b2 = node("div", undefined, "baris su-aksi");
      const tombol = (teks, fn, kelas) => { const x = node("button", teks); x.type = "button"; if (kelas) x.className = kelas; x.addEventListener("click", fn); b2.append(x); };
      tombol("Ganti nama", async () => {
        const nama = await UI.minta({ judul: "Ganti nama akun", label: "Nama akun", nilai: a.nama });
        if (nama && nama !== a.nama) await kirim(`/api/super/akun/${a.id}/ubah`, { nama }, "Nama akun diganti.");
      });
      tombol("Kata sandi semua pengguna", async () => {
        const sandi = await UI.minta({ judul: "Kata sandi baru", teks: `Mengganti kata sandi SEMUA pengguna di ${a.nama}. Semua perangkat akun itu harus masuk ulang. Untuk satu orang saja, pakai menu Pengguna.`, label: "Kata sandi (minimal 10 karakter)", tipe: "password" });
        if (sandi) await kirim(`/api/super/akun/${a.id}/sandi`, { sandi }, `Kata sandi ${a.nama} diganti.`);
      });
      tombol(a.aktif ? "Nonaktifkan" : "Aktifkan", async () => {
        if (a.aktif && !(await UI.konfirmasi({ judul: "Nonaktifkan akun?", teks: `Semua pengguna ${a.nama} langsung keluar, penghubung CCTV diputus, dan tidak ada yang bisa masuk sampai diaktifkan lagi. Datanya tetap ada.`, tombol: "Nonaktifkan", bahaya: true }))) return;
        await kirim(`/api/super/akun/${a.id}/ubah`, { aktif: !a.aktif }, a.aktif ? `${a.nama} dinonaktifkan.` : `${a.nama} diaktifkan.`);
      });
      if (!a.super) {
        tombol("Hapus akun", async () => {
          const ketik = await UI.minta({ judul: "Hapus akun sekolah?", teks: `Menghapus PERMANEN ${a.nama}: semua pengguna, perangkat, kejadian, klip, dan data wajahnya. Tidak bisa dibatalkan. Ketik nama akun persis untuk melanjutkan.`, label: "Nama akun", placeholder: a.nama, tombol: "Hapus permanen", bahaya: true });
          if (ketik !== null) await kirim(`/api/super/akun/${a.id}/hapus`, { konfirmasi: ketik }, `${a.nama} dihapus.`);
        }, "bahaya");
      }
      li.append(baris, b2);
      if (!a.ai_aktif) li.append(node("div", "Pemeriksa kedua belum dinyalakan admin akun ini (Pengaturan: Simpan rekaman dan pemeriksa kedua).", "rinci"));
      ul.append(li);
    }
    const ug = $("su-grup"); ug.textContent = "";
    if (!data.grup.length) ug.append(node("li", "Belum ada grup.", "rinci"));
    for (const g of data.grup) {
      const li = node("li", undefined, "pg-kartu");
      li.append(node("div", g.nama, "judul"));
      const anggota = data.akun.filter((a) => a.grup_id === g.id).map((a) => a.nama);
      li.append(node("div", anggota.length ? "Anggota: " + anggota.join(", ") : "Belum ada anggota", "rinci"));
      const b = node("button", "Hapus grup"); b.type = "button"; b.className = "bahaya";
      b.addEventListener("click", async () => {
        if (await UI.konfirmasi({ judul: "Hapus grup?", teks: `Hapus grup ${g.nama}? Anggotanya kembali berdiri sendiri; data tiap akun tidak terhapus.`, tombol: "Hapus grup", bahaya: true })) await kirim(`/api/super/grup/${g.id}/hapus`, {}, "Grup dihapus.");
      });
      li.append(b); ug.append(li);
    }
    gambarAi();
    const tempat = $("su-baru-grup-tempat"); tempat.textContent = "";
    const s = pilihGrup(null, "Tanpa grup"); s.id = "su-baru-grup"; tempat.append(s);
  }

  const LABEL_SUARA = { kata_kasar: "kata kasar", ejekan: "ejekan", ancaman: "ancaman", pengucilan: "pengucilan",
    minta_tolong: "minta tolong", teriak: "jeritan", tangis: "tangisan", bukan: "bukan", tidak_yakin: "ragu", kerumunan: "dikerubungi", kekerasan: "kekerasan", jatuh: "jatuh", galat: "galat" };

  function persen(a, b) { return b ? Math.round((100 * a) / b) + "%" : "-"; }

  function gambarAi() {
    const box = $("su-ai"); box.textContent = "";
    const ai = data.ai;
    if (!ai || !ai.tersedia) { box.append(node("p", "Kunci layanan pemeriksa belum dipasang di server. Isi kuncinya di berkas .env di server (lihat cloud/DEPLOY.md).", "rinci")); return; }
    const ul = node("ul");
    for (const p of ai.penyedia) {
      const li = node("li", undefined, "pg-kartu");
      li.append(node("div", `${p.nama} · ${p.model_cepat}` + (p.model_kuat && p.model_kuat !== p.model_cepat ? ` (konfirmasi: ${p.model_kuat})` : "") +
        (p.model_suara ? ` · mendengar: ${p.model_suara}` : ""), "judul"));
      li.append(node("div", (p.istirahat_s ? `Istirahat ${p.istirahat_s} dtk karena galat beruntun · ` : "Siap · ") +
        `${p.panggilan} panggilan sejak server menyala, ${p.galat} galat` + (p.rata_detik !== null ? `, rata-rata ${p.rata_detik} dtk` : "") +
        (p.galat_terakhir ? ` · galat terakhir: ${p.galat_terakhir}` : ""), "rinci"));
      ul.append(li);
    }
    box.append(ul);
    for (const [judul, r] of [["24 jam terakhir", ai.hari], ["7 hari terakhir", ai.pekan]]) {
      const p = node("p", undefined, "rinci");
      p.append(node("b", judul + ": "));
      p.append(document.createTextNode(r.jumlah ? `${r.jumlah} penilaian pemeriksa · kecocokan model kita dengan pemeriksa ${persen(r.cocok, r.tegas)} ` +
        `(dari ${r.tegas} jawaban tegas) · terlewat model kita ${r.ai_saja} · alarm keliru model kita ${r.kita_saja} · ` +
        `token ${r.token_masuk + r.token_keluar}` : "belum ada penilaian pemeriksa."));
      const suara = Object.entries(r.suara || {});
      if (suara.length) p.append(document.createTextNode(" · suara: " + suara.map(([k, n]) => `${LABEL_SUARA[k] || k} ${n}`).join(", ")));
      const kerumunan = Object.entries(r.kerumunan || {});
      if (kerumunan.length) p.append(document.createTextNode(" · kerumunan: " + kerumunan.map(([k, n]) => `${LABEL_SUARA[k] || k} ${n}`).join(", ")));
      box.append(p);
    }
    const mb = (ai.latih.byte / 1048576).toFixed(1);
    box.append(node("p", `Bahan latih tersimpan: ${ai.latih.berkas} berkas harian (${mb} MB).`, "rinci"));
  }

  // ---- belajar di latar -----------------------------------------------------------------------------
  const NAMA_TOLOK = { rlvs: "RLVS", airtlab: "AIRTLab", bus: "Bus", ut: "UT-Interaction" };
  const STATUS_BELAJAR = { lolos: "Lolos gerbang", tidak_lolos: "Tidak lolos gerbang", kurang_data: "Belum cukup data", galat: "Gagal" };

  function waktuLokal(detik) { return detik ? new Date(detik * 1000).toLocaleString(window.SahabatI18n ? window.SahabatI18n.lokal() : "id-ID") : "-"; }

  function barisGerbang(g) {
    const out = [];
    for (const [k, lama] of Object.entries(g.tolok_lama || {})) {
      const baru = (g.tolok_baru || {})[k] || {};
      out.push(`${NAMA_TOLOK[k] || k}: kena ${lama.tp}/${lama.pos} → ${baru.tp}/${baru.pos}, alarm keliru ${lama.fp}/${lama.neg} → ${baru.fp}/${baru.neg}`);
    }
    if (g.sekolah_lama) out.push(`Data sekolah 7 hari: kena ${g.sekolah_lama.tp}/${g.sekolah_lama.pos} → ${g.sekolah_baru.tp}/${g.sekolah_baru.pos}, ` +
      `alarm keliru ${g.sekolah_lama.fp}/${g.sekolah_lama.neg} → ${g.sekolah_baru.fp}/${g.sekolah_baru.neg}`);
    return out;
  }

  async function muatBelajar() {
    const box = $("su-belajar"); box.textContent = "";
    const r = await api("/api/super/belajar");
    const d = r.data;
    const ada = r.status === 200 && d.ok && d.tersedia;
    $("su-belajar-latih").hidden = $("su-belajar-kembali").hidden = !ada;
    if (!ada) { box.append(node("p", d.error || "Belajar di latar hanya ada di server pemroses kamera.", "rinci")); return; }
    if (!d.bekal) box.append(node("p", "Bekal latih belum dipasang di server (bekal-kekerasan-1.joblib di folder data/bekal). Tanpa bekal, latih tidak bisa berjalan.", "rinci"));
    const s = d.status || {};
    box.append(node("p", d.berjalan ? "Latih sedang berjalan …" :
      `Latih terakhir: ${s.selesai ? waktuLokal(s.selesai) + " · " + (s.pesan || STATUS_BELAJAR[s.status] || s.status || "-") : "belum pernah"}` +
      ` · latih berikutnya ${waktuLokal(d.berikutnya)}`, "rinci"));
    if (s.data) box.append(node("p", `Data: ${s.data.kejadian || 0} penilaian pemeriksa yang yakin · latih ${s.data.latih || 0} (${s.data.latih_kekerasan || 0} kekerasan) · ` +
      `uji ${s.data.uji || 0} (${s.data.uji_kekerasan || 0} kekerasan)`, "rinci"));
    const ul = node("ul");
    for (const v of d.versi || []) {
      const li = node("li", undefined, "pg-kartu");
      const aktif = d.aktif && d.aktif.versi === v.versi;
      const asal = v.sumber === "belajar" ? (v.lolos ? "hasil belajar, lolos gerbang" : "hasil belajar, tidak lolos") :
                   v.sumber === "bawaan" ? "model bawaan image" : "model sebelumnya";
      li.append(node("div", `Versi ${v.versi} · ${v.dibuat} · ${asal}` + (aktif ? " · TERPASANG" : ""), "judul"));
      for (const baris of barisGerbang(v.gerbang || {})) li.append(node("div", baris, "rinci"));
      for (const a of v.alasan || []) li.append(node("div", "Tidak lolos: " + a, "rinci"));
      if (!aktif && (v.sumber !== "belajar" || v.lolos)) {
        const b = node("button", "Pasang versi ini");
        b.type = "button";
        b.addEventListener("click", async () => {
          if (!(await UI.konfirmasi({ judul: `Pasang model versi ${v.versi}?`, teks: "Semua kamera yang menyala langsung memakai model ini. Model sekarang tetap tersimpan dan bisa dikembalikan.", tombol: "Pasang" }))) return;
          b.disabled = true;
          const h = await api("/api/super/belajar/pasang", { versi: v.versi });
          pesan(h.status === 200 && h.data.ok ? `Versi ${h.data.versi} terpasang (${h.data.kamera} kamera berjalan ikut berganti).` : (h.data.error || "Gagal memasang."), !(h.status === 200 && h.data.ok));
          muatBelajar();
        });
        li.append(b);
      }
      ul.append(li);
    }
    box.append(ul);
  }

  async function latihSekarang() {
    const r = await api("/api/super/belajar/latih", {});
    pesan(r.status === 200 && r.data.ok ? "Latih dimulai di latar (bisa 10-20 menit). Buka menu ini lagi nanti untuk melihat hasilnya." : (r.data.error || "Gagal."), !(r.status === 200 && r.data.ok));
    muatBelajar();
  }

  async function kembaliModel() {
    if (!(await UI.konfirmasi({ judul: "Kembalikan model sebelumnya?", teks: "Semua kamera yang menyala langsung memakainya.", tombol: "Kembalikan" }))) return;
    const r = await api("/api/super/belajar/kembali", {});
    pesan(r.status === 200 && r.data.ok ? `Dikembalikan ke versi ${r.data.versi}.` : (r.data.error || "Gagal."), !(r.status === 200 && r.data.ok));
    muatBelajar();
  }

  async function buatAkun() {
    const g = $("su-baru-grup").value;
    const ok = await kirim("/api/super/akun", { nama: $("su-baru-nama").value, email: $("su-baru-email").value, sandi: $("su-baru-sandi").value,
                                                grup_id: g ? Number(g) : null }, "Akun dibuat. Berikan email dan kata sandinya ke pemilik akun.");
    if (ok) { $("su-baru-nama").value = ""; $("su-baru-email").value = ""; $("su-baru-sandi").value = ""; }
  }

  async function buatGrup() {
    if (await kirim("/api/super/grup", { nama: $("su-grup-nama").value }, "Grup dibuat. Masukkan akun lewat pilihan grup di menu Akun sekolah.")) $("su-grup-nama").value = "";
  }

  // ---- data wajah -----------------------------------------------------------------------------------
  let akunWajah = null, urlFoto = [];

  function isiPilihanAkun() {
    const s = $("su-wj-akun"), lama = s.value;
    s.textContent = "";
    for (const a of data.akun) s.append(new Option(a.nama + (a.grup ? ` (grup ${a.grup})` : ""), String(a.id)));
    if (lama && [...s.options].some((o) => o.value === lama)) s.value = lama;
    if (s.value && s.value !== String(akunWajah)) muatWajah();
  }

  function isiBerkas() {
    const t = $("su-wj-berkas"), n = Number($("su-wj-jumlah").value);
    t.textContent = "";
    const judul = n === 1 ? ["Foto wajah"] : ["Foto depan", "Foto agak ke kiri", "Foto agak ke kanan"];
    for (let i = 0; i < n; i++) {
      const l = node("label", judul[i] + " ");
      const f = node("input"); f.type = "file"; f.accept = "image/jpeg,image/png"; f.className = "su-wj-foto";
      l.append(f); t.append(l);
    }
  }

  async function fotoKecil(berkas) {
    // diperkecil di perangkat ini (sisi terpanjang 960) supaya unggahan ringan; server memeriksa mutunya
    const bmp = await createImageBitmap(berkas);
    const s = Math.min(1, 960 / Math.max(bmp.width, bmp.height)), c = document.createElement("canvas");
    c.width = Math.round(bmp.width * s); c.height = Math.round(bmp.height * s);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    return await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.9));
  }

  async function muatWajah() {
    akunWajah = Number($("su-wj-akun").value);
    const ul = $("su-wj-daftar"); ul.textContent = "";
    for (const u of urlFoto) URL.revokeObjectURL(u);
    urlFoto = [];
    if (!akunWajah) return;
    const r = await api("/api/super/wajah?akun=" + akunWajah);
    if (!r.data.ok) { $("su-wj-status").textContent = r.data.error || "Gagal memuat data wajah."; return; }
    $("su-wj-status").textContent = r.data.tersedia ? `${r.data.orang.length} orang terdaftar di akun ini.`
      : "Model wajah belum terpasang di server: data bisa dilihat, tetapi foto baru belum bisa didaftarkan dan wajah belum dikenali.";
    for (const o of r.data.orang) {
      const li = node("li", undefined, "su-wajah pg-kartu");
      const foto = node("span", undefined, "foto");
      for (let n = 1; n <= o.foto; n++) {
        const img = node("img"); img.alt = `Foto ${n} ${o.nama}`; img.width = 48; img.height = 48;
        fetch(`/api/super/wajah/${o.id}/foto/${n}`, { headers: { Authorization: "Bearer " + token } })
          .then((x) => (x.ok ? x.blob() : null)).then((b) => { if (b) { const u = URL.createObjectURL(b); urlFoto.push(u); img.src = u; } });
        foto.append(img);
      }
      li.append(foto, node("div", o.nama + (o.kelas ? ` (${o.kelas})` : ""), "judul"),
                node("div", `${o.foto} foto` + (o.live ? ` · ${o.live} tambahan dari kamera` : "") + (o.foto ? "" : " · belum bisa dikenali"), "rinci"));
      const h = node("button", "Hapus"); h.type = "button"; h.className = "bahaya";
      h.addEventListener("click", async () => {
        if (!(await UI.konfirmasi({ judul: "Hapus data wajah?", teks: `Foto dan ciri wajah ${o.nama} dihapus permanen.`, tombol: "Hapus", bahaya: true }))) return;
        const x = await api(`/api/super/wajah/${o.id}/hapus`, {});
        pesan(x.data.ok ? `Data wajah ${o.nama} dihapus.` : (x.data.error || "Gagal menghapus."), !x.data.ok);
        muatWajah();
      });
      li.append(h); ul.append(li);
    }
  }

  async function daftarkanWajah() {
    const berkas = [...document.querySelectorAll(".su-wj-foto")].map((f) => f.files[0]).filter(Boolean);
    const perlu = Number($("su-wj-jumlah").value);
    if (!$("su-wj-setuju").checked) { pesan("Centang dulu persetujuan orang tua/wali.", true); return; }
    if (berkas.length < perlu) { pesan(`Pilih ${perlu} foto.`, true); return; }
    const tombol = $("su-wj-daftarkan"); tombol.disabled = true;
    try {
      const r = await api("/api/super/wajah", { akun: akunWajah, nama: $("su-wj-nama").value, kelas: $("su-wj-kelas").value });
      if (!r.data.ok) { pesan(r.data.error || "Gagal.", true); return; }
      const id = r.data.orang.id, ditolak = [];
      let diterima = 0;
      for (let i = 0; i < berkas.length; i++) {
        const blob = await fotoKecil(berkas[i]);
        const x = await fetch(`/api/super/wajah/${id}/foto`, { method: "POST", headers: { "Content-Type": "image/jpeg", Authorization: "Bearer " + token }, body: blob });
        let d = {}; try { d = await x.json(); } catch (e) { /* kosong */ }
        if (d.ok) diterima++; else ditolak.push(`foto ${i + 1}: ${d.error || "gagal"}`);
      }
      if (!diterima) {
        await api(`/api/super/wajah/${id}/hapus`, {});
        pesan("Tidak ada foto yang layak, data tidak disimpan. " + ditolak.join("; "), true);
      } else {
        pesan(`${r.data.orang.nama} terdaftar dengan ${diterima} foto.` + (ditolak.length ? " Ditolak: " + ditolak.join("; ") : ""), ditolak.length > 0);
        $("su-wj-nama").value = ""; $("su-wj-kelas").value = ""; $("su-wj-setuju").checked = false; isiBerkas();
      }
      muatWajah();
    } finally { tombol.disabled = false; }
  }

  // ---- buka dan tutup ----
  function buka() {
    pesan("");
    const d = $("dlg-super");
    if (!d.open) d.showModal();
    atasNav(navAwal());
    muat().then(() => pilihBagian(bagian));
    pilihBagian(bagian);
  }

  function terimaSaya(d) { token = d.token; $("btn-super").hidden = !d.super; }
  document.addEventListener("sahabat-saya", (ev) => terimaSaya(ev.detail));
  if (window.SahabatSaya) terimaSaya(window.SahabatSaya);           // halaman sudah masuk sebelum skrip ini dimuat

  bangunNav();
  ringkasan = window.SahabatAnalitik.ringkasan($("su-ringkasan"), api, pesan);
  aktivitas = window.SahabatAnalitik.aktivitas($("su-aktivitas"), api, pesan, () => token, () => data.akun);
  pengelola = window.SahabatPengguna.pasang({ kontainer: $("su-pengguna"), token: () => token, dasar: "/api/super/pengguna", semuaAkun: true,
                                              akun: () => data.akun, pesan, bukaAktivitas: (email) => { pilihBagian("aktivitas"); aktivitas.cari(email); } });
  $("btn-super").addEventListener("click", buka);
  layarKecil.addEventListener("change", () => { if ($("dlg-super").open) atasNav(navAwal()); });      // layar diputar atau jendela diubah ukurannya
  $("su-menu").addEventListener("click", () => atasNav(!navBuka()));
  $("su-scrim").addEventListener("click", () => atasNav(false));
  $("dlg-super").addEventListener("close", () => { ringkasan.sembunyi(); });
  $("dlg-super").addEventListener("keydown", (e) => { if (e.key === "Escape" && layarKecil.matches && navBuka()) { e.preventDefault(); e.stopPropagation(); atasNav(false); } });
  $("su-belajar-latih").addEventListener("click", latihSekarang);
  $("su-belajar-kembali").addEventListener("click", kembaliModel);
  $("su-buat").addEventListener("click", buatAkun);
  $("su-grup-buat").addEventListener("click", buatGrup);
  $("su-wj-akun").addEventListener("change", muatWajah);
  $("su-wj-jumlah").addEventListener("change", isiBerkas);
  $("su-wj-daftarkan").addEventListener("click", daftarkanWajah);
  isiBerkas();
})();
