"""Spesifikasi empat formulir Commissioning Point-to-Point SCADA.

Satu-satunya tempat yang mendefinisikan kolom tiap formulir (FR.01–FR.04
OPS.09). Tiga konsumennya memakai definisi yang sama, jadi layar isian, data
tersimpan, dan berkas Excel tidak mungkin berbeda kolom:

- halaman lembar (lihat & isi)           → ``JENIS[...].kolom`` + ``kepala_web``
- validasi simpan                         → ``bersihkan_data()``
- ekspor Excel (kepala dari templat asli) → ``p2p/ekspor.py``

Bentuk data satu lembar (``LembarP2P.data``)::

    {'titik': [{'kunci': 'a1b2c3d4e5', 'bay': 'SMLTR-3', 'nama': 'AR',
                'l': '86', 'm': '1', 'h': '0', 'hasil': '', 'ket': '', ...,
                'langkah': [{'input': '"0" OFF', 'ied': '11.44.05.343', ..., 'hasil': 'ok'}]}]}

Semua nilai teks. ``hasil`` = '' | 'ok' | 'nok'; kolom centang = '' | 'ya' | 'tidak'.
"""
import re
import secrets
from dataclasses import dataclass

MAKS_TITIK = 300
MAKS_LANGKAH = 12
MAKS_TEKS = 200
MAKS_CATATAN = 2000
KUNCI_RE = re.compile(r'^[a-z0-9]{4,16}$')

HASIL_SAH = ('', 'ok', 'nok')
CENTANG_SAH = ('', 'ya', 'tidak')


class DataTidakValid(ValueError):
    """Isian lembar tidak bisa disimpan; pesannya ditampilkan ke pengguna."""


@dataclass(frozen=True)
class Kolom:
    kunci: str            # nama field di data ('hasil' untuk OK & NOK)
    label: str            # label pendek (aria-label, placeholder)
    tingkat: str          # 'gi' | 'no' | 'titik' | 'langkah'
    tipe: str             # 'teks' | 'oktet' | 'alamat' | 'label' | 'centang' | 'hasil'
    excel: str            # huruf kolom templat; 'R:S' = digabung mendatar
    lebar: int = 90       # lebar minimum di layar (px)
    pilihan: str = ''     # untuk tipe 'hasil': 'ok' / 'nok'
    gabung_sama: bool = False   # Excel: gabungkan sel berurutan yang isinya sama

    @property
    def kolom_excel(self):
        return self.excel.split(':')[0]


def _kolom_umum(alamat_judul=True):
    """B..I — sama di keempat formulir."""
    return [
        Kolom('gi', 'Nama Substation', 'gi', 'teks', 'B', 110),
        Kolom('no', 'No', 'no', 'teks', 'C', 44),
        Kolom('bay', 'Nama Bay', 'titik', 'teks', 'D', 110),
        Kolom('nama', 'Nama Point', 'titik', 'teks', 'E', 110),
        Kolom('alamat', 'Address', 'titik', 'alamat', 'F', 70),
        Kolom('l', 'L', 'titik', 'oktet', 'G', 52),
        Kolom('m', 'M', 'titik', 'oktet', 'H', 52),
        Kolom('h', 'H', 'titik', 'oktet', 'I', 52),
    ]


@dataclass(frozen=True)
class Preset:
    kode: str
    nama: str
    langkah: tuple        # tuple of dict — nilai awal kolom ber-tipe 'label'


