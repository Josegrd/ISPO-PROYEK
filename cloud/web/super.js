// Panel superadmin: semua akun, pembuatan akun, ganti kata sandi, grup (akun dalam satu grup dipantau sebagai satu sistem), dan AI penentu
// (penyedia, cara AI dipakai per akun, dan kecocokan model kita dengan AI).
// Tombolnya hanya muncul untuk superadmin; server tetap memeriksa hak di setiap permintaan. Semua teks dari server lewat textContent.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let token = null, data = { akun: [], grup: [], ai: null };
  const MODE_AI = [["penuh", "AI memutuskan + memindai saat ramai"], ["ragu", "AI hanya memeriksa alarm model kita"],
                   ["catat", "Model kita memutuskan, AI mencatat"]];

  function node(tag, teks, kelas) {
    const e = document.createElement(tag);
    if (teks !== undefined) e.textContent = teks;
    if (kelas) e.className = kelas;
    return e;
  }

  async function api(url, body) {
    const r = await fetch(url, { method: body ? "POST" : "GET", headers: { "Content-Type": "application/json", Authorization: "Bearer " + token },
                                 body: body ? JSON.stringify(body) : undefined });
    let d = {};
    try { d = await r.json(); } catch (e) { /* kosong */ }
    return { status: r.status, data: d };
  }

  function pesan(teks, gagal) { const p = $("su-pesan"); p.textContent = teks || ""; p.dataset.gagal = gagal ? "1" : ""; }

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

  function gambar() {
    const ul = $("su-akun"); ul.textContent = "";
    for (const a of data.akun) {
      const li = node("li");
      li.append(node("div", a.nama + (a.super ? " (superadmin)" : ""), "judul"));
      li.append(node("div", `${a.email || "-"} · ${a.kamera_aktif} kamera menyala` + (a.grup ? ` · grup ${a.grup}` : ""), "rinci"));
      const baris = node("div", undefined, "baris");
      const s = pilihGrup(a.grup_id, "Tanpa grup (berdiri sendiri)");
      s.setAttribute("aria-label", "Grup untuk " + a.nama);
      s.addEventListener("change", () => kirim(`/api/super/akun/${a.id}/grup`, { grup_id: s.value ? Number(s.value) : null },
                                               s.value ? `${a.nama} masuk grup.` : `${a.nama} keluar dari grup.`));
      const b = node("button", "Ganti kata sandi"); b.type = "button";
      b.addEventListener("click", async () => {
        const sandi = window.prompt(`Kata sandi baru untuk ${a.nama} (minimal 10 karakter). Semua perangkat akun itu harus masuk ulang.`);
        if (sandi) await kirim(`/api/super/akun/${a.id}/sandi`, { sandi }, `Kata sandi ${a.nama} diganti.`);
      });
      const m = node("select");
      for (const [nilai, teks] of MODE_AI) m.append(new Option(teks, nilai));
      m.value = a.ai_mode || "penuh"; m.setAttribute("aria-label", "Cara AI dipakai untuk " + a.nama);
      m.addEventListener("change", () => kirim(`/api/super/akun/${a.id}/ai`, { mode: m.value }, `Cara AI untuk ${a.nama} diganti.`));
      baris.append(s, m, b); li.append(baris);
      if (!a.ai_aktif) li.append(node("div", "AI belum dinyalakan admin akun ini (Pengaturan: Simpan klip dan AI).", "rinci"));
      ul.append(li);
    }
    const ug = $("su-grup"); ug.textContent = "";
    if (!data.grup.length) ug.append(node("li", "Belum ada grup.", "rinci"));
    for (const g of data.grup) {
      const li = node("li");
      li.append(node("div", g.nama, "judul"));
      const anggota = data.akun.filter((a) => a.grup_id === g.id).map((a) => a.nama);
      li.append(node("div", anggota.length ? "Anggota: " + anggota.join(", ") : "Belum ada anggota", "rinci"));
      const b = node("button", "Hapus grup"); b.type = "button";
      b.addEventListener("click", async () => {
        if (window.confirm(`Hapus grup ${g.nama}? Anggotanya kembali berdiri sendiri; data tiap akun tidak terhapus.`)) await kirim(`/api/super/grup/${g.id}/hapus`, {}, "Grup dihapus.");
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
    if (!ai || !ai.tersedia) { box.append(node("p", "Belum ada kunci AI di server: isi SAHABAT_AI_KEY (SumoPod) dan/atau SAHABAT_OPENAI_KEY di .env.", "rinci")); return; }
    const ul = node("ul");
    for (const p of ai.penyedia) {
      const li = node("li");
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
      p.append(document.createTextNode(r.jumlah ? `${r.jumlah} penilaian AI · kecocokan model kita dengan AI ${persen(r.cocok, r.tegas)} ` +
        `(dari ${r.tegas} jawaban tegas) · terlewat model kita ${r.ai_saja} · alarm keliru model kita ${r.kita_saja} · ` +
        `token ${r.token_masuk + r.token_keluar}` : "belum ada penilaian AI."));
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

  function waktuLokal(detik) { return detik ? new Date(detik * 1000).toLocaleString("id-ID") : "-"; }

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
    if (s.data) box.append(node("p", `Data: ${s.data.kejadian || 0} penilaian AI yang yakin · latih ${s.data.latih || 0} (${s.data.latih_kekerasan || 0} kekerasan) · ` +
      `uji ${s.data.uji || 0} (${s.data.uji_kekerasan || 0} kekerasan)`, "rinci"));
    const ul = node("ul");
    for (const v of d.versi || []) {
      const li = node("li");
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
          if (!confirm(`Pasang model versi ${v.versi}? Semua kamera yang menyala langsung memakai model ini. Model sekarang tetap tersimpan dan bisa dikembalikan.`)) return;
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
    pesan(r.status === 200 && r.data.ok ? "Latih dimulai di latar (bisa 10-20 menit). Buka panel ini lagi nanti untuk melihat hasilnya." : (r.data.error || "Gagal."), !(r.status === 200 && r.data.ok));
    muatBelajar();
  }

  async function kembaliModel() {
    if (!confirm("Kembalikan ke model yang terpasang sebelumnya? Semua kamera yang menyala langsung memakainya.")) return;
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
    if (await kirim("/api/super/grup", { nama: $("su-grup-nama").value }, "Grup dibuat. Masukkan akun lewat pilihan grup di daftar akun.")) $("su-grup-nama").value = "";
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
      const li = node("li", undefined, "su-wajah");
      const foto = node("span", undefined, "foto");
      for (let n = 1; n <= o.foto; n++) {
        const img = node("img"); img.alt = `Foto ${n} ${o.nama}`; img.width = 48; img.height = 48;
        fetch(`/api/super/wajah/${o.id}/foto/${n}`, { headers: { Authorization: "Bearer " + token } })
          .then((x) => (x.ok ? x.blob() : null)).then((b) => { if (b) { const u = URL.createObjectURL(b); urlFoto.push(u); img.src = u; } });
        foto.append(img);
      }
      li.append(foto, node("div", o.nama + (o.kelas ? ` (${o.kelas})` : ""), "judul"),
                node("div", `${o.foto} foto` + (o.live ? ` · ${o.live} tambahan dari kamera` : "") + (o.foto ? "" : " · belum bisa dikenali"), "rinci"));
      const h = node("button", "Hapus"); h.type = "button";
      h.addEventListener("click", async () => {
        if (!confirm(`Hapus data wajah ${o.nama}? Foto dan ciri wajahnya dihapus permanen.`)) return;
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

  function terimaSaya(d) { token = d.token; $("btn-super").hidden = !d.super; }
  document.addEventListener("sahabat-saya", (ev) => terimaSaya(ev.detail));
  if (window.SahabatSaya) terimaSaya(window.SahabatSaya);           // halaman sudah masuk sebelum skrip ini dimuat
  $("btn-super").addEventListener("click", () => { pesan(""); const d = $("dlg-super"); if (!d.open) d.showModal(); muat(); muatBelajar(); });
  $("su-belajar-latih").addEventListener("click", latihSekarang);
  $("su-belajar-kembali").addEventListener("click", kembaliModel);
  $("su-buat").addEventListener("click", buatAkun);
  $("su-grup-buat").addEventListener("click", buatGrup);
  $("su-wj-akun").addEventListener("change", muatWajah);
  $("su-wj-jumlah").addEventListener("change", isiBerkas);
  $("su-wj-daftarkan").addEventListener("click", daftarkanWajah);
  isiBerkas();
})();
