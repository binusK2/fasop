"""FR.01-OPS.19 "Formulir Pemeliharaan DFR dan PMU" — satu-satunya definisi susunannya.

Form input, halaman lihat, dan PDF menggambar partial yang sama
(`maintenance/_dfr_kertas.html`) dari hasil `susun()` di sini, jadi ketiganya
tidak bisa berbeda urutan, label, maupun isi. Baris baru = satu entri di `KIRI`
atau `KANAN`.

Kolom tegangan memakai `satuan_tegangan` milik barisnya: V untuk isian baru,
kV untuk data yang diisi di form sebelum formulir baku ini. Angkanya tidak
pernah dikonversi.
"""
import re

from .models import MaintenanceDFR

DOKUMEN = {
    'judul':   'FORMULIR PEMELIHARAAN DFR DAN PMU',
    'nomor':   'FR.01-OPS.19',
    'revisi':  '2',
    'tanggal': '01-07-2023',
}

HARI = ('Senin', 'Selasa', 'Rabu', 'Kamis', 'Jumat', 'Sabtu', 'Minggu')
BULAN = ('Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus',
         'September', 'Oktober', 'November', 'Desember')

# Field pilihan yang kotak keduanya di kertas berupa titik-titik ("[ ] ……"):
# keterangannya di `<field>_ket`.
BERKETERANGAN = ('kartu_kontrol', 'outdoor_panel', 'indoor_panel', 'waktu_dfr',
                 'fisik_alarm', 'fungsi_rekaman', 'software_config', 'rekaman_gangguan')

SINGKATAN_5R = {'Sangat Baik': 'SB', 'Baik': 'B', 'Kurang Baik': 'KB', 'Jelek': 'J'}

# Kolom form lama yang tidak ada di formulir baku: tidak bisa diisi lagi, tapi
# isinya tetap ditampilkan di bawah lembar.
KOLOM_LAMA = ('dfr_aktif', 'ping_server_2', 'ping_dfr_2')

# (jenis baris, label, field). `merah` = labelnya merah di formulir baku.
KIRI = (
    ('judul', 'I. Pengecekan Panel DFR', None),
    ('pilih', 'Mengisi Kartu Kontrol', 'kartu_kontrol'),
    ('pilih', 'Membersihkan Outdoor Panel', 'outdoor_panel'),
    ('pilih', 'Membersihkan Indoor Panel', 'indoor_panel'),
    ('teks',  'Type DFR', 'type_dfr'),
    ('teks',  'SN DFR', 'sn_dfr'),
    ('teks',  'Merk DFR', 'merk_dfr'),
    ('pilih', 'Tergrounding', 'tergrounding'),
    ('judul', 'II. Pengecekan GPS dan Display DFR', None),
    ('pilih', 'Kondisi Koneksi GPS', 'kondisi_gps'),
    ('pilih', 'Kondisi LCD dan Keypad', 'kondisi_lcd'),
    ('pilih', 'Pengecekan Waktu DFR', 'waktu_dfr'),
    ('judul', 'III. Disturbance Fault Recorder (DFR)', None),
    ('pilih', 'Pembersihan Parts', 'pembersihan_parts'),
    ('pilih', 'Pemeriksaan Fisik & Alarm', 'fisik_alarm'),
    ('pilih', 'Pemeriksaan Fungsi Rekaman', 'fungsi_rekaman'),
)
MEDIA = (
    ('Fiber Optic (FO)/Patchcore', 'fo'),
    ('Converter FO to Ethernet', 'conv'),
    ('LAN CABLE Ethernet', 'lan'),
)
PING = (('To Server', 'ping_server'), ('To Device DFR', 'ping_dfr'))
MERAH = ('fisik_alarm', 'kapasitas_memory', 'suhu_ruangan')