@dataclass(frozen=True)
class Jenis:
    kode: str
    nama: str
    singkat: str
    nomor_form: str
    judul: str
    kolom: tuple
    kepala_web: tuple     # baris kepala tabel: tuple of (label, colspan, rowspan)
    preset: tuple         # Preset — pilihan langkah uji untuk point baru
    titik_baku: tuple     # (nama_point, bay_tetap_atau_None, kode_preset)
    hasil_per: str        # 'titik' (TM) | 'langkah'
    # Excel — posisi pada templat asli (p2p/aset/<kode>.xlsx)
    kepala_akhir: int
    sel_gi: str
    sel_tanggal: str
    awalan_isian: str     # ': ' bila label di templat tidak memuat titik dua
    kolom_akhir: str
    tanda_tangan: tuple   # tiga rentang kolom: Pengawas, Pengawas, Pelaksana
    kolom_catatan: str    # rentang kolom kotak catatan

    def preset_untuk(self, kode):
        for p in self.preset:
            if p.kode == kode:
                return p
        return self.preset[0]

    def preset_nama_point(self, nama):
        """Langkah uji bawaan untuk sebuah nama point (dipakai daftar baku)."""
        return self.preset_untuk(_tebak_preset(self.kode, nama))

    @property
    def kolom_titik(self):
        return [k for k in self.kolom if k.tingkat == 'titik' and k.tipe not in ('alamat', 'hasil')]

    @property
    def kolom_langkah(self):
        return [k for k in self.kolom if k.tingkat == 'langkah' and k.tipe != 'hasil']

    @property
    def field_titik(self):
        f = [k.kunci for k in self.kolom_titik]
        if self.hasil_per == 'titik':
            f.append('hasil')
        return f

    @property
    def field_langkah(self):
        f = [k.kunci for k in self.kolom_langkah]
        if self.hasil_per == 'langkah':
            f.append('hasil')
        return f


def _langkah(*nilai, kunci='input'):
    return tuple({kunci: v} for v in nilai)


# ── FR.01 Telemetering ───────────────────────────────────────────────────────
_TM = Jenis(
    kode='tm', nama='Telemetering', singkat='TM', nomor_form='FR.01-OPS.09',
    judul='FORMULIR COMMISSIONING POINT-TO-POINT TELEMETERING',
    kolom=tuple(_kolom_umum() + [
        Kolom('rasio_ct', 'Rasio CT', 'titik', 'teks', 'J', 70),
        Kolom('rasio_pt', 'Rasio PT', 'titik', 'teks', 'K', 70),
        Kolom('input', 'TM Input', 'langkah', 'label', 'L', 80),
        Kolom('bcu', 'BCU', 'langkah', 'teks', 'M', 80),
        Kolom('hmi', 'HMI', 'langkah', 'teks', 'N', 80),
        Kolom('rcc', 'RCC', 'langkah', 'teks', 'O', 80),
        Kolom('hasil', 'OK', 'titik', 'hasil', 'P', 44, pilihan='ok'),
        Kolom('hasil', 'NOK', 'titik', 'hasil', 'Q', 44, pilihan='nok'),
        Kolom('ket', 'Ket.', 'langkah', 'teks', 'R:S', 110),
    ]),
    kepala_web=(
        (('Nama Substation', 1, 2), ('No', 1, 2), ('Nama Bay', 1, 2), ('Nama Signal', 1, 2),
         ('Address Database', 4, 1), ('Rasio CT', 1, 2), ('Rasio PT', 1, 2), ('TM INPUT', 1, 2),
         ('', 3, 1), ('RESULT', 2, 1), ('KET.', 1, 2)),
        (('ADDRESS', 1, 1), ('L', 1, 1), ('M', 1, 1), ('H', 1, 1), ('BCU', 1, 1), ('HMI', 1, 1),
         ('RCC', 1, 1), ('OK', 1, 1), ('NOK', 1, 1)),
    ),
    preset=(
        Preset('frekuensi', 'Frekuensi (49 / 50 / 51 Hz)', _langkah('49.00', '50.00', '51.00')),
        Preset('arus', 'Arus (25 – 110 %)', _langkah('25%', '50%', '75%', '100%', '110%')),
        Preset('tegangan', 'Tegangan (25 – 125 %)', _langkah('25%', '50%', '75%', '100%', '125%')),
        Preset('daya', 'Daya P / Q (±25 – ±110 %)',
               _langkah('25%/-25%', '50%/-50%', '75%/-75%', '100%/-100%', '110%/-110%')),
        Preset('selisih', 'Selisih / sinkron (+ / −)', _langkah('+', '-')),
        Preset('tunggal', 'Satu baris (kWh / kVArh / lainnya)', _langkah('')),
    ),
    titik_baku=(
        ('ANGDF', None, 'selisih'),
        ('F', 'Busbar-1', 'frekuensi'),
        ('F', 'Busbar-2', 'frekuensi'),
        ('FREDF', None, 'selisih'),
        ('Ir', None, 'arus'), ('Is', None, 'arus'), ('It', None, 'arus'),
        ('P', None, 'daya'), ('Q', None, 'daya'),
        ('Vrs', 'Busbar-1', 'tegangan'), ('Vst', 'Busbar-1', 'tegangan'), ('Vtr', 'Busbar-1', 'tegangan'),
        ('Vrs', 'Busbar-2', 'tegangan'), ('Vst', 'Busbar-2', 'tegangan'), ('Vtr', 'Busbar-2', 'tegangan'),
        ('KWH EXPORT', None, 'tunggal'), ('KWH IMPORT', None, 'tunggal'),
        ('KVARH EXPORT', None, 'tunggal'), ('KVARH IMPORT', None, 'tunggal'),
        ('VODF', None, 'selisih'),
    ),
    hasil_per='titik',
    kepala_akhir=13, sel_gi='C9', sel_tanggal='C10', awalan_isian='', kolom_akhir='T',
    tanda_tangan=('H:K', 'M:P', 'Q:S'), kolom_catatan='B:G',
)

