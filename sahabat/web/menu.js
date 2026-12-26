// Menu samping layar kamera (bersama aplikasi lokal dan situs cloud): tombol-tombol yang jarang dipakai (zona, pengaturan, pengguna, akun, keluar) disimpan di sini supaya baris atas
// tidak penuh dan tidak perlu digeser. Dibuka dengan tombol Menu (hamburger). Petunjuk berdenyut + gelembung penjelasan muncul beberapa kali
// pertama supaya pengguna baru tahu menunya ada. Semua tombol di dalam menu tetap tombol yang sama (id yang sama), jadi fungsinya tidak berubah.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const KUNCI = "sahabat_petunjuk_menu", MAKS_TAMPIL = 3;
  const tombol = $("btn-menu"), menu = $("menu-samping"), scrim = $("menu-scrim"), petunjuk = $("petunjuk-menu");
  let buka = false, pewaktu = 0;

  const baca = () => { try { return Number(localStorage.getItem(KUNCI)) || 0; } catch (e) { return 0; } };
  const simpan = (n) => { try { localStorage.setItem(KUNCI, String(n)); } catch (e) { /* tanpa penyimpanan */ } };

  function tutupPetunjuk(selesai) {
    clearTimeout(pewaktu);
    petunjuk.hidden = true; tombol.classList.remove("berdenyut");
    if (selesai) simpan(MAKS_TAMPIL);                                  // sudah paham: tidak ditampilkan lagi
  }

  function tampilkanPetunjuk() {
    if (baca() >= MAKS_TAMPIL || !petunjuk.hidden) return;
    simpan(baca() + 1);
    petunjuk.hidden = false; tombol.classList.add("berdenyut");
    pewaktu = setTimeout(() => tutupPetunjuk(false), 14000);
  }

  function atur(nilai, fokus = true) {
    buka = nilai;
    menu.dataset.buka = nilai ? "1" : "0";
    menu.inert = !nilai;                                               // tertutup: tidak bisa difokus atau dibaca pembaca layar
    scrim.hidden = !nilai;
    tombol.setAttribute("aria-expanded", nilai ? "true" : "false");
    if (nilai) { tutupPetunjuk(true); if (fokus) setTimeout(() => $("menu-tutup").focus({ preventScroll: true }), 60); }
    else if (fokus) tombol.focus({ preventScroll: true });
  }

  tombol.addEventListener("click", () => atur(!buka));
  $("menu-tutup").addEventListener("click", () => atur(false));
  const bantuanCloud = $("btn-bantuan");                                                              // di cloud; di aplikasi lokal tombolnya #bantuan (app.js)
  if (bantuanCloud) bantuanCloud.addEventListener("click", () => window.open("/bantuan/", "_blank", "noopener"));
  scrim.addEventListener("click", () => atur(false));
  $("petunjuk-tutup").addEventListener("click", () => tutupPetunjuk(true));
  petunjuk.addEventListener("click", (e) => { if (e.target === petunjuk || e.target.tagName === "B" || e.target.tagName === "SPAN") atur(true); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && buka) { e.preventDefault(); atur(false); } });
  // klik tombol aksi di dalam menu (bukan pemilih bahasa): menu menutup sesudah aksinya berjalan
  menu.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b && b.id !== "menu-tutup" && !b.closest(".bhs")) setTimeout(() => atur(false, false), 0);
  });
  // geser ke kanan di menu = tutup (layar sentuh)
  let awalX = null;
  menu.addEventListener("touchstart", (e) => { awalX = e.touches[0].clientX; }, { passive: true });
  menu.addEventListener("touchend", (e) => { if (awalX !== null && e.changedTouches[0].clientX - awalX > 70) atur(false); awalX = null; }, { passive: true });

  atur(false, false);
  // aplikasi lokal tidak punya layar masuk: petunjuk muncul sesaat setelah tombol Mulai ditekan
  if (!document.body.hasAttribute("data-layar") && $("start")) $("start").addEventListener("click", () => setTimeout(tampilkanPetunjuk, 900));
  // petunjuk muncul sesaat setelah layar kamera tampil (bukan di layar masuk atau sambutan)
  new MutationObserver(() => {
    if (document.body.dataset.layar === "utama") setTimeout(tampilkanPetunjuk, 900);
    else { atur(false, false); tutupPetunjuk(false); }
  }).observe(document.body, { attributes: true, attributeFilter: ["data-layar"] });
})();
