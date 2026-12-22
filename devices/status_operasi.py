"""Status operasi peralatan — satu-satunya definisi arti dan aturannya.

| Status                | Di lapangan                              | HAR rutin & inspeksi |
|-----------------------|------------------------------------------|----------------------|
| Operasi               | menyala dan digunakan                    | ya                   |
| Standby ON            | menyala, fungsinya belum digunakan       | ya                   |
| Standby OFF           | terpasang, dimatikan, alatnya masih baik | tidak                |
| Tidak Operasi (Rusak) | rusak, belum dibongkar                   | tidak                |

Perangkat yang sudah DIBONGKAR bukan status kelima: ia dikenali dari
``ItemBongkar`` (tipe perangkat, belum dipasang kembali) dan tidak ikut HAR apa
pun statusnya. Jangan menulis ``status_operasi='operasi'`` untuk menentukan
populasi pemeliharaan — pakai ``masuk_har()``, supaya jadwal, inspeksi, Lead
Measure, dan coverage tidak pernah menghitung populasi yang berbeda.
"""

OPERASI = 'operasi'
STANDBY_ON = 'standby_on'
STANDBY_OFF = 'standby_off'
TIDAK_OPERASI = 'tidak_operasi'

CHOICES = (
    (OPERASI, 'Operasi'),
    (STANDBY_ON, 'Standby ON'),
    (STANDBY_OFF, 'Standby OFF'),
    (TIDAK_OPERASI, 'Tidak Operasi (Rusak)'),
)
LABEL = dict(CHOICES)

# Peralatan bertegangan: baterai, kipas, dan catu dayanya menua walau belum dipakai.
MASUK_HAR = (OPERASI, STANDBY_ON)

GAYA = {
    OPERASI: {'warna': '#10b981', 'teks': '#065f46', 'latar': '#dcfce7', 'garis': '#a7f3d0',
              'ikon': 'bi-check-circle-fill', 'arti': 'Menyala dan digunakan'},
    STANDBY_ON: {'warna': '#3b82f6', 'teks': '#1e40af', 'latar': '#dbeafe', 'garis': '#bfdbfe',
                 'ikon': 'bi-pause-circle-fill', 'arti': 'Menyala, fungsinya belum digunakan'},
    STANDBY_OFF: {'warna': '#94a3b8', 'teks': '#475569', 'latar': '#f1f5f9', 'garis': '#cbd5e1',
                  'ikon': 'bi-power', 'arti': 'Terpasang tapi dimatikan, alatnya masih baik'},
    TIDAK_OPERASI: {'warna': '#ef4444', 'teks': '#991b1b', 'latar': '#fee2e2', 'garis': '#fca5a5',
                    'ikon': 'bi-x-circle-fill', 'arti': 'Rusak, belum dibongkar'},
}
_GAYA_LAIN = {'warna': '#94a3b8', 'teks': '#475569', 'latar': '#f1f5f9', 'garis': '#cbd5e1',
              'ikon': 'bi-question-circle', 'arti': ''}


def gaya(status):
    return GAYA.get(status, _GAYA_LAIN)


def daftar_status(jumlah=None):
    """Keempat status berurutan untuk template/grafik; ``jumlah`` = {status: n} opsional."""
    jumlah = jumlah or {}
    return [{'kode': k, 'label': label, 'har': k in MASUK_HAR, 'jumlah': jumlah.get(k, 0), **GAYA[k]}
            for k, label in CHOICES]


def hitung_status(qs):
    """{status: jumlah} sebuah queryset Device (keempat status selalu ada)."""
    from django.db.models import Count
    hasil = dict.fromkeys(LABEL, 0)
    for status, n in qs.order_by().values_list('status_operasi').annotate(n=Count('id', distinct=True)):
        hasil[status] = hasil.get(status, 0) + n
    return hasil


def _bongkaran():
    """Subquery: item bongkar milik Device luar yang belum dipasang kembali."""
    from django.db.models import OuterRef
    from devices.models import ItemBongkar
    return ItemBongkar.objects.filter(
        device_asal=OuterRef('pk'), tipe='perangkat').exclude(status='dipasang_kembali').order_by()


def dengan_tanda_dibongkar(qs):
    """Anotasikan ``ada_bongkaran`` supaya ``Device.sudah_dibongkar`` tidak query per baris."""
    from django.db.models import Exists
    return qs.annotate(ada_bongkaran=Exists(_bongkaran()))


def masuk_har(qs):
    """Populasi pemeliharaan rutin & inspeksi: Operasi atau Standby ON, dan tidak sedang dibongkar.

    ``qs`` = queryset atau manager Device; filter lain (is_deleted, VM, jenis) tetap milik pemanggil.
    """
    from django.db.models import Exists
    return qs.filter(~Exists(_bongkaran()), status_operasi__in=MASUK_HAR)


def ikut_rata_hi(qs):
    """Peralatan yang ikut rata-rata/rekap Health Index: Standby OFF tidak dinilai (sengaja dimatikan)."""
    return qs.exclude(status_operasi=STANDBY_OFF)


def status_setelah_dibongkar(alasan):
    """Status perangkat yang dibongkar: rusak/kinerja menurun = Tidak Operasi, selain itu alatnya masih baik."""
    return TIDAK_OPERASI if alasan in ('rusak', 'kinerja') else STANDBY_OFF


def baca_status(teks):
    """Teks dari luar (API/n8n) → kode status; ``None`` bila tidak dikenal. "Standby ON" → standby_on."""
    kode = '_'.join(str(teks or '').lower().replace('-', ' ').replace('_', ' ').split())
    return kode if kode in LABEL else None


def tutup_bongkaran(device, event=None):
    """Perangkat dipasang kembali: tidak boleh tersisa item bongkar perangkatnya yang masih "di gudang"
    (pembongkaran yang tercatat dua kali), karena satu saja membuatnya tetap di luar HAR."""
    from devices.models import ItemBongkar
    ItemBongkar.objects.filter(device_asal=device, tipe='perangkat').exclude(
        status='dipasang_kembali').update(status='dipasang_kembali', event_pasang=event)