# ── FR.02 Telesignal Single ──────────────────────────────────────────────────
_TSS = Jenis(
    kode='tss', nama='Telesignal Single', singkat='TSS', nomor_form='FR.02-OPS.09',
    judul='FORMULIR COMMISSIONING POINT-TO-POINT TELESIGNAL SINGLE (TSS)',
    kolom=tuple(_kolom_umum() + [
        Kolom('input', 'Input Test', 'langkah', 'label', 'J', 74),
        Kolom('ied', 'Time Tag IED', 'langkah', 'teks', 'K', 100),
        Kolom('hmi', 'Time Tag HMI', 'langkah', 'teks', 'L', 100),
        Kolom('rcc', 'Time Tag RCC', 'langkah', 'teks', 'M', 100),
        Kolom('event_list', 'Event List', 'langkah', 'centang', 'N', 56),
        Kolom('alarm_list', 'Alarm List', 'langkah', 'centang', 'O', 56),
        Kolom('annunciator', 'Annunciator', 'langkah', 'centang', 'P', 64),
        Kolom('rcc_event', 'RCC Event', 'langkah', 'centang', 'Q', 56),
        Kolom('hasil', 'OK', 'langkah', 'hasil', 'R', 44, pilihan='ok'),
        Kolom('hasil', 'NOK', 'langkah', 'hasil', 'S', 44, pilihan='nok'),
        Kolom('ket', 'Keterangan', 'titik', 'teks', 'T', 140),
    ]),
    kepala_web=(
        (('Nama Substation', 1, 2), ('No.', 1, 2), ('Nama Bay', 1, 2), ('Nama Point', 1, 2),
         ('Address Database', 4, 1), ('Input Test', 1, 2), ('Time Tag', 3, 1), ('HMI', 3, 1),
         ('RCC EVENT', 1, 2), ('Result', 2, 1), ('KETERANGAN', 1, 2)),
        (('Address', 1, 1), ('L (IOA1)', 1, 1), ('M (IOA2)', 1, 1), ('H (IOA3)', 1, 1),
         ('IED', 1, 1), ('HMI', 1, 1), ('RCC', 1, 1),
         ('EVENT LIST', 1, 1), ('ALARM LIST', 1, 1), ('ANNUNCIATOR', 1, 1), ('OK', 1, 1), ('NOK', 1, 1)),
    ),
    preset=(Preset('onoff', '"0" OFF / "1" ON', _langkah('"0" OFF', '"1" ON')),),
    titik_baku=tuple((n, None, 'onoff') for n in (
        'AR', 'ARO', 'BF', 'BRF', 'CBTR', 'TPF', 'CSP', 'MTO', 'P1CD', 'P1DEF', 'P1Z1', 'P1Z2',
        'P1Z3', 'P2GFR', 'P2OCR', 'P3DTT', 'PTF', 'TTR', 'TTT')),
    hasil_per='langkah',
    kepala_akhir=14, sel_gi='D9', sel_tanggal='D10', awalan_isian=': ', kolom_akhir='U',
    tanda_tangan=('G:J', 'L:N', 'P:T'), kolom_catatan='B:F',
)


