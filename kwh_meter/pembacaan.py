"""
Perhitungan pemakaian di antara dua pembacaan stand kWh Meter.

Pemakaian tidak disimpan di database (lihat PembacaanKwh): satu-satunya
tempat aturannya adalah modul ini, dipakai halaman detail meter. Kalau suatu
saat dibutuhkan ekspor atau API, panggil fungsi yang sama supaya angka di layar
dan di berkas tidak bisa berbeda.
"""
from django.conf import settings
from django.db.models import Count, Q

from .models import PembacaanKwh


def pembacaan_aktif():
    """
    Apakah fitur pembacaan stand ditampilkan (KWH_PEMBACAAN_AKTIF di .env).

    Sementara dimatikan (bawaan False) atas permintaan pengguna: input &
    riwayat pembacaan, progres "belum dibaca bulan ini", dan filternya hilang
    dari semua halaman, dan URL pembacaan menjawab 404 supaya tidak ada data
    yang masuk tanpa terlihat. Datanya sendiri tidak disentuh — menyalakannya
    lagi cukup mengubah .env lalu restart.

    Satu-satunya tempat membaca setting ini; jangan membaca settings langsung
    di view/template, supaya tidak ada halaman yang tertinggal saat dinyalakan.
    """
    return bool(getattr(settings, 'KWH_PEMBACAAN_AKTIF', False))

LABEL_STAND = {
    'kwh_ekspor':   ('kWh Ekspor', 'kWh'),
    'kwh_impor':    ('kWh Impor', 'kWh'),
    'kvarh_ekspor': ('kVARh Ekspor', 'kVARh'),
    'kvarh_impor':  ('kVARh Impor', 'kVARh'),
}


def kolom_aktif(meter):
    """
    Field stand yang pernah diisi untuk meter ini, urut PembacaanKwh.FIELD_STAND.

    kVARh sering tidak dibaca sama sekali; menampilkan kolomnya hanya
    melahirkan tabel penuh strip. Meter yang belum pernah dibaca menampilkan
    kWh Ekspor & Impor sebagai bawaan.
    """
    hitung = meter.pembacaan_set.aggregate(
        **{f: Count(f) for f in PembacaanKwh.FIELD_STAND}
    )
    aktif = [f for f in PembacaanKwh.FIELD_STAND if hitung.get(f)]
    return aktif or ['kwh_ekspor', 'kwh_impor']


def pembacaan_sebelum(pembacaan):
    """Pembacaan tepat sebelum `pembacaan` pada meter yang sama (atau None)."""
    return (
        PembacaanKwh.objects
        .filter(meter_id=pembacaan.meter_id)
        .filter(Q(waktu_baca__lt=pembacaan.waktu_baca)
                | Q(waktu_baca=pembacaan.waktu_baca, pk__lt=pembacaan.pk))
        .order_by('-waktu_baca', '-pk')
        .first()
    )


def dengan_selisih(meter, baris, kolom, sebelum=None):
    """
    Lengkapi tiap pembacaan di `baris` (urut TERBARU dulu) dengan atribut:

    - `kolom_isi`: list dict per field di `kolom` — `stand`, `selisih` (stand
      sekarang − stand sebelumnya), `primer` (selisih × faktor kali meter),
      dan `turun` (stand lebih kecil dari sebelumnya).
    - `stand_turun`: True kalau ada satu saja field yang turun — tanda salah
      ketik atau meter diganti/direset; selisihnya tetap ditampilkan apa
      adanya (negatif), tidak dikarang jadi nol.

    `sebelum` adalah pembacaan tepat sebelum baris terakhir — supaya baris
    paling bawah di halaman berpaginasi tetap punya selisih.
    """
    faktor = meter.faktor_kali or 1
    baris = list(baris)
    for i, p in enumerate(baris):
        lalu = baris[i + 1] if i + 1 < len(baris) else sebelum
        p.kolom_isi = []
        p.stand_turun = False
        for f in kolom:
            stand = getattr(p, f)
            stand_lalu = getattr(lalu, f) if lalu is not None else None
            sel = None if stand is None or stand_lalu is None else stand - stand_lalu
            turun = sel is not None and sel < 0
            p.stand_turun = p.stand_turun or turun
            p.kolom_isi.append({
                'field': f,
                'label': LABEL_STAND[f][0],
                'stand': stand,
                'selisih': sel,
                'primer': None if sel is None else sel * faktor,
                'turun': turun,
            })
    return baris
