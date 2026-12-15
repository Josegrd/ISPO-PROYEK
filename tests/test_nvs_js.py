"""Encoder NVS di browser (cloud/web/nvs.js) harus identik byte demi byte dengan generator resmi ESP-IDF (esp_idf_nvs_partition_gen)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

AKAR = Path(__file__).resolve().parent.parent
FIXTURE = AKAR / "tests" / "fixtures" / "nvs"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js tidak terpasang")


def node(skrip: str) -> str:
    hasil = subprocess.run(["node", "--input-type=module", "-e", skrip], capture_output=True, text=True, timeout=30)
    assert hasil.returncode == 0, hasil.stderr
    return hasil.stdout.strip()


@pytest.mark.parametrize("nama", ["dasar", "panjang", "pendek", "terbuka"])
def test_identik_dengan_keluaran_generator_resmi(nama):
    masukan = json.loads((FIXTURE / f"{nama}.json").read_text())
    acuan = (FIXTURE / f"{nama}.bin").read_bytes()
    heks = node(f"""import {{ buatNvs }} from '{AKAR}/cloud/web/nvs.js';
      process.stdout.write(Buffer.from(buatNvs({json.dumps(masukan)})).toString('hex'));""")
    assert bytes.fromhex(heks) == acuan


@pytest.mark.parametrize("buruk", [{"ssid": ""}, {"ssid": "x" * 33}, {"password": "pendek"}, {"password": "x" * 64}, {"target_ip": "1.2.3"}, {"target_ip": "1.2.3.999"},
                                   {"target_ip": "a.b.c.d"}, {"target_port": 80}, {"target_port": 70000}, {"target_port": 5005.5}, {"node_id": -1}, {"node_id": 256}])
def test_masukan_tidak_sah_ditolak_sebelum_menulis_apa_pun(buruk):
    dasar = json.loads((FIXTURE / "dasar.json").read_text())
    keluaran = node(f"""import {{ buatNvs }} from '{AKAR}/cloud/web/nvs.js';
      try {{ buatNvs({json.dumps({**dasar, **buruk})}); process.stdout.write('DITERIMA'); }} catch (e) {{ process.stdout.write('DITOLAK ' + e.message); }}""")
    assert keluaran.startswith("DITOLAK"), keluaran


def test_crc32_sama_dengan_zlib():
    import zlib
    data = b"csi_cfg\x00" * 7
    assert node(f"import {{ crc32 }} from '{AKAR}/cloud/web/nvs.js'; process.stdout.write(String(crc32(Buffer.from('{data.hex()}','hex'))));") == str(zlib.crc32(data, 0xFFFFFFFF))