def _langkah_tsd(a, b):
    return ({'input': a, 'injeksi': '2'}, {'input': b, 'injeksi': '1'},
            {'input': 'Invalid', 'injeksi': '0'})


# ── FR.03 Telesignal Double ──────────────────────────────────────────────────
_TSD = Jenis(
    kode='tsd', nama='Telesignal Double', singkat='TSD', nomor_form='FR.03-OPS.09',
    judul='FORMULIR COMMISSIONING POINT-TO-POINT TELESIGNAL DOUBLE (TSD)',
    kolom=tuple(_kolom_umum() + [
        Kolom('input', 'Test Input', 'langkah', 'label', 'J', 70),
        Kolom('injeksi', 'Injeksi Signal Lokal', 'langkah', 'label', 'K', 60),
        Kolom('tag_ied', 'Time Tag IED', 'langkah', 'teks', 'L', 100),
        Kolom('tag_hmi', 'Time Tag HMI', 'langkah', 'teks', 'M', 100),
        Kolom('tag_rcc', 'Time Tag RCC', 'langkah', 'teks', 'N', 100),
        Kolom('disp_ied', 'Display IED', 'langkah', 'teks', 'O', 80),
        Kolom('disp_hmi', 'Display HMI', 'langkah', 'teks', 'P', 80),
        Kolom('disp_rcc', 'Display RCC', 'langkah', 'teks', 'Q', 80),
        Kolom('hasil', 'OK', 'langkah', 'hasil', 'R', 44, pilihan='ok'),
        Kolom('hasil', 'NOK', 'langkah', 'hasil', 'S', 44, pilihan='nok'),
        Kolom('ket', 'Keterangan', 'titik', 'teks', 'T', 140),
    ]),
    kepala_web=(
        (('Nama Substation', 1, 2), ('No.', 1, 2), ('Nama Bay', 1, 2), ('Nama Alarm/Point', 1, 2),
         ('Address Database', 4, 1), ('TEST INPUT', 1, 2), ('Injeksi Signal Lokal', 1, 2),
         ('TIME TAG', 3, 1), ('DISPLAY', 3, 1), ('Pembacaan Master Station', 2, 1), ('KETERANGAN', 1, 2)),
        (('ADDRESS', 1, 1), ('L (IOA1)', 1, 1), ('M (IOA2)', 1, 1), ('H (IOA3)', 1, 1),
         ('IED', 1, 1), ('HMI', 1, 1), ('RCC', 1, 1), ('IED', 1, 1), ('HMI', 1, 1), ('RCC', 1, 1),
         ('OK', 1, 1), ('NOK', 1, 1)),
    ),
    preset=(
        Preset('closeopen', 'Close / Open / Invalid', _langkah_tsd('Close', 'Open')),
        Preset('remotelocal', 'Remote / Local / Invalid', _langkah_tsd('Remote', 'Local')),
        Preset('onoff', 'On / Off / Invalid', _langkah_tsd('On', 'Off')),
    ),
    titik_baku=(
        ('BI1', None, 'closeopen'), ('BI2', None, 'closeopen'), ('CB', None, 'closeopen'),
        ('CSO', None, 'closeopen'), ('ES', None, 'closeopen'), ('LI', None, 'closeopen'),
        ('LR', None, 'remotelocal'), ('RMT', None, 'onoff'),
    ),
    hasil_per='langkah',
    kepala_akhir=14, sel_gi='D9', sel_tanggal='D10', awalan_isian=': ', kolom_akhir='U',
    tanda_tangan=('G:I', 'L:M', 'Q:T'), kolom_catatan='B:F',
)

