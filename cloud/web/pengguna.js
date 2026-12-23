// Pengelola pengguna, dipakai dua tempat: dialog "Pengguna" untuk admin sekolah (hanya sekolahnya sendiri) dan bagian Pengguna di panel
// Superadmin (semua akun). Tiga tingkat saja: superadmin, admin sekolah, guru (membuka dan memasang kamera kelas). Server memeriksa hak di setiap permintaan;
// tombol yang disembunyikan di sini hanya kemudahan. Semua teks dari server lewat textContent.
(() => {
  "use strict";
  const UI = window.SahabatUI, node = UI.node;
  const LABEL = { superadmin: "Superadmin", admin_sekolah: "Admin sekolah", guru: "Guru" };
  const HAK = { admin_sekolah: "Mengatur semua di sekolahnya, termasuk akun admin dan guru.", guru: "Melihat kamera dan Riwayat, memeriksa alarm, dan memasang Penyambung untuk kelasnya. Tidak mengubah pengaturan atau pengguna." };

  /** opsi: {kontainer, token(), dasar, semuaAkun, akun() -> [{id, nama}], pesan(teks, gagal)} */
  function pasang(opsi) {
    const { kontainer, dasar } = opsi;
    const status = { daftar: [], saya: 0, cari: "", akun: "", peran: "" };
    kontainer.textContent = "";

    async function api(url, body) {
      const r = await fetch(url, { method: body ? "POST" : "GET", headers: { "Content-Type": "application/json", Authorization: "Bearer " + opsi.token() },
                                   body: body ? JSON.stringify(body) : undefined });
      let d = {};
      try { d = await r.json(); } catch (e) { /* kosong */ }
      return { status: r.status, data: d };
    }
    const lapor = (teks, gagal) => opsi.pesan(teks, gagal);
    async function jalan(url, body, berhasil) {
      const r = await api(url, body);
      if (r.data.ok) { lapor(berhasil, false); await muat(); return true; }
      lapor(r.data.error || "Gagal.", true);
      return false;
    }

    // ---- kerangka ----
    const kepala = node("div", undefined, "pg-alat");
    const cari = node("input"); cari.type = "search"; cari.placeholder = "Cari nama atau email"; cari.setAttribute("aria-label", "Cari pengguna"); cari.maxLength = 60;
    const fPeran = node("select"); fPeran.setAttribute("aria-label", "Saring menurut tingkat");
    for (const [v, t] of [["", "Semua tingkat"], ["admin_sekolah", "Admin sekolah"], ["guru", "Guru"], ["superadmin", "Superadmin"]]) fPeran.append(new Option(t, v));
    const fAkun = node("select"); fAkun.setAttribute("aria-label", "Saring menurut akun sekolah");
    kepala.append(cari, fPeran);
    if (opsi.semuaAkun) kepala.append(fAkun);
    const tambahTombol = node("button", "+ Tambah pengguna"); tambahTombol.type = "button"; tambahTombol.className = "utama";
    kepala.append(tambahTombol);
    const ringkas = node("p", undefined, "catatan");
    const daftar = node("ul", undefined, "pg-daftar");
    const hak = node("div", undefined, "pg-hak");
    for (const k of ["admin_sekolah", "guru"]) {
      const b = node("div"); b.append(node("b", LABEL[k] + ": "), document.createTextNode(HAK[k])); hak.append(b);
    }
    if (opsi.semuaAkun) { const b = node("div"); b.append(node("b", "Superadmin: "), document.createTextNode("Semuanya, di semua akun. Hak ini hanya bisa diberikan dari baris perintah di server.")); hak.prepend(b); }
    kontainer.append(kepala, ringkas, daftar, hak);

    // ---- dialog tambah dan ubah ----
    function dialogForm(judul, medan, tombol) {
      return new Promise((selesai) => {
        const d = node("dialog", undefined, "dlg-minta"); d.setAttribute("aria-label", judul);
        const f = node("form"); f.method = "dialog";
        f.append(node("h2", judul));
        const el = {};
        for (const m of medan) {
          const l = node("label", m.label);
          let i;
          if (m.pilihan) { i = node("select"); for (const [v, t] of m.pilihan) i.append(new Option(t, v)); }
          else { i = node("input"); i.type = m.tipe || "text"; i.autocomplete = m.tipe === "password" ? "new-password" : "off"; if (m.max) i.maxLength = m.max; }
          i.value = m.nilai ?? ""; if (m.wajib) i.required = true;
          if (m.catatan) l.append(node("span", m.catatan, "catatan"));
          l.append(i); f.append(l); el[m.nama] = i;
        }
        const baris = node("div", undefined, "baris");
        const ok = node("button", tombol || "Simpan"); ok.type = "submit";
        const batal = node("button", "Batal"); batal.type = "button";
        baris.append(ok, batal); f.append(baris); d.append(f); document.body.append(d);
        let hasil = null;
        batal.addEventListener("click", () => d.close());
        f.addEventListener("submit", () => { hasil = Object.fromEntries(Object.entries(el).map(([k, i]) => [k, i.value])); });
        d.addEventListener("close", () => { d.remove(); selesai(hasil); });
        d.showModal();
        Object.values(el)[0].focus();
      });
    }

    const pilihanPeran = [["guru", "Guru (membuka dan memasang kamera kelas)"], ["admin", "Admin sekolah (mengatur semua di sekolahnya)"]];

    async function tambah() {
      const medan = [];
      if (opsi.semuaAkun) medan.push({ nama: "sekolah_id", label: "Akun sekolah", pilihan: opsi.akun().map((a) => [String(a.id), a.nama]), nilai: fAkun.value || undefined, wajib: true });
      medan.push({ nama: "nama", label: "Nama", max: 80 }, { nama: "email", label: "Email", tipe: "email", wajib: true, max: 254 },
                 { nama: "peran", label: "Tingkat", pilihan: pilihanPeran, nilai: "guru" },
                 { nama: "sandi", label: "Kata sandi (minimal 10 karakter)", tipe: "password", wajib: true, max: 200 });
      const h = await dialogForm("Tambah pengguna", medan, "Tambah");
      if (!h) return;
      const badan = { email: h.email, nama: h.nama, peran: h.peran, sandi: h.sandi };
      if (opsi.semuaAkun) badan.sekolah_id = Number(h.sekolah_id);
      await jalan(dasar, badan, "Pengguna ditambahkan. Berikan email dan kata sandinya kepada orangnya.");
    }

    async function ubah(u) {
      const medan = [{ nama: "nama", label: "Nama", nilai: u.nama, max: 80 }, { nama: "email", label: "Email", tipe: "email", nilai: u.email, wajib: true, max: 254 },
                     { nama: "peran", label: "Tingkat", pilihan: pilihanPeran, nilai: u.peran }];
      if (opsi.semuaAkun) medan.push({ nama: "pindah_ke", label: "Akun sekolah", pilihan: opsi.akun().map((a) => [String(a.id), a.nama]), nilai: String(u.sekolah_id),
                                       catatan: " Memindahkan akan mengeluarkan pengguna ini dari semua perangkat." });
      const h = await dialogForm("Ubah " + (u.nama || u.email), medan);
      if (!h) return;
      const badan = { nama: h.nama, email: h.email };
      if (u.id !== status.saya) badan.peran = h.peran;
      if (opsi.semuaAkun && Number(h.pindah_ke) !== u.sekolah_id) badan.pindah_ke = Number(h.pindah_ke);
      await jalan(`${dasar}/${u.id}/ubah`, badan, "Perubahan disimpan.");
    }

    // ---- daftar ----
    function kartu(u) {
      const li = node("li", undefined, "pg-kartu" + (u.aktif ? "" : " mati"));
      const atas = node("div", undefined, "pg-atas");
      atas.append(node("span", u.nama || u.email, "judul"), node("span", LABEL[u.label] || u.label, "lencana " + u.label));
      if (!u.aktif) atas.append(node("span", "Nonaktif", "lencana nonaktif"));
      if (u.id === status.saya) atas.append(node("span", "Anda", "lencana saya"));
      li.append(atas);
      if (u.nama) li.append(node("div", u.email, "rinci"));
      if (opsi.semuaAkun) li.append(node("div", "Akun: " + u.sekolah, "rinci"));
      li.append(node("div", `Masuk terakhir: ${u.login_terakhir ? UI.sejak(u.login_terakhir) : "belum pernah"} · ${u.jumlah_masuk} kali masuk`, "rinci"));
      const baris = node("div", undefined, "baris pg-aksi");
      const b = (teks, fn, kelas) => { const x = node("button", teks); x.type = "button"; if (kelas) x.className = kelas; x.addEventListener("click", fn); baris.append(x); };
      if (opsi.bukaAktivitas) b("Aktivitas", () => opsi.bukaAktivitas(u.email));          // log orang ini di menu Aktivitas
      if (u.super) { li.append(node("div", "Hak superadmin hanya bisa diubah dari baris perintah di server.", "rinci"), baris); return li; }
      b("Ubah", () => ubah(u));
      b("Kata sandi", async () => {
        const sandi = await UI.minta({ judul: "Kata sandi baru", teks: `Untuk ${u.nama || u.email}. Pengguna ini harus masuk ulang di semua perangkat.`, label: "Kata sandi (minimal 10 karakter)", tipe: "password" });
        if (sandi) await jalan(`${dasar}/${u.id}/sandi`, { sandi }, "Kata sandi diganti.");
      });
      if (u.id !== status.saya) {
        b(u.aktif ? "Nonaktifkan" : "Aktifkan", async () => {
          if (u.aktif && !(await UI.konfirmasi({ judul: "Nonaktifkan pengguna?", teks: `${u.email} langsung keluar dari semua perangkat dan tidak bisa masuk sampai diaktifkan lagi. Datanya tetap ada.`, tombol: "Nonaktifkan", bahaya: true }))) return;
          await jalan(`${dasar}/${u.id}/ubah`, { aktif: !u.aktif }, u.aktif ? "Pengguna dinonaktifkan." : "Pengguna diaktifkan.");
        });
        b("Hapus", async () => {
          if (await UI.konfirmasi({ judul: "Hapus pengguna?", teks: `${u.email} dihapus permanen. Kejadian dan klip sekolah tidak ikut terhapus.`, tombol: "Hapus", bahaya: true })) await jalan(`${dasar}/${u.id}/hapus`, {}, "Pengguna dihapus.");
        }, "bahaya");
      }
      li.append(baris);
      return li;
    }

    function gambar() {
      daftar.textContent = "";
      const q = status.cari.trim().toLowerCase();
      const tampil = status.daftar.filter((u) => (!status.peran || u.label === status.peran) && (!status.akun || String(u.sekolah_id) === status.akun) &&
        (!q || (u.email + " " + (u.nama || "")).toLowerCase().includes(q)));
      const hitung = (k) => status.daftar.filter((u) => u.label === k).length;
      ringkas.textContent = `${tampil.length} dari ${status.daftar.length} pengguna · ${hitung("admin_sekolah")} admin sekolah · ${hitung("guru")} guru` + (opsi.semuaAkun ? ` · ${hitung("superadmin")} superadmin` : "");
      if (!tampil.length) daftar.append(node("li", "Tidak ada pengguna yang cocok.", "rinci"));
      for (const u of tampil) daftar.append(kartu(u));
    }

    function isiAkun() {
      if (!opsi.semuaAkun) return;
      const lama = fAkun.value;
      fAkun.textContent = "";
      fAkun.append(new Option("Semua akun sekolah", ""));
      for (const a of opsi.akun()) fAkun.append(new Option(a.nama, String(a.id)));
      fAkun.value = [...fAkun.options].some((o) => o.value === lama) ? lama : "";
      status.akun = fAkun.value;
    }

    async function muat() {
      isiAkun();
      const r = await api(dasar);
      if (!r.data.ok) { lapor(r.data.error || "Gagal memuat pengguna.", true); return; }
      status.daftar = r.data.pengguna; status.saya = r.data.saya;
      gambar();
    }

    let tunda = 0;
    cari.addEventListener("input", () => { clearTimeout(tunda); tunda = setTimeout(() => { status.cari = cari.value; gambar(); }, 150); });
    fPeran.addEventListener("change", () => { status.peran = fPeran.value; gambar(); });
    fAkun.addEventListener("change", () => { status.akun = fAkun.value; gambar(); });
    tambahTombol.addEventListener("click", tambah);
    return { muat };
  }

  // ---- dialog admin sekolah ----
  let pengelola = null, tokenSaya = null;
  function pasangDialogAdmin() {
    const dlg = document.getElementById("dlg-pengguna"), tombol = document.getElementById("btn-pengguna");
    if (!dlg || !tombol) return;
    const pesan = document.getElementById("pg-pesan");
    tombol.addEventListener("click", () => {
      if (!pengelola) {
        pengelola = pasang({ kontainer: document.getElementById("pg-isi"), token: () => tokenSaya, dasar: "/api/pengguna", semuaAkun: false,
                             akun: () => [], pesan: (t, g) => { pesan.textContent = t || ""; pesan.dataset.gagal = g ? "1" : ""; } });
      }
      pesan.textContent = "";
      if (!dlg.open) dlg.showModal();
      pengelola.muat();
    });
  }
  document.addEventListener("sahabat-saya", (ev) => { tokenSaya = ev.detail.token; });
  if (window.SahabatSaya) tokenSaya = window.SahabatSaya.token;
  pasangDialogAdmin();

  // ---- Akun saya: semua pengguna (guru juga) bisa melihat tingkatnya dan mengganti kata sandinya sendiri ----
  function pasangAkunSaya() {
    const dlg = document.getElementById("dlg-akun"), tombol = document.getElementById("btn-akun"), form = document.getElementById("ak-form");
    if (!dlg || !tombol) return;
    const pesan = document.getElementById("ak-pesan");
    const lapor = (t, g) => { pesan.textContent = t || ""; pesan.dataset.gagal = g ? "1" : ""; };
    tombol.addEventListener("click", () => {
      const s = window.SahabatSaya || {}, info = document.getElementById("ak-info");
      info.textContent = "";
      info.append(node("div", s.nama || "Sahabat", "judul"), node("div", s.email || "", "rinci"), node("div", `${LABEL[s.tingkat] || "-"} · ${s.sekolah || ""}`, "rinci"));
      document.getElementById("ak-hak").textContent = HAK[s.tingkat] || (s.tingkat === "superadmin" ? "Superadmin: semuanya, di semua akun." : "");
      form.reset(); lapor("");
      if (!dlg.open) dlg.showModal();
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const baru = document.getElementById("ak-baru").value;
      if (baru !== document.getElementById("ak-ulang").value) { lapor("Kata sandi baru dan pengulangannya tidak sama.", true); return; }
      const r = await fetch("/api/saya/sandi", { method: "POST", headers: { "Content-Type": "application/json", Authorization: "Bearer " + tokenSaya },
                                                  body: JSON.stringify({ lama: document.getElementById("ak-lama").value, baru }) });
      let d = {}; try { d = await r.json(); } catch (x) { /* kosong */ }
      if (d.ok) { form.reset(); lapor("Kata sandi diganti.", false); } else lapor(d.error || "Gagal mengganti kata sandi.", true);
    });
  }
  pasangAkunSaya();

  window.SahabatPengguna = { pasang };
})();
