"""LM Telekomunikasi — progress tiga Lead Measure bidang telekomunikasi per tahun.

Satu-satunya tempat aturan target & realisasinya; view (dan ekspor apa pun
nantinya) hanya memanggil ``hitung()``, supaya dua layar tidak bisa menyebut
angka berbeda untuk LM yang sama.

| LM | Target (penyebut) | Realisasi | Sumber |
|----|-------------------|-----------|--------|
| 1  | rectifier 48 V di GI | ≥ 1 pemeliharaan Preventive di tahun itu | app maintenance |
| 2  | GI yang punya rectifier 48 V (kecuali "tidak ditargetkan") | status Terpasang, tanggal ≤ akhir tahun | isian manual (``MonitoringBaterai``) |
| 3  | perangkat Radio & VoIP di GI | ≥ 1 pemeliharaan Preventive di tahun itu | app maintenance |

Populasi perangkat: belum dihapus, ``status_operasi='operasi'``, ``status_aset='UP2B'``
(aturan jumlah aset FASOP), dan lokasinya Gardu Induk (``adalah_gi``). Pemeliharaan
dibaca lewat ``Maintenance.objects`` — manager-nya sudah membuang yang di-soft-delete.
Pemeliharaan yang belum di-approve AM (status Open) tetap terhitung terlaksana,
tapi ditandai "belum TTD AM" di rinciannya.
"""
from collections import defaultdict
from datetime import date, datetime

from django.db.models import Q
from django.utils import timezone

from devices.models import ULTG, Device, SiteLocation
from maintenance.catu_daya import perangkat_catu_daya
from maintenance.models import Maintenance

from .models import MonitoringBaterai

AWALAN_GI = ('GI', 'GIS', 'GITET')
JENIS_RADIO_VOIP = ('Radio', 'VoIP')
JENIS_DCMON = 'DC-MON'
TANPA_ULTG = '(Tanpa ULTG)'
BULAN = ('Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des')

# Definisi ketiga LM — kartu, tab, dan ringkasan ULTG digambar dari sini.
LM = (
    {'kode': 'tel1', 'nomor': 1, 'judul': 'Pemeliharaan Preventive Rectifier 48 V di Gardu Induk',
     'sasaran': 'Minimal 1× setahun untuk setiap rectifier 48 V',
     'sumber': 'Pemeliharaan Preventive perangkat Catu Daya / Rectifier', 'satuan': 'rectifier',
     'ikon': 'bi-battery-charging', 'warna': '#0ea5e9'},
    {'kode': 'tel2', 'nomor': 2, 'judul': 'Pemasangan Online Monitoring Battery 48 V',
     'sasaran': 'Terpasang di setiap GI yang punya rectifier 48 V',
     'sumber': 'Isian manual per Gardu Induk', 'satuan': 'GI',
     'ikon': 'bi-activity', 'warna': '#f59e0b'},
    {'kode': 'tel3', 'nomor': 3, 'judul': 'Pemeliharaan Perangkat Radio / VoIP di Gardu Induk',
     'sasaran': 'Minimal 1× setahun untuk setiap perangkat Radio & VoIP',
     'sumber': 'Pemeliharaan Preventive perangkat Radio & VoIP', 'satuan': 'perangkat',
     'ikon': 'bi-broadcast-pin', 'warna': '#10b981'},
)


# ─────────────────────────────────────────────────────────────────────
# Populasi
# ─────────────────────────────────────────────────────────────────────
def kunci_lokasi(nama):
    """Nama lokasi dinormalkan — ``Device.lokasi`` adalah teks bebas yang harus cocok dengan
    ``SiteLocation.nama``/ULTG; beda huruf besar atau spasi ganda tidak boleh memisahkannya."""
    return ' '.join((nama or '').split()).upper()


def adalah_gi(lokasi):
    """Lokasi Gardu Induk: kata pertamanya GI / GIS / GITET. PLTx, PB, UP2B, GH, dan gudang bukan."""
    kata = kunci_lokasi(lokasi).split(' ', 1)[0]
    return kata in AWALAN_GI


