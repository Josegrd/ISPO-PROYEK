// Panel Model: versi model yang tersimpan, pasang/kembalikan, dan usulan ambang kekerasan dari tanda guru.
// Semua teks dari server hanya lewat textContent, tidak pernah innerHTML. Mengganti model butuh kotak persetujuan.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const dialog = $("model-dialog");

  function node(tag, text, cls) {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }

  const pct = (v) => Math.round(v * 100) + "%";

  function renderKalibrasi(data) {
    const box = $("model-kalibrasi");
    box.textContent = "";
    const s = data.kalibrasi.semua;
    box.append(node("p", `Ambang sekarang: ${data.ambang_sekarang}. Data bertanda guru: ${s.benar} kejadian benar, ${s.keliru} alarm keliru.`));
    if (s.usulan === null) {
      box.append(node("p", "Belum ada usulan: " + s.alasan + "."));
      return;
    }
    box.append(node("p", `Usulan ambang: ${s.usulan}. Dari ${s.benar} kejadian benar, ${s.benar_tetap} tetap berbunyi `
      + `(selang ${pct(s.benar_tetap_selang[0])}–${pct(s.benar_tetap_selang[1])}); dari ${s.keliru} alarm keliru, `
      + `${s.keliru_tersaring} tersaring (selang ${pct(s.keliru_tersaring_selang[0])}–${pct(s.keliru_tersaring_selang[1])}).`, "ai-ok"));
    box.append(node("p", "Ini hanya usulan. Ubah ambang di pengaturan bila Anda setuju. Riwayat tidak memuat kejadian yang terlewat, "
      + "jadi alat ini hanya bisa mengurangi alarm keliru."));
  }

  function renderList(data) {
    const list = $("model-list");
    list.textContent = "";
    $("model-empty").hidden = data.versi.length > 0;
    const aktif = data.aktif.versi;
    for (const v of data.versi.slice().reverse()) {
      const li = node("li", undefined, "model-item");
      li.dataset.aktif = v.versi === aktif ? "1" : "0";
      li.append(node("div", `Versi ${v.versi} · ${v.dibuat}` + (v.versi === aktif ? " · TERPASANG" : ""), "ai-item-title"));
      if (v.catatan) li.append(node("div", v.catatan, "ai-item-reason"));
      const skor = Object.entries(v.skor || {}).map(([k, x]) => `${k}: ${x}`).join(", ");
      if (skor) li.append(node("div", "Skor: " + skor, "ai-item-reason"));
      if (v.versi !== aktif) {
        const b = node("button", "Pasang versi " + v.versi);
        b.addEventListener("click", () => ubah("/api/model/pasang", { versi: v.versi }));
        li.append(b);
      }
      list.append(li);
    }
    $("model-kembali").disabled = typeof data.aktif.sebelumnya !== "number";
  }

  async function load() {
    try {
      const data = await (await fetch("/api/model", { cache: "no-store" })).json();
      $("model-note").textContent = data.catatan;
      renderKalibrasi(data);
      renderList(data);
    } catch (e) {
      $("model-msg").textContent = "Tidak bisa membaca daftar model.";
    }
  }

  async function ubah(url, extra) {
    const msg = $("model-msg");
    if (!$("model-setuju").checked) { msg.textContent = "Centang kotak persetujuan dulu."; return; }
    try {
      const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...extra, setuju: true }) });
      const body = await r.json();
      msg.textContent = body.ok ? `Versi ${body.versi} terpasang. ${body.catatan}` : (body.error || "Gagal mengganti model.");
      if (body.ok) { $("model-setuju").checked = false; load(); }
    } catch (e) {
      msg.textContent = "Gagal mengganti model.";
    }
  }

  $("model").addEventListener("click", () => { $("model-msg").textContent = ""; dialog.showModal(); load(); });
  $("model-close").addEventListener("click", () => dialog.close());
  $("model-kembali").addEventListener("click", () => ubah("/api/model/kembali", {}));
})();
