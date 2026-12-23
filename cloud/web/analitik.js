// Aktivitas (log) di panel Superadmin. Semua teks dari server lewat textContent. Semua jam WIB.
(() => {
  "use strict";
  const UI = window.SahabatUI, node = UI.node;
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
  const ZONA = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Jakarta"; } catch (e) { return "Asia/Jakarta"; } })();
  const angka = (n) => new Intl.NumberFormat("id-ID").format(n || 0);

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

  window.SahabatAnalitik = { aktivitas };
})();