# Urutan blok pembacaan di kertas: (judul, nomor bay, sumber).
BLOK = (
    ('Pembacaan Analog Input DFR', 1, 'dfr'),
    ('Pembacaan IED Meter Pembanding', 1, 'ied'),
    ('Pembacaan Analog Input DFR', 2, 'dfr'),
    ('Pembacaan IED Meter Pembanding', 2, 'ied'),
)


# ── Rasio "primer / sekunder" ────────────────────────────────────────
# Disimpan sebagai SATU teks (kolom lama), ditulis di dua kotak kiri-kanan garis
# miring seperti di kertas.

def pisah_rasio(teks):
    """'400/5' → ('400', '5'). Teks yang tidak jelas dibiarkan utuh di kiri."""
    teks = (teks or '').strip()
    for pemisah in (' / ', '/'):
        if teks.count(pemisah) == 1:
            kiri, kanan = teks.split(pemisah)
            return kiri.strip(), kanan.strip()
    return teks, ''


def gabung_rasio(kiri, kanan):
    kiri, kanan = (kiri or '').strip(), (kanan or '').strip()
    if not kanan:
        return kiri
    # "150000/√3" dan "100/√3" butuh pemisah berspasi supaya bisa dipisah lagi.
    return f'{kiri} / {kanan}' if '/' in kiri + kanan else f'{kiri}/{kanan}'


# ── Sel ──────────────────────────────────────────────────────────────

class Sel:
    """Satu isian: nilainya, dan (di form input) kotak isiannya."""

    def __init__(self, nama, nilai, form=None):
        self.nama = nama
        self.nilai = '' if nilai is None else nilai
        self.bf = form[nama] if form is not None else None

    def __str__(self):
        return str(self.nilai)


class SelPilih(Sel):
    """Kotak centang. Pilihan pertama = kondisi baik, sesuai urutan di kertas."""

    def __init__(self, nama, nilai, form=None, ket=None):
        super().__init__(nama, nilai, form)
        self.ket = ket
        self.opsi = []
        for i, (kode, label) in enumerate(MaintenanceDFR._meta.get_field(nama).choices):
            self.opsi.append({
                'kode': kode, 'label': label, 'dipilih': kode == self.nilai,
                'singkat': SINGKATAN_5R.get(kode, label),
                'buruk': (kode not in ('Sangat Baik', 'Baik') if nama == 'visual_5r' else i > 0),
                'ket': ket if i > 0 else None,
            })


def tanggal_dan_waktu(waktu_lokal):
    """('Selasa, 22 Desember 2026', '08:30 WITA')."""
    if not waktu_lokal:
        return '', ''
    w = waktu_lokal
    return (f'{HARI[w.weekday()]}, {w.day} {BULAN[w.month - 1]} {w.year}',
            f'{w:%H:%M} WITA')


def nilai_tersimpan(detail):
    """{field: nilai mentah} dari satu baris MaintenanceDFR ({} bila belum ada)."""
    if detail is None:
        return {}
    return {f.name: getattr(detail, f.name) or ''
            for f in MaintenanceDFR._meta.concrete_fields
            if f.name not in ('id', 'maintenance')}