def rectifier_48v(device):
    """Tegangan keluaran kosong dianggap 48 V — semua Catu Daya di FASOP adalah catu daya
    telekomunikasi 48 V, dan sepertiganya belum diisi spesifikasinya. Yang diisi selain 48
    (mis. 110 V) tidak ikut."""
    teks = str((device.spesifikasi or {}).get('tegangan_output') or '').strip()
    return not teks or '48' in teks


def _aset_dihitung(qs):
    return qs.filter(is_deleted=False, status_operasi='operasi', status_aset='UP2B')


def perangkat_rectifier():
    """Rectifier 48 V di GI. Memakai ``perangkat_catu_daya()`` milik dashboard Catu Daya, jadi
    kedua halaman sepakat perangkat mana yang disebut rectifier."""
    return [d for d in _aset_dihitung(perangkat_catu_daya()) if adalah_gi(d.lokasi) and rectifier_48v(d)]


def perangkat_radio_voip():
    q = Q()
    for jenis in JENIS_RADIO_VOIP:
        q |= Q(jenis__name__iexact=jenis)
    qs = _aset_dihitung(Device.objects.filter(q)).select_related('jenis').order_by('lokasi', 'nama')
    return [d for d in qs if adalah_gi(d.lokasi)]


def gi_target_baterai(rectifier=None):
    """Nama GI (``Device.lokasi``) yang punya rectifier 48 V — calon target LM 2."""
    hasil = {}
    for d in (perangkat_rectifier() if rectifier is None else rectifier):
        hasil.setdefault(kunci_lokasi(d.lokasi), d.lokasi.strip())
    return hasil


def peta_ultg():
    """{kunci nama lokasi: ULTG}. Satu GI di dua ULTG (salah isi) masuk ULTG pertama menurut abjad."""
    peta = {}
    for u in ULTG.objects.prefetch_related('lokasi').order_by('nama'):
        for lokasi in u.lokasi.all():
            peta.setdefault(kunci_lokasi(lokasi.nama), u)
    return peta


def rentang_tahun(tahun):
    tz = timezone.get_current_timezone()
    return timezone.make_aware(datetime(tahun, 1, 1), tz), timezone.make_aware(datetime(tahun + 1, 1, 1), tz)


def pemeliharaan_preventive(devices, tahun):
    """{device_id: [Maintenance, ...]} pemeliharaan Preventive di tahun itu, terlama → terbaru.

    Satu query untuk semua perangkat. Rentang memakai ``date__gte``/``date__lt`` (bukan
    ``date__year``) supaya batas tahunnya mengikuti zona waktu lokal, bukan UTC."""
    awal, akhir = rentang_tahun(tahun)
    peta = defaultdict(list)
    qs = (Maintenance.objects
          .filter(device_id__in=[d.pk for d in devices], maintenance_type='Preventive',
                  date__gte=awal, date__lt=akhir)
          .only('pk', 'device_id', 'date', 'status')
          .order_by('date', 'pk'))
    for m in qs:
        peta[m.device_id].append(m)
    return peta


# ─────────────────────────────────────────────────────────────────────
# Baris rincian
# ─────────────────────────────────────────────────────────────────────
def _nama_ultg(ultg):
    return ultg.nama if ultg else TANPA_ULTG


def _baris_pemeliharaan(devices, tahun, ultg_peta):
    pm = pemeliharaan_preventive(devices, tahun)
    baris = []
    for d in devices:
        daftar = pm.get(d.pk, [])
        terakhir = daftar[-1] if daftar else None
        ultg = ultg_peta.get(kunci_lokasi(d.lokasi))
        baris.append({
            'lokasi': d.lokasi.strip(),
            'ultg': ultg,
            'ultg_nama': _nama_ultg(ultg),
            'device': d,
            'jenis': d.jenis.name if d.jenis else '',
            'jumlah_pm': len(daftar),
            'terakhir': terakhir,
            'selesai': bool(daftar),
            # Tanggal yang membuat baris ini terhitung selesai: pemeliharaan PERTAMA di tahun itu.
            'selesai_pada': timezone.localtime(daftar[0].date).date() if daftar else None,
            'belum_ttd': bool(daftar) and not any(m.status == 'Done' for m in daftar),
        })
    return baris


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
            'ultg_nama': _nama_ultg(ultg),
            'catatan': m,
            'status': status,
            'status_label': dict(MonitoringBaterai.STATUS_CHOICES)[status],
            'dihitung': status != MonitoringBaterai.TIDAK_TARGET,
            'selesai': terpasang,
            'selesai_pada': m.tanggal_pasang if terpasang else None,
            'jumlah_rectifier': rect_per_gi[kunci],
            'ada_dcmon': kunci in dcmon,
        })
    return baris


