"""LM Telekomunikasi — tiga Lead Measure bidang telekomunikasi.

Modul ini hanya menyebut LM-nya dan populasinya; cara menghitung realisasi pemeliharaan
(termasuk form offline), status TTD, dan persen ada di ``umum.py``, dan perakitan
progress (target manual, grafik, per ULTG) di ``progress.py``.

| LM | Target (penyebut) | Realisasi | Sumber |
|----|-------------------|-----------|--------|
| 1  | REC48 — rectifier 48 V di GI | pemeliharaan Preventive | maintenance + form offline |
| 2  | DCMON — GI yang punya rectifier 48 V (kecuali "tidak ditargetkan") | status Terpasang, tanggal ≤ akhir tahun | isian manual (``MonitoringBaterai``) |
| 3  | VOICE — Radio & VoIP di GI | pemeliharaan Preventive | maintenance + form offline |

Kolom "populasi" adalah target bawaan; target resmi per tahun diisi di halaman Target.

Populasi perangkat: ``umum.aset_dihitung`` (belum dihapus, masuk HAR rutin, aset UP2B) dan
lokasinya Gardu Induk (``umum.adalah_gi``).
"""
from collections import defaultdict
from datetime import date

from devices.models import Device, SiteLocation
from maintenance.catu_daya import perangkat_catu_daya

from .models import MonitoringBaterai
from .umum import adalah_gi, aset_dihitung, baris_pemeliharaan, kunci_lokasi, nama_ultg, perangkat_jenis

KODE = 'tel'
NAMA = 'Telekomunikasi'
JENIS_RADIO_VOIP = ('Radio', 'VoIP')
JENIS_DCMON = 'DC-MON'

# Definisi ketiga LM — kartu dashboard, tab halaman data, dan ringkasan ULTG digambar dari sini.
LM = (
    {'kode': 'tel1', 'nomor': 1, 'singkat': 'REC48',
     'judul': 'Pemeliharaan Preventive Rectifier 48 V di Gardu Induk',
     'sasaran': 'Minimal 1× setahun untuk setiap rectifier 48 V',
     'sumber': 'Pemeliharaan Preventive perangkat Catu Daya / Rectifier (termasuk form offline)',
     'satuan': 'rectifier', 'ikon': 'bi-battery-charging', 'warna': '#0ea5e9', 'jenis_data': 'pemeliharaan'},
    {'kode': 'tel2', 'nomor': 2, 'singkat': 'DCMON', 'judul': 'Pemasangan Online Monitoring Battery 48 V',
     'sasaran': 'Terpasang di setiap GI yang punya rectifier 48 V',
     'sumber': 'Isian manual per Gardu Induk', 'satuan': 'GI',
     'ikon': 'bi-activity', 'warna': '#f59e0b', 'jenis_data': 'baterai'},
    {'kode': 'tel3', 'nomor': 3, 'singkat': 'VOICE', 'judul': 'Pemeliharaan Perangkat Radio / VoIP di Gardu Induk',
     'sasaran': 'Minimal 1× setahun untuk setiap perangkat Radio & VoIP',
     'sumber': 'Pemeliharaan Preventive perangkat Radio & VoIP (termasuk form offline)',
     'satuan': 'perangkat', 'ikon': 'bi-broadcast-pin', 'warna': '#10b981', 'jenis_data': 'pemeliharaan',
     'per_jenis': (('Radio', 'Radio'), ('VoIP', 'VoIP'))},
)


# ─────────────────────────────────────────────────────────────────────
# Populasi
# ─────────────────────────────────────────────────────────────────────
def rectifier_48v(device):
    """Tegangan keluaran kosong dianggap 48 V — semua Catu Daya di FASOP adalah catu daya
    telekomunikasi 48 V, dan sepertiganya belum diisi spesifikasinya. Yang diisi selain 48
    (mis. 110 V) tidak ikut."""
    teks = str((device.spesifikasi or {}).get('tegangan_output') or '').strip()
    return not teks or '48' in teks


def perangkat_rectifier():
    """Rectifier 48 V di GI. Memakai ``perangkat_catu_daya()`` milik dashboard Catu Daya, jadi
    kedua halaman sepakat perangkat mana yang disebut rectifier."""
    return [d for d in aset_dihitung(perangkat_catu_daya()) if adalah_gi(d.lokasi) and rectifier_48v(d)]


def perangkat_radio_voip():
    return perangkat_jenis(JENIS_RADIO_VOIP, hanya_gi=True)


def gi_target_baterai(rectifier=None):
    """Nama GI (``Device.lokasi``) yang punya rectifier 48 V — calon target LM 2."""
    hasil = {}
    for d in (perangkat_rectifier() if rectifier is None else rectifier):
        hasil.setdefault(kunci_lokasi(d.lokasi), d.lokasi.strip())
    return hasil


# ─────────────────────────────────────────────────────────────────────
# Baris LM 2 (isian manual)
# ─────────────────────────────────────────────────────────────────────
def _baris_baterai(rectifier, tahun, ultg_peta):
    gi = gi_target_baterai(rectifier)
    rect_per_gi = defaultdict(int)
    for d in rectifier:
        rect_per_gi[kunci_lokasi(d.lokasi)] += 1
    lokasi = {kunci_lokasi(s.nama): s for s in SiteLocation.objects.all()}
    catatan = {m.lokasi_id: m for m in MonitoringBaterai.objects.select_related('updated_by__profile')}
    dcmon = {kunci_lokasi(n) for n in Device.objects.filter(is_deleted=False, jenis__name__iexact=JENIS_DCMON)
             .values_list('lokasi', flat=True)}
    akhir_tahun = date(tahun, 12, 31)
    baris = []
    for kunci, nama in sorted(gi.items()):
        site = lokasi.get(kunci)
        m = catatan.get(site.pk) if site else None
        status = m.status if m else MonitoringBaterai.BELUM
        terpasang = (status == MonitoringBaterai.TERPASANG and m.tanggal_pasang is not None
                     and m.tanggal_pasang <= akhir_tahun)
        ultg = ultg_peta.get(kunci)
        baris.append({
            'lokasi': nama,
            'site': site,
            'ultg': ultg,
            'ultg_nama': nama_ultg(ultg),
            'catatan': m,
            'status': status,
            'status_label': dict(MonitoringBaterai.STATUS_CHOICES)[status],
            'dihitung': status != MonitoringBaterai.TIDAK_TARGET,
            'selesai': terpasang,
            'selesai_pada': m.tanggal_pasang if terpasang else None,
            'tanggal_realisasi': [m.tanggal_pasang] if terpasang else [],
            'jumlah': 1 if terpasang else 0,
            'jumlah_rectifier': rect_per_gi[kunci],
            'ada_dcmon': kunci in dcmon,
        })
    return baris


def baris_semua(tahun, ultg_peta):
    """{kode LM: [baris]} untuk ketiga LM. Rectifier dihitung sekali, dipakai LM 1 dan 2."""
    rectifier = perangkat_rectifier()
    return {
        'tel1': baris_pemeliharaan(rectifier, tahun, ultg_peta),
        'tel2': _baris_baterai(rectifier, tahun, ultg_peta),
        'tel3': baris_pemeliharaan(perangkat_radio_voip(), tahun, ultg_peta),
    }