def susun(nilai=None, form=None, *, lokasi='', waktu_lokal=None, pelaksana=(),
          ttd_nama='', ttd_gambar=''):
    """Bahan `_dfr_kertas.html`.

    `nilai`: dict dari `nilai_tersimpan()`; {} = formulir kosong. `form`:
    MaintenanceDFRForm — bila diisi, sel digambar sebagai isian dan nilainya
    diambil dari form (termasuk isian yang dikirim ulang karena ada yang salah).
    """
    nilai = nilai or {}
    if form is not None:
        nilai = {**nilai_tersimpan(form.instance), **{n: form[n].value() for n in form.fields}}

    def teks(nama):
        return Sel(nama, nilai.get(nama), form)

    def pilih(nama):
        ket = teks(f'{nama}_ket') if nama in BERKETERANGAN else None
        return SelPilih(nama, nilai.get(nama), form, ket)

    def rasio(nama):
        s = teks(nama)
        v = s.nilai
        s.kiri, s.kanan = v if isinstance(v, (list, tuple)) else pisah_rasio(v)
        return s

    kiri = [{'jenis': jenis, 'label': label, 'merah': nama in MERAH,
             'sel': None if nama is None else (pilih if jenis == 'pilih' else teks)(nama)}
            for jenis, label, nama in KIRI]

    kapasitas = teks('kapasitas_memory')
    satuan_v = nilai.get('satuan_tegangan') or 'V'

    def blok(judul, bay, sumber):
        p = f'bay{bay}_{sumber}'
        return {
            'judul': judul, 'nomor_bay': bay, 'bay': nilai.get(f'bay_feeder_{bay}') or '',
            'baris': [
                {'label': 'TEGANGAN', 'satuan': satuan_v, 'sel': [teks(f'{p}_v_{f}') for f in 'rstn']},
                {'label': 'BEBAN', 'satuan': 'A', 'sel': [teks(f'{p}_i_{f}') for f in 'rstn']},
            ],
            'hz': teks(f'{p}_hz'),
        }

    hari, jam = tanggal_dan_waktu(waktu_lokal)
    nama_pelaksana = [str(n) for n in pelaksana if n]

    meta = MaintenanceDFR._meta
    lama = []
    for nama in KOLOM_LAMA:
        v = nilai.get(nama)
        if v:
            label = dict(meta.get_field(nama).choices or ()).get(v, v)
            lama.append((str(meta.get_field(nama).verbose_name).replace(', form lama)', ')')
                         .replace(' (form lama)', ''), label))

    return {
        'isi':      form is not None,
        'dokumen':  DOKUMEN,
        'lokasi':   lokasi,
        'hari':     hari,
        'jam':      jam,
        'suhu':     teks('suhu_ruangan'),
        'kelembaban': teks('kelembaban'),
        'bay_feeder': [teks('bay_feeder_1'), teks('bay_feeder_2')],
        'rasio_ct': [rasio('rasio_ct_1'), rasio('rasio_ct_2')],
        'rasio_pt': [rasio('rasio_pt_1'), rasio('rasio_pt_2')],
        'kiri':     kiri,
        'visual':   pilih('visual_5r'),
        'port':     [('Front Port Komunikasi', teks('front_port_ip')),
                     ('Rear Port Komunikasi', teks('rear_port_ip'))],
        'media':    [{'label': label,
                      'arah': [(arah, teks(f'{p}_{arah.lower()}_nilai'), pilih(f'{p}_{arah.lower()}'))
                               for arah in ('Tx', 'Rx')]}
                     for label, p in MEDIA],
        'ping':     [{'label': label, 'ms': teks(f'{p}_1'), 'loss': teks(f'{p}_loss'),
                      'status': pilih(f'{p}_status')} for label, p in PING],
        'unduh':    [('Terdownload', 'Software / Backup Config', pilih('software_config')),
                     ('Rekaman gangguan', '', pilih('rekaman_gangguan'))],
        'supply':   [('Tegangan Input Power Supply', teks('v_input_power')),
                     ('Tegangan Backup Supply', teks('v_backup'))],
        'kapasitas': kapasitas,
        # "512 GB" sudah membawa satuannya sendiri.
        'kapasitas_satuan': '' if re.search(r'[A-Za-z]', str(kapasitas)) and form is None else 'MB/GB',
        'pmu_status': pilih('pmu_status'),
        'pmu_via':  pilih('pmu_via'),
        'pmu_id':   teks('pmu_id'),
        'catatan':  teks('catatan_khusus'),
        'blok':     [blok(*b) for b in BLOK],
        'pelaksana': nama_pelaksana,
        'ttd_nama': ttd_nama,
        'ttd_gambar': ttd_gambar,
        'lama':     lama,
    }