# ─────────────────────────────────────────────────────────────────────
# Progress
# ─────────────────────────────────────────────────────────────────────
def _persen(realisasi, target):
    return round(realisasi * 100 / target, 1) if target else None


def _kumulatif(baris, tahun, hari_ini):
    """% kumulatif tiap akhir bulan. Baris yang selesai sebelum tahun itu (pemasangan lama)
    terhitung sejak Januari; bulan yang belum datang = None (tidak digambar)."""
    target = [b for b in baris if b.get('dihitung', True)]
    hasil = []
    for bulan in range(1, 13):
        if (tahun, bulan) > (hari_ini.year, hari_ini.month):
            hasil.append(None)
            continue
        n = sum(1 for b in target if b['selesai'] and (b['selesai_pada'].year < tahun
                                                        or b['selesai_pada'].month <= bulan))
        hasil.append(_persen(n, len(target)))
    return hasil


def _ringkas(baris):
    target = [b for b in baris if b.get('dihitung', True)]
    realisasi = sum(1 for b in target if b['selesai'])
    return {'target': len(target), 'realisasi': realisasi, 'sisa': len(target) - realisasi,
            'persen': _persen(realisasi, len(target))}


def hitung(tahun, ultg=None, hari_ini=None):
    """Progress ketiga LM untuk ``tahun``; ``ultg`` (objek ULTG) menyaring kartu, grafik, dan
    rincian — ringkasan per ULTG selalu memuat semua ULTG."""
    hari_ini = hari_ini or timezone.localdate()
    ultg_peta = peta_ultg()
    rectifier = perangkat_rectifier()
    semua = {
        'tel1': _baris_pemeliharaan(rectifier, tahun, ultg_peta),
        'tel2': _baris_baterai(rectifier, tahun, ultg_peta),
        'tel3': _baris_pemeliharaan(perangkat_radio_voip(), tahun, ultg_peta),
    }

    # Ringkasan per ULTG (tanpa saringan).
    nama_ultg = sorted({b['ultg_nama'] for daftar in semua.values() for b in daftar},
                       key=lambda n: (n == TANPA_ULTG, n))
    objek_ultg = {u.nama: u for u in ultg_peta.values()}
    per_ultg = []
    for nama in nama_ultg:
        sel = [{**_ringkas([b for b in semua[lm['kode']] if b['ultg_nama'] == nama]), 'warna': lm['warna']}
               for lm in LM]
        per_ultg.append({'nama': nama, 'ultg': objek_ultg.get(nama), 'lm': sel})

    lm_hasil = []
    for lm in LM:
        baris = semua[lm['kode']]
        if ultg is not None:
            baris = [b for b in baris if b['ultg'] and b['ultg'].pk == ultg.pk]
        hasil = {**lm, **_ringkas(baris), 'baris': baris, 'kumulatif': _kumulatif(baris, tahun, hari_ini)}
        if lm['kode'] == 'tel3':
            hasil['per_jenis'] = [{'jenis': j, **_ringkas([b for b in baris if b['jenis'].lower() == j.lower()])}
                                  for j in JENIS_RADIO_VOIP]
        if lm['kode'] == 'tel2':
            hasil['tidak_target'] = sum(1 for b in baris if not b['dihitung'])
        lm_hasil.append(hasil)

    persen = [h['persen'] for h in lm_hasil if h['persen'] is not None]
    return {
        'tahun': tahun,
        'lm': lm_hasil,
        'rata': round(sum(persen) / len(persen), 1) if persen else None,
        'per_ultg': per_ultg,
        'bulan': BULAN,
        # Target linier: 100 % di akhir Desember — garis pembanding di grafik.
        'linier': [round(b * 100 / 12, 1) for b in range(1, 13)],
    }
