// Panel superadmin: semua akun, pembuatan akun, ganti kata sandi, dan grup (akun dalam satu grup dipantau sebagai satu sistem).
// Tombolnya hanya muncul untuk superadmin; server tetap memeriksa hak di setiap permintaan. Semua teks dari server lewat textContent.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let token = null, data = { akun: [], grup: [] };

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
    data = { akun: d.akun || [], grup: d.grup || [] };
    gambar();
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
      baris.append(s, b); li.append(baris); ul.append(li);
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
    const tempat = $("su-baru-grup-tempat"); tempat.textContent = "";
    const s = pilihGrup(null, "Tanpa grup"); s.id = "su-baru-grup"; tempat.append(s);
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

  function terimaSaya(d) { token = d.token; $("btn-super").hidden = !d.super; }
  document.addEventListener("sahabat-saya", (ev) => terimaSaya(ev.detail));
  if (window.SahabatSaya) terimaSaya(window.SahabatSaya);           // halaman sudah masuk sebelum skrip ini dimuat
  $("btn-super").addEventListener("click", () => { pesan(""); const d = $("dlg-super"); if (!d.open) d.showModal(); muat(); });
  $("su-buat").addEventListener("click", buatAkun);
  $("su-grup-buat").addEventListener("click", buatGrup);
})();