# ── FR.04 Telecontrol ────────────────────────────────────────────────────────
_RCD = Jenis(
    kode='rcd', nama='Telecontrol', singkat='RCD', nomor_form='FR.04-OPS.09',
    judul='FORMULIR COMMISSIONING POINT-TO-POINT TELECONTROL (RCD)',
    kolom=tuple(_kolom_umum() + [
        Kolom('status', 'Status', 'langkah', 'label', 'J', 64, gabung_sama=True),
        Kolom('lr', 'L / R Status', 'langkah', 'label', 'K', 44),
        Kolom('waktu', 'Time Remote', 'langkah', 'teks', 'L', 110),
        Kolom('lokal', 'Pembacaan Lokal', 'langkah', 'teks', 'M', 80),
        Kolom('master', 'Pembacaan Master', 'langkah', 'teks', 'N', 80),
        Kolom('hasil', 'OK', 'langkah', 'hasil', 'O', 44, pilihan='ok'),
        Kolom('hasil', 'NOK', 'langkah', 'hasil', 'P', 44, pilihan='nok'),
        Kolom('ket', 'Keterangan', 'titik', 'teks', 'Q', 140),
    ]),
    kepala_web=(
        (('Nama Substation', 1, 2), ('No.', 1, 2), ('Nama Bay', 1, 2), ('Nama Alarm/Point', 1, 2),
         ('Address', 1, 2), ('Address Database', 3, 1), ('STATUS', 1, 2), ('L / R STATUS', 1, 2),
         ('TIME REMOTE', 1, 2), ('PEMBACAAN', 2, 1), ('Result', 2, 1), ('KETERANGAN', 1, 2)),
        (('L', 1, 1), ('M', 1, 1), ('H', 1, 1), ('LOKAL', 1, 1), ('MASTER', 1, 1),
         ('OK', 1, 1), ('NOK', 1, 1)),
    ),
    preset=(Preset('openclose', 'Open / Close × Lokal / Remote', (
        {'status': 'Open', 'lr': 'L'}, {'status': 'Open', 'lr': 'R'},
        {'status': 'Close', 'lr': 'L'}, {'status': 'Close', 'lr': 'R'})),),
    titik_baku=tuple((n, None, 'openclose') for n in ('BI1', 'BI2', 'CB', 'RMT')),
    hasil_per='langkah',
    kepala_akhir=12, sel_gi='C7', sel_tanggal='C8', awalan_isian='', kolom_akhir='R',
    tanda_tangan=('G:J', 'L:M', 'O:Q'), kolom_catatan='B:F',
)

JENIS = {j.kode: j for j in (_TM, _TSS, _TSD, _RCD)}
PILIHAN_JENIS = [(j.kode, f'{j.singkat} — {j.nama}') for j in JENIS.values()]


def _tebak_preset(kode, nama):
    """Preset langkah uji dari nama point — untuk daftar baku & point baru."""
    n = (nama or '').strip().upper()
    if kode == 'tm':
        if n in ('ANGDF', 'FREDF', 'VODF'):
            return 'selisih'
        if n.startswith(('KWH', 'KVARH')):
            return 'tunggal'
        if n == 'F':
            return 'frekuensi'
        if n in ('P', 'Q'):
            return 'daya'
        if n.startswith('I'):
            return 'arus'
        if n.startswith('V'):
            return 'tegangan'
        return 'tunggal'
    if kode == 'tsd':
        return {'LR': 'remotelocal', 'RMT': 'onoff'}.get(n, 'closeopen')
    return JENIS[kode].preset[0].kode


