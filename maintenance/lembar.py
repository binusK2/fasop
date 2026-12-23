"""Alat bersama lembar formulir baku FASOP (DFR/PMU FR.01-OPS.19, relay OPS.18).

Susunan tiap formulir ada di modulnya sendiri (`formulir_dfr.py`,
`formulir_relay.py`); di sini hanya sel dan pembantu yang dipakai keduanya, dan
digambar partial `_dfr_teks/_kotak/_lingkar.html`.
"""

HARI = ('Senin', 'Selasa', 'Rabu', 'Kamis', 'Jumat', 'Sabtu', 'Minggu')
BULAN = ('Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus',
         'September', 'Oktober', 'November', 'Desember')


class Sel:
    """Satu isian: nilainya, dan (di form input) kotak isiannya."""

    def __init__(self, nama, nilai, form=None):
        self.nama = nama
        self.nilai = '' if nilai is None else nilai
        self.bf = form[nama] if form is not None else None

    def __str__(self):
        return str(self.nilai)


class SelPilih(Sel):
    """Kotak centang / lingkaran. Pilihan pertama = kondisi baik, sesuai kertas.

    `pilihan`: [(kode, label)]. `ket`: Sel keterangan untuk kotak kedua yang di
    kertas berupa titik-titik. `nilai` boleh daftar bila `banyak` (pilihan yang
    di kertas "coret yang tidak perlu").
    """

    def __init__(self, nama, nilai, pilihan, form=None, ket=None, *, singkatan=None,
                 baik=None, banyak=False):
        super().__init__(nama, nilai, form)
        self.ket = ket
        self.tipe = 'checkbox' if banyak else 'radio'
        dipilih = self.nilai if banyak else [self.nilai]
        self.opsi = [{
            'kode': kode, 'label': label, 'dipilih': kode in dipilih,
            'singkat': (singkatan or {}).get(kode, label),
            'buruk': not banyak and (kode not in baik if baik else i > 0),
            'ket': ket if i > 0 else None,
        } for i, (kode, label) in enumerate(pilihan)]


def tanggal_dan_waktu(waktu_lokal):
    """('Selasa, 22 Desember 2026', '08:30 WITA')."""
    if not waktu_lokal:
        return '', ''
    w = waktu_lokal
    return (f'{HARI[w.weekday()]}, {w.day} {BULAN[w.month - 1]} {w.year}',
            f'{w:%H:%M} WITA')


def nilai_tersimpan(detail):
    """{field: nilai mentah} dari satu baris detail ({} bila belum ada)."""
    if detail is None:
        return {}
    return {f.name: '' if getattr(detail, f.name) is None else getattr(detail, f.name)
            for f in detail._meta.concrete_fields
            if f.name not in ('id', 'maintenance')}


def nilai_form(form):
    """Nilai untuk digambar: isian form (termasuk yang dikirim ulang) di atas baris tersimpan."""
    return {**nilai_tersimpan(form.instance), **{n: form[n].value() for n in form.fields}}
