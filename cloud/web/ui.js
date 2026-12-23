// Bagian tampilan bersama: ikon mata di semua kolom kata sandi, serta dialog tanya/konfirmasi yang menggantikan prompt() dan confirm() bawaan
// browser (kata sandi yang diketik di prompt() terlihat jelas dan tampilannya tidak mengikuti tema). Semua teks lewat textContent.
(() => {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";

  function ikon(tercoret) {
    const s = document.createElementNS(NS, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", "22"); s.setAttribute("height", "22"); s.setAttribute("aria-hidden", "true");
    s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "2");
    s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round");
    const jalur = (d) => { const p = document.createElementNS(NS, "path"); p.setAttribute("d", d); s.append(p); };
    jalur("M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z");
    const c = document.createElementNS(NS, "circle"); c.setAttribute("cx", "12"); c.setAttribute("cy", "12"); c.setAttribute("r", "3"); s.append(c);
    if (tercoret) jalur("M3 3l18 18");
    return s;
  }

  // ---- mata di kolom kata sandi ----
  function pasangMata(input) {
    if (input.dataset.mata || input.dataset.tanpaMata) return;
    input.dataset.mata = "1";
    const bungkus = document.createElement("span");
    bungkus.className = "kolom-sandi";
    input.replaceWith(bungkus);
    const tombol = document.createElement("button");
    tombol.type = "button"; tombol.className = "mata"; tombol.setAttribute("aria-pressed", "false");
    const atur = (lihat) => {
      input.type = lihat ? "text" : "password";
      tombol.setAttribute("aria-pressed", lihat ? "true" : "false");
      tombol.setAttribute("aria-label", lihat ? "Sembunyikan kata sandi" : "Tampilkan kata sandi");
      tombol.title = tombol.getAttribute("aria-label");
      tombol.textContent = ""; tombol.append(ikon(lihat));
    };
    atur(false);
    tombol.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); atur(input.type === "password"); input.focus({ preventScroll: true }); });
    bungkus.append(input, tombol);
    const sembunyikanLagi = () => { if (input.type === "text") atur(false); };         // sandi tidak tertinggal terlihat saat dialog ditutup
    const dlg = input.closest("dialog");
    if (dlg) dlg.addEventListener("close", sembunyikanLagi);
  }

  function pindai(akar) {
    if (akar.nodeType !== 1) return;
    if (akar.matches && akar.matches('input[type="password"]')) pasangMata(akar);
    for (const i of akar.querySelectorAll ? akar.querySelectorAll('input[type="password"]') : []) pasangMata(i);
  }
  pindai(document.body);
  new MutationObserver((daftar) => { for (const m of daftar) for (const n of m.addedNodes) pindai(n); }).observe(document.body, { childList: true, subtree: true });

  // ---- dialog tanya dan konfirmasi ----
  function buka({ judul, teks, label, tipe, tombol, bahaya, nilai, placeholder }) {
    return new Promise((selesai) => {
      const d = document.createElement("dialog");
      d.className = "dlg-minta"; d.setAttribute("aria-label", judul);
      const f = document.createElement("form");
      f.method = "dialog";
      const h = document.createElement("h2"); h.textContent = judul; f.append(h);
      if (teks) { const p = document.createElement("p"); p.textContent = teks; f.append(p); }
      let input = null;
      if (label) {
        const l = document.createElement("label"); l.textContent = label;
        input = document.createElement("input");
        input.type = tipe || "text"; input.value = nilai || ""; input.required = true; input.autocomplete = tipe === "password" ? "new-password" : "off";
        if (placeholder) input.placeholder = placeholder;
        l.append(input); f.append(l);
      }
      const baris = document.createElement("div"); baris.className = "baris";
      const batal = document.createElement("button"); batal.type = "button"; batal.textContent = "Batal";
      const ok = document.createElement("button"); ok.type = "submit"; ok.textContent = tombol || "Simpan";
      if (bahaya) ok.className = "bahaya";
      baris.append(ok, batal); f.append(baris); d.append(f); document.body.append(d);
      let hasil = null;
      batal.addEventListener("click", () => d.close());
      f.addEventListener("submit", () => { hasil = input ? input.value : true; });
      d.addEventListener("close", () => { d.remove(); selesai(hasil); });
      d.addEventListener("cancel", () => { hasil = null; });
      d.showModal();
      (input || batal).focus();
    });
  }

  window.SahabatUI = {
    /** Mengembalikan teks yang diisi, atau null bila dibatalkan. */
    minta: (opsi) => buka(opsi),
    /** Mengembalikan true bila dikonfirmasi. */
    konfirmasi: async (opsi) => (await buka(opsi)) === true,
    waktu(detik) {
      return detik ? new Date(detik * 1000).toLocaleString((window.SahabatI18n ? window.SahabatI18n.lokal() : "id-ID"), { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" }) : "-";
    },
    sejak(detik) {
      if (!detik) return "belum pernah";
      const s = Math.max(0, Date.now() / 1000 - detik);
      if (s < 60) return "baru saja";
      if (s < 3600) return Math.floor(s / 60) + " menit lalu";
      if (s < 86400) return Math.floor(s / 3600) + " jam lalu";
      return Math.floor(s / 86400) + " hari lalu";
    },
    node(tag, teks, kelas) {
      const e = document.createElement(tag);
      if (teks !== undefined) e.textContent = teks;
      if (kelas) e.className = kelas;
      return e;
    },
  };
})();