def buat_kunci():
    return secrets.token_hex(5)


def titik_baru(jenis, nama='', bay='', preset=None):
    """Satu point kosong dengan langkah uji dari preset."""
    j = JENIS[jenis] if isinstance(jenis, str) else jenis
    p = j.preset_untuk(preset) if preset else j.preset_nama_point(nama)
    t = {f: '' for f in j.field_titik}
    t.update({'kunci': buat_kunci(), 'nama': nama, 'bay': bay})
    t['langkah'] = []
    for awal in p.langkah:
        lk = {f: '' for f in j.field_langkah}
        lk.update(awal)
        t['langkah'].append(lk)
    return t


def data_baku(jenis, bay=''):
    """Daftar point baku sesuai templat formulir — titik awal lembar baru."""
    j = JENIS[jenis]
    return {'titik': [titik_baru(j, nama, bay_tetap or bay, preset)
                      for nama, bay_tetap, preset in j.titik_baku]}


def data_kosong():
    return {'titik': []}


# ── Validasi ─────────────────────────────────────────────────────────────────

def teks(v, label, maks=MAKS_TEKS):
    if v is None:
        return ''
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        raise DataTidakValid(f'Isian "{label}" tidak dikenali.')
    s = ' '.join(str(v).split())
    if len(s) > maks:
        raise DataTidakValid(f'Isian "{label}" terlalu panjang (maks {maks} karakter).')
    return s


def _oktet(v, label):
    s = teks(v, label, 10)
    if s == '':
        return ''
    try:
        f = float(s.replace(',', '.'))
    except ValueError:
        raise DataTidakValid(f'Address {label} harus angka 0–255, bukan "{s}".')
    if f != int(f) or not 0 <= f <= 255:
        raise DataTidakValid(f'Address {label} harus bilangan bulat 0–255, bukan "{s}".')
    return str(int(f))


def _pilihan(v, sah, label):
    s = '' if v is None else v
    if s not in sah:
        raise DataTidakValid(f'Isian "{label}" tidak dikenali.')
    return s


def _bersihkan_nilai(j, field_, v, label):
    if field_ == 'hasil':
        return _pilihan(v, HASIL_SAH, label)
    k = next(k for k in j.kolom if k.kunci == field_)
    if k.tipe == 'oktet':
        return _oktet(v, f'{k.label} {label}')
    if k.tipe == 'centang':
        return _pilihan(v, CENTANG_SAH, f'{k.label} {label}')
    return teks(v, f'{k.label} {label}')


def bersihkan_data(jenis, data):
    """Validasi & normalkan payload editor. Melempar DataTidakValid."""
    j = JENIS[jenis]
    if not isinstance(data, dict) or not isinstance(data.get('titik'), list):
        raise DataTidakValid('Data lembar tidak lengkap — muat ulang halaman.')
    if len(data['titik']) > MAKS_TITIK:
        raise DataTidakValid(f'Maksimal {MAKS_TITIK} point per lembar.')
    hasil, kunci_ada = [], set()
    for i, t in enumerate(data['titik'], 1):
        if not isinstance(t, dict):
            raise DataTidakValid('Data point tidak dikenali.')
        kunci = t.get('kunci')
        if not isinstance(kunci, str) or not KUNCI_RE.match(kunci) or kunci in kunci_ada:
            raise DataTidakValid('Penanda point tidak sah — muat ulang halaman.')
        kunci_ada.add(kunci)
        label = f'point {i}'
        bersih = {'kunci': kunci}
        for f in j.field_titik:
            bersih[f] = _bersihkan_nilai(j, f, t.get(f), label)
        langkah = t.get('langkah')
        if not isinstance(langkah, list) or not langkah:
            raise DataTidakValid(f'Point {i} harus punya minimal satu baris uji.')
        if len(langkah) > MAKS_LANGKAH:
            raise DataTidakValid(f'Point {i}: maksimal {MAKS_LANGKAH} baris uji.')
        bersih['langkah'] = []
        for n, lk in enumerate(langkah, 1):
            if not isinstance(lk, dict):
                raise DataTidakValid(f'Baris uji point {i} tidak dikenali.')
            bersih['langkah'].append({f: _bersihkan_nilai(j, f, lk.get(f), f'point {i} baris {n}')
                                      for f in j.field_langkah})
        hasil.append(bersih)
    return {'titik': hasil}


