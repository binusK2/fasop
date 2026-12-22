"""Aturan bersama semua Lead Measure: populasi, realisasi pemeliharaan, dan progress.

Modul per bidang (``telekomunikasi.py``, ``prosis.py``) hanya menyebut LM-nya dan
perangkat mana yang jadi populasinya; cara menghitung "sudah dipelihara", status TTD,
dan persennya hidup di sini supaya semua bidang sepakat.

Realisasi pemeliharaan = pemeliharaan **Preventive** di tahun itu, dari dua jalur:

| Jalur | Dibaca dari | TTD AM |
|---|---|---|
| Pemeliharaan FASOP | ``Maintenance.objects`` (yang di-soft-delete sudah terbuang) | ``status == 'Done'`` |
| Form offline divalidasi | ``Maintenance`` yang dibuat saat validasi (``form_offline``) | selalu sudah (dibuat ``Done``) |
| Form offline menunggu | ``FormOffline`` berstatus menunggu | belum — menunggu validasi AM |

Form offline yang sudah divalidasi TIDAK dibaca lagi dari ``FormOffline`` karena ia sudah
punya baris ``Maintenance`` sendiri — kalau dibaca dua-duanya, satu pemeliharaan terhitung
dua kali. Form yang ditolak tidak dihitung.

**Realisasi = jumlah PEKERJAAN, bukan jumlah perangkat** — cara hitung monitoring LM
UIP3BSUL (Excel "Monitoring LM"): tiap pemeliharaan satu unit terhitung satu, perangkat
yang dipelihara dua kali terhitung dua, dan % realisasi boleh lewat 100 %. Berapa perangkat
yang sudah tersentuh minimal sekali disebut **cakupan** (unik / populasi) dan ditampilkan
terpisah. Target per LM per tahun diisi manual (``TargetLeadMeasure``); tanpa itu target =
jumlah populasi.
"""
from collections import defaultdict
from datetime import datetime

from django.db.models import Q
from django.utils import timezone

from devices.status_operasi import masuk_har

from devices.models import ULTG, Device
from maintenance.models import FormOffline, Maintenance

AWALAN_GI = ('GI', 'GIS', 'GITET')
TANPA_ULTG = '(Tanpa ULTG)'
BULAN = ('Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des')

SUMBER_FASOP, SUMBER_OFFLINE = 'fasop', 'offline'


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


def aset_dihitung(qs):
    """Aset yang masuk HAR rutin (Operasi & Standby ON, tidak dibongkar), belum dihapus, milik UP2B."""
    return masuk_har(qs).filter(is_deleted=False, status_aset='UP2B')


def perangkat_jenis(jenis, hanya_gi=False):
    """Perangkat yang jenisnya salah satu nama di ``jenis`` (tanpa beda huruf besar/kecil).

    Jenis yang belum ada di Peralatan (mis. PMU) tidak error — populasinya nol dan langsung
    ikut terhitung begitu jenisnya didaftarkan."""
    q = Q()
    for nama in jenis:
        q |= Q(jenis__name__iexact=nama)
    qs = aset_dihitung(Device.objects.filter(q)).select_related('jenis').order_by('lokasi', 'nama')
    return [d for d in qs if adalah_gi(d.lokasi)] if hanya_gi else list(qs)


def nama_jenis(device):
    return device.jenis.name if device.jenis else ''


def peta_ultg():
    """{kunci nama lokasi: ULTG}. Satu lokasi di dua ULTG (salah isi) masuk ULTG pertama menurut abjad."""
    peta = {}
    for u in ULTG.objects.prefetch_related('lokasi').order_by('nama'):
        for lokasi in u.lokasi.all():
            peta.setdefault(kunci_lokasi(lokasi.nama), u)
    return peta


def nama_ultg(ultg):
    return ultg.nama if ultg else TANPA_ULTG


