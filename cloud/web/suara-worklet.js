// Berjalan di thread audio browser: mengecilkan suara mikrofon ke 16 kHz mono, lalu mengirim potongan 0,1 detik (1600 sampel int16)
// ke halaman. Pengecilan memakai rata-rata sampel (cukup untuk pengenal ucapan). Tidak menyimpan apa pun.
class Pcm16 extends AudioWorkletProcessor {
  constructor(opsi) {
    super();
    const target = (opsi.processorOptions && opsi.processorOptions.target) || 16000;
    this.rasio = sampleRate / target;      // sampleRate: global di lingkup worklet (mis. 48000 atau 44100)
    this.pos = 0; this.jumlah = 0; this.isi = 0; this.n = 0;
    this.blok = new Int16Array(1600);
  }

  process(masukan) {
    const kanal = masukan[0] && masukan[0][0];
    if (!kanal) return true;
    for (let i = 0; i < kanal.length; i++) {
      this.jumlah += kanal[i]; this.isi += 1; this.pos += 1;
      if (this.pos >= this.rasio) {
        this.pos -= this.rasio;
        const v = Math.max(-1, Math.min(1, this.jumlah / this.isi));
        this.jumlah = 0; this.isi = 0;
        this.blok[this.n] = v < 0 ? v * 32768 : v * 32767;
        this.n += 1;
        if (this.n === this.blok.length) {
          let jml = 0;
          for (let k = 0; k < this.blok.length; k++) { const x = this.blok[k] / 32768; jml += x * x; }
          this.port.postMessage({ pcm: this.blok.buffer.slice(0), rms: Math.sqrt(jml / this.blok.length) });
          this.n = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("pcm16", Pcm16);