# ── Turunan untuk tampilan & ekspor ──────────────────────────────────────────

def alamat(t):
    """Address = L + M·256 + H·65536 — sama dengan rumus di kolom F templat."""
    try:
        bagian = [int(t.get(k) or 0) for k in ('l', 'm', 'h')]
    except (TypeError, ValueError):
        return ''
    if not any(t.get(k) for k in ('l', 'm', 'h')):
        return ''
    return str(bagian[0] + bagian[1] * 256 + bagian[2] * 65536)


def status_titik(jenis, t):
    """'ok' | 'nok' | 'belum' — NOK di satu baris uji = point NOK."""
    j = JENIS[jenis]
    nilai = [t.get('hasil', '')] if j.hasil_per == 'titik' else [lk.get('hasil', '') for lk in t['langkah']]
    if 'nok' in nilai:
        return 'nok'
    if nilai and all(v == 'ok' for v in nilai):
        return 'ok'
    return 'belum'


def ringkas(jenis, data):
    r = {'ok': 0, 'nok': 0, 'belum': 0}
    for t in data.get('titik', []):
        r[status_titik(jenis, t)] += 1
    r['total'] = sum(r.values())
    r['persen'] = round(100 * (r['ok'] + r['nok']) / r['total']) if r['total'] else 0
    return r


def rentang_sama(langkah, kunci):
    """{indeks_awal: panjang} untuk sel berurutan yang isinya sama (RCD: STATUS)."""
    hasil, i, n = {}, 0, len(langkah)
    while i < n:
        v, akhir = langkah[i].get(kunci, ''), i
        while v and akhir + 1 < n and langkah[akhir + 1].get(kunci, '') == v:
            akhir += 1
        hasil[i] = akhir - i + 1
        i = akhir + 1
    return hasil


def baris_tampilan(jenis, data):
    """Struktur siap-gambar halaman lembar: satu entri per point.

    Sel tingkat no/titik hanya ada di baris uji pertama dengan rowspan =
    jumlah baris uji — sama seperti sel yang digabung di formulir kertas.
    Kolom Nama Substation tidak ikut: digambar sekali oleh template, dengan
    rowspan seluruh tabel.
    """
    j = JENIS[jenis]
    gabung = [k for k in j.kolom if k.gabung_sama]
    hasil = []
    for no, t in enumerate(data.get('titik', []), 1):
        n = len(t['langkah'])
        rentang = {k.kunci: rentang_sama(t['langkah'], k.kunci) for k in gabung}
        baris = []
        for b, lk in enumerate(t['langkah']):
            sel = []
            for k in j.kolom:
                if k.tingkat == 'gi':
                    continue
                if k.tingkat in ('no', 'titik'):
                    if b:
                        continue
                    if k.tingkat == 'no':
                        v = str(no)
                    elif k.tipe == 'alamat':
                        v = alamat(t)
                    else:
                        v = t.get(k.kunci, '')
                    sel.append({'k': k, 'v': v, 'rowspan': n})
                elif k.gabung_sama:
                    if b in rentang[k.kunci]:
                        sel.append({'k': k, 'v': lk.get(k.kunci, ''), 'rowspan': rentang[k.kunci][b]})
                else:
                    sel.append({'k': k, 'v': lk.get(k.kunci, ''), 'rowspan': 1})
            baris.append(sel)
        hasil.append({'no': no, 'titik': t, 'baris': baris, 'status': status_titik(jenis, t)})
    return hasil


def jumlah_baris(data):
    return sum(len(t['langkah']) for t in data.get('titik', []))