# ─────────────────────────────────────────────────────────────────────
# Realisasi pemeliharaan (FASOP + form offline)
# ─────────────────────────────────────────────────────────────────────
def rentang_tahun(tahun):
    tz = timezone.get_current_timezone()
    return timezone.make_aware(datetime(tahun, 1, 1), tz), timezone.make_aware(datetime(tahun + 1, 1, 1), tz)


def realisasi_pemeliharaan(devices, tahun):
    """{device_id: [catatan, ...]} pemeliharaan Preventive di tahun itu, terlama → terbaru.

    Tiap catatan dict: ``tanggal`` (aware), ``sumber`` (fasop/offline), ``ttd`` (sudah di-TTD
    AM), ``maintenance`` (bisa None untuk form offline yang masih menunggu), ``form_offline``.

    Dua query untuk semua perangkat, berapa pun jumlahnya. Rentang memakai ``__gte``/``__lt``
    (bukan ``__year``) supaya batas tahunnya mengikuti zona waktu lokal, bukan UTC."""
    awal, akhir = rentang_tahun(tahun)
    ids = [d.pk for d in devices]
    peta = defaultdict(list)
    pm = (Maintenance.objects
          .filter(device_id__in=ids, maintenance_type='Preventive', date__gte=awal, date__lt=akhir)
          .select_related('form_offline')
          .order_by('date', 'pk'))
    for m in pm:
        fo = getattr(m, 'form_offline', None)
        peta[m.device_id].append({
            'tanggal': m.date, 'sumber': SUMBER_OFFLINE if fo else SUMBER_FASOP,
            'ttd': m.status == 'Done', 'maintenance': m, 'form_offline': fo,
        })
    menunggu = (FormOffline.objects
                .filter(device_id__in=ids, status=FormOffline.STATUS_MENUNGGU,
                        tanggal__gte=awal, tanggal__lt=akhir)
                .order_by('tanggal', 'pk'))
    for fo in menunggu:
        peta[fo.device_id].append({
            'tanggal': fo.tanggal, 'sumber': SUMBER_OFFLINE, 'ttd': False,
            'maintenance': None, 'form_offline': fo,
        })
    for daftar in peta.values():
        daftar.sort(key=lambda c: c['tanggal'])
    return peta


def baris_pemeliharaan(devices, tahun, ultg_peta):
    """Satu baris per perangkat populasi, berisi semua pekerjaan Preventive-nya di tahun itu."""
    realisasi = realisasi_pemeliharaan(devices, tahun)
    baris = []
    for d in devices:
        catatan = realisasi.get(d.pk, [])
        ultg = ultg_peta.get(kunci_lokasi(d.lokasi))
        ttd = sum(1 for c in catatan if c['ttd'])
        baris.append({
            'lokasi': (d.lokasi or '').strip(),
            'ultg': ultg,
            'ultg_nama': nama_ultg(ultg),
            'device': d,
            'jenis': nama_jenis(d),
            'catatan': catatan,
            'terakhir': catatan[-1] if catatan else None,
            'selesai': bool(catatan),
            # Satu tanggal per pekerjaan — dasar realisasi per bulan dan kumulatif.
            'tanggal_realisasi': [timezone.localtime(c['tanggal']).date() for c in catatan],
            'jumlah': len(catatan),
            'jumlah_ttd': ttd,
            'jumlah_belum_ttd': len(catatan) - ttd,
            'jumlah_offline': sum(1 for c in catatan if c['sumber'] == SUMBER_OFFLINE),
        })
    return baris


# ─────────────────────────────────────────────────────────────────────
# Progress
# ─────────────────────────────────────────────────────────────────────
def persen(realisasi, target):
    """% realisasi terhadap target. TIDAK dibatasi 100 — melampaui target ditulis apa adanya
    (sama dengan monitoring LM UIP3BSUL); lebar bar yang dibatasi (``persen_bar``)."""
    if not target:
        return None
    return round(realisasi * 100 / target, 1)


