"""LM Prosis — tiga Lead Measure bidang proteksi & sistem.

Sama seperti ``telekomunikasi.py``: modul ini hanya menyebut LM-nya dan populasinya.
Realisasi pemeliharaan (termasuk form offline) dan status TTD dihitung ``umum.py``.

| LM | Target (penyebut) | Realisasi | Sumber |
|----|-------------------|-----------|--------|
| 1  | SO DSMT — Rele Defense Scheme (kecuali ADS), UFLS, Master Trip | pemeliharaan Preventive | maintenance + form offline |
| 2  | SCAN KIT — scan setting proteksi pembangkit vs Grid Code (target manual saja) | jumlah unit di-scan | isian ``ScanKit`` |
| 3  | SO DFR — DFR & PMU | pemeliharaan Preventive | maintenance + form offline |

Nama SO DSMT / SCAN KIT / SO DFR mengikuti monitoring LM UIP3BSUL (Excel). Di sana rele
ADS dicatat di kolom tersendiri dan tidak ikut realisasi maupun target "SO DSMT", jadi
di sini ADS juga dikeluarkan dari populasi LM 1 (``KECUALI_AWALAN``) — dikenali dari kata
pertama nama perangkatnya, karena ``scheme_type`` di spesifikasi hampir semuanya kosong.

Berbeda dengan LM Telekomunikasi, populasinya TIDAK dibatasi Gardu Induk: rele defense
scheme juga terpasang di pembangkit (PLTU/PLTD/PLTA), dan sasarannya "peralatan yang
beroperasi", bukan "di GI". Aturan aset tetap ``umum.aset_dihitung`` (masuk HAR rutin, aset UP2B).

LM 2 tidak punya sumber lain di FASOP, jadi kegiatannya diisi manual per kunjungan
(``models.ScanKit``) dengan bentuk baris Excel monitoring: lokasi, jumlah unit, tanggal,
ketidaksesuaian, tindak lanjut, pelaksana, plus TTD AM. Ia tidak punya populasi — target
hanya dari halaman Target; tanpa target persennya kosong dan tidak ikut rata-rata.
"""
from datetime import date

from .models import ScanKit
from .umum import baris_pemeliharaan, kunci_lokasi, nama_ultg, perangkat_jenis

KODE = 'pro'
NAMA = 'Prosis'
JENIS_RELE = ('RELE DEFENSE SCHEME', 'UFLS', 'MASTER TRIP')
# Rele DS yang kata pertama namanya salah satu ini tidak termasuk LM 1 (lihat docstring).
KECUALI_AWALAN = ('ADS',)
# PMU belum punya jenis di Peralatan; begitu didaftarkan dengan nama ini, langsung terhitung.
JENIS_DFR_PMU = ('DFR', 'PMU')

LM = (
    {'kode': 'pro1', 'nomor': 1, 'singkat': 'SO DSMT',
     'judul': 'Pelaksanaan Scanning Online Peralatan Rele & Master Trip',
     'sasaran': 'Scanning online rele defense scheme (kecuali ADS), UFLS, dan master trip yang operasi',
     'sumber': 'Pemeliharaan Preventive Rele Defense Scheme, UFLS, Master Trip (termasuk form offline)',
     'satuan': 'peralatan', 'ikon': 'bi-shield-check', 'warna': '#8b5cf6', 'jenis_data': 'pemeliharaan',
     'per_jenis': (('RELE DEFENSE SCHEME', 'Rele DS'), ('UFLS', 'UFLS'), ('MASTER TRIP', 'Master Trip'))},
    {'kode': 'pro2', 'nomor': 2, 'singkat': 'SCAN KIT',
     'judul': 'Scanning Kesesuaian Setting Proteksi Sistem terhadap Grid Code',
     'sasaran': 'Setting proteksi pembangkit diperiksa kesesuaiannya terhadap Grid Code',
     'sumber': 'Isian kegiatan scanning per kunjungan (menu ini)', 'satuan': 'unit',
     'ikon': 'bi-sliders', 'warna': '#ef4444', 'jenis_data': 'isian'},
    {'kode': 'pro3', 'nomor': 3, 'singkat': 'SO DFR',
     'judul': 'Pelaksanaan Scanning Online Perangkat DFR / PMU yang Beroperasi',
     'sasaran': 'Scanning online DFR & PMU yang operasi',
     'sumber': 'Pemeliharaan Preventive perangkat DFR & PMU (termasuk form offline)',
     'satuan': 'perangkat', 'ikon': 'bi-graph-up-arrow', 'warna': '#14b8a6', 'jenis_data': 'pemeliharaan',
     'per_jenis': (('DFR', 'DFR'), ('PMU', 'PMU'))},
)


def dikecualikan(device):
    kata = (device.nama or '').split(None, 1)
    return bool(kata) and kata[0].upper() in KECUALI_AWALAN


def perangkat_rele():
    return [d for d in perangkat_jenis(JENIS_RELE) if not dikecualikan(d)]


def perangkat_dfr_pmu():
    return perangkat_jenis(JENIS_DFR_PMU)


# Kata pertama lokasi yang dikelompokkan sebagai pembangkit di pilihan lokasi SCAN KIT.
AWALAN_PEMBANGKIT = ('PLT', 'BMPP')


def adalah_pembangkit(nama):
    kata = kunci_lokasi(nama).split(' ', 1)[0]
    return kata.startswith(AWALAN_PEMBANGKIT)


def baris_scan_kit(tahun, ultg_peta):
    """Satu baris per kegiatan SCAN KIT di tahun itu (terlama → terbaru)."""
    qs = (ScanKit.objects
          .filter(is_deleted=False, tanggal__gte=date(tahun, 1, 1), tanggal__lt=date(tahun + 1, 1, 1))
          .select_related('lokasi')
          .order_by('tanggal', 'pk'))
    baris = []
    for s in qs:
        ultg = ultg_peta.get(kunci_lokasi(s.lokasi.nama))
        n = s.jumlah
        baris.append({
            'lokasi': s.lokasi.nama, 'ultg': ultg, 'ultg_nama': nama_ultg(ultg), 'jenis': '',
            'scan': s, 'selesai': True, 'jumlah': n,
            # Satu tanggal per unit — realisasi per bulan menjumlah unit, bukan kegiatan.
            'tanggal_realisasi': [s.tanggal] * n,
            'jumlah_ttd': n if s.sudah_ttd else 0,
            'jumlah_belum_ttd': 0 if s.sudah_ttd else n,
            'jumlah_offline': 0,
            'temuan': s.ada_temuan,
        })
    return baris


def baris_semua(tahun, ultg_peta):
    """{kode LM: [baris]}; LM tanpa sumber data = None."""
    return {
        'pro1': baris_pemeliharaan(perangkat_rele(), tahun, ultg_peta),
        'pro2': baris_scan_kit(tahun, ultg_peta),
        'pro3': baris_pemeliharaan(perangkat_dfr_pmu(), tahun, ultg_peta),
    }