def _populasi(baris):
    """Baris yang ``dihitung=False`` (mis. GI "tidak ditargetkan") tidak ikut populasi."""
    return [b for b in baris if b.get('dihitung', True)]


def ringkas(baris, target=None):
    """Target, realisasi (pekerjaan), cakupan (perangkat unik), dan pecahan TTD-nya.

    ``target`` = target manual (``TargetLeadMeasure``); kosong = jumlah populasi."""
    populasi = _populasi(baris)
    realisasi = sum(b['jumlah'] for b in populasi)
    cakupan = sum(1 for b in populasi if b['selesai'])
    tgt = target if target is not None else len(populasi)
    p = persen(realisasi, tgt)
    return {
        'target': tgt,
        'target_manual': target is not None,
        'populasi': len(populasi),
        'realisasi': realisasi,
        'sisa': max(tgt - realisasi, 0),
        'persen': p,
        'persen_bar': min(p, 100.0) if p is not None else 0,
        'cakupan': cakupan,
        'cakupan_persen': persen(cakupan, len(populasi)),
        'sudah_ttd': sum(b.get('jumlah_ttd', 0) for b in populasi),
        'belum_ttd': sum(b.get('jumlah_belum_ttd', 0) for b in populasi),
        'dari_offline': sum(b.get('jumlah_offline', 0) for b in populasi),
    }


def ringkas_isian(baris, target=None):
    """Ringkasan LM berbentuk isian kegiatan (``jenis_data='isian'``, mis. SCAN KIT).

    LM seperti ini tidak punya populasi di Peralatan, jadi targetnya HANYA dari target
    manual — tanpa itu persennya kosong (bukan dihitung terhadap jumlah barisnya sendiri,
    yang selalu 100 %). Realisasi = jumlah unit (``jumlah``) seluruh kegiatan; cakupan =
    lokasi berbeda yang dikunjungi; ``temuan`` = kegiatan yang mencatat ketidaksesuaian."""
    realisasi = sum(b['jumlah'] for b in baris)
    p = persen(realisasi, target)
    return {
        'target': target,
        'target_manual': target is not None,
        'populasi': None,
        'realisasi': realisasi,
        'sisa': max(target - realisasi, 0) if target else None,
        'persen': p,
        'persen_bar': min(p, 100.0) if p is not None else 0,
        'cakupan': len({kunci_lokasi(b['lokasi']) for b in baris}),
        'cakupan_persen': None,
        'sudah_ttd': sum(b['jumlah_ttd'] for b in baris),
        'belum_ttd': sum(b['jumlah_belum_ttd'] for b in baris),
        'dari_offline': 0,
        'kegiatan': len(baris),
        'temuan': sum(1 for b in baris if b.get('temuan')),
    }


def per_bulan(baris, tahun):
    """(realisasi per bulan [12], realisasi sebelum tahun itu). Yang "sebelum" hanya ada pada
    isian manual yang bertahan (pemasangan monitoring baterai tahun lalu tetap terpasang)."""
    bulan, sebelum = [0] * 12, 0
    for b in _populasi(baris):
        for t in b['tanggal_realisasi']:
            if t.year < tahun:
                sebelum += 1
            elif t.year == tahun:
                bulan[t.month - 1] += 1
    return bulan, sebelum


def kumulatif(baris, tahun, hari_ini, target):
    """% realisasi kumulatif tiap akhir bulan terhadap ``target`` (target efektif dari
    ``ringkas``/``ringkas_isian``; None = tanpa target, semua titik None). Bulan yang belum
    datang = None (tidak digambar)."""
    tgt = target
    bulan, jalan = per_bulan(baris, tahun)
    hasil = []
    for i, n in enumerate(bulan, start=1):
        jalan += n
        hasil.append(None if (tahun, i) > (hari_ini.year, hari_ini.month) else persen(jalan, tgt))
    return hasil


def linier():
    """Target linier: 100 % di akhir Desember — garis pembanding di grafik."""
    return [round(b * 100 / 12, 1) for b in range(1, 13)]
