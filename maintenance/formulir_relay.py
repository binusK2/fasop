"""Formulir relay OPS.18 — frekuensi, tegangan, arus. Satu-satunya definisi susunannya.

Form input, halaman lihat, dan PDF menggambar partial yang sama
(`maintenance/_relay_kertas.html`) dari hasil `susun()` di sini.

Formulir dipilih dari SENSING relay (`spesifikasi['sensing_relay']` di data
peralatan), bukan dari jenis peralatannya: Rele Defense Scheme berisi ketiganya.
Relay yang mengukur dua besaran (mis. OLS-UVLS) mendapat satu lembar per sensing
di pemeliharaan yang sama, dan tiap lembar tersimpan di tabelnya sendiri.

Laporan yang sudah ada selalu digambar dari lembar yang TERSIMPAN
(`tersimpan()`), jadi mengubah sensing peralatan tidak menyembunyikan isian lama.
"""
import re
from dataclasses import dataclass

from .lembar import Sel, SelPilih, nilai_form, nilai_tersimpan, tanggal_dan_waktu
from .models import MaintenanceFrequencyRelay, MaintenanceRelayArus, MaintenanceRelayTegangan

# Jenis yang sejak awal memakai form relay frekuensi: tanpa isian sensing pun
# tetap frekuensi.
JENIS_FREKUENSI = ('UFLS', 'UFR ISLAND', 'OFGS', 'CDSAS', 'FREQUENCY RELAY')
# Jenis campuran: tanpa isian sensing jatuh ke form lama (Master Trip).
JENIS_CAMPURAN = ('RELE DEFENSE SCHEME', 'DEFENSE SCHEME')

PEMISAH = ' / '


@dataclass(frozen=True)
class Formulir:
    kode: str
    label: str              # nilai di spesifikasi['sensing_relay']
    model: type
    dokumen: dict
    visual: tuple           # (label, field)
    ukur: tuple             # (label, field, satuan)
    target: tuple           # pilihan "Target"
    fungsi: tuple           # pilihan "Fungsi*" = skema
    rasio: tuple            # (label, field primer, field sekunder)
    nama_target: tuple      # 12 field tabel Target
    setting: tuple          # (label | field label, field nilai, satuan, field waktu)
    positif: str            # pola (rl, vdc, pin) baris ke-n
    negatif: str            # pola (tahap, vdc, pin) baris ke-n
    aux: int
    label_rl: str = 'RL'
    judul_selektor: str = 'Selektor'
    vblock: bool = False
    kesiapan: bool = False  # tabel Status Kesiapan Device & Test Comm

    @property
    def skema(self):
        return self.fungsi


_UKUR_TEGANGAN = (
    ('V An', 'v_an', 'kV'), ('V Bn', 'v_bn', 'kV'), ('V Cn', 'v_cn', 'kV'),
    ('V AB', 'v_ab', 'kV'), ('V BC', 'v_bc', 'kV'), ('V AC', 'v_ac', 'kV'),
    ('Frekuensi', 'frekuensi', 'Hz'),
)
_TARGET = tuple(f'target{n}' for n in range(1, 13))

FREKUENSI = Formulir(
    kode='frekuensi', label='Frekuensi', model=MaintenanceFrequencyRelay,
    # Nomor seperti yang TERCETAK di formulirnya; nama berkasnya FR.02-OPS.18.
    dokumen={'judul': 'FORM PEMELIHARAAN FREQUENCY RELAY', 'nomor': 'FR.01-OPS.18',
             'revisi': '1', 'tanggal': '01-07-2023'},
    visual=(('Healthy', 'healthy'), ('Frek out of range', 'frek_oor'), ('Alarm', 'alarm')),
    ukur=_UKUR_TEGANGAN,
    target=('TRAFO', 'LINE'), fungsi=('UFLS', 'ISLAND', 'OFGS'),
    rasio=(('Rasio VT', 'rasio_vt', 'rasio_vt_sek'),),
    # Tujuh kolom pertama warisan form lama, artinya sama: nama trafo/penyulang.
    nama_target=('target_v_an', 'target_v_bn', 'target_v_cn', 'target_v_ab', 'target_v_bc',
                 'target_v_ac', 'target_frekuensi', *_TARGET[7:]),
    setting=tuple((f'F{n} / T{n}', f'f{n}_hz', 'Hz', f'f{n}_s') for n in range(1, 8)),
    positif='f{n}_rl f{n}_pos_vdc f{n}_pos_pin', negatif='f{n}_tahap f{n}_neg_vdc f{n}_neg_pin',
    aux=7, judul_selektor='Posisi Selektor', vblock=True,
)

TEGANGAN = Formulir(
    kode='tegangan', label='Tegangan', model=MaintenanceRelayTegangan,
    dokumen={'judul': 'FORM PEMELIHARAAN VOLTAGE RELAY', 'nomor': 'FR.04-OPS.18',
             'revisi': '0', 'tanggal': '07-01-2026'},
    visual=(('Healthy', 'healthy'), ('Frek out of range', 'frek_oor'), ('Alarm', 'alarm')),
    ukur=_UKUR_TEGANGAN,
    target=('TRAFO', 'LINE'), fungsi=('UVLS', 'OVLS', 'OVTS'),
    rasio=(('Rasio VT', 'rasio_vt', 'rasio_vt_sek'),),
    nama_target=_TARGET,
    setting=tuple((label, f'set{n}_nilai', satuan, f'set{n}_waktu') for n, (label, satuan) in enumerate(
        (('V <', 'kV'), ('V <<', 'kV'), ('V >', 'kV'), ('V >>', 'kV'),
         ('F <', 'Hz'), ('F <<', 'Hz'), ('F >', 'Hz')), 1)),
    positif='p{n}_rl p{n}_vdc p{n}_pin', negatif='n{n}_tahap n{n}_vdc n{n}_pin', aux=7,
)

ARUS = Formulir(
    kode='arus', label='Arus', model=MaintenanceRelayArus,
    dokumen={'judul': 'FORM PEMELIHARAAN CURRENT RELAY', 'nomor': 'FR.03-OPS.18',
             'revisi': '1', 'tanggal': '07-01-2025'},
    visual=(('Healthy', 'healthy'), ('Goose', 'goose'), ('Alarm', 'alarm')),
    ukur=(('I A', 'i_a', 'A'), ('I B', 'i_b', 'A'), ('I C', 'i_c', 'A'),
          ('V A', 'v_a', 'kV'), ('V B', 'v_b', 'kV'), ('V C', 'v_c', 'kV'),
          ('Frekuensi', 'frekuensi', 'Hz')),
    target=('TRAFO', 'PENYULANG'), fungsi=('OLS', 'OGS', 'UPLS'),
    rasio=(('Rasio VT', 'rasio_vt', 'rasio_vt_sek'), ('Rasio CT', 'rasio_ct', 'rasio_ct_sek')),
    nama_target=_TARGET,
    # Satuan "kV" pada Under/Over Power mengikuti kertas apa adanya.
    setting=(('I >', 'set1_nilai', 'A', 'set1_waktu'), ('I >>', 'set2_nilai', 'A', 'set2_waktu'),
             ('Under Power', 'set3_nilai', 'kV', 'set3_waktu'),
             ('Over Power', 'set4_nilai', 'kV', 'set4_waktu'),
             *((f'set{n}_label', f'set{n}_nilai', '', f'set{n}_waktu') for n in (5, 6, 7))),
    positif='p{n}_rl p{n}_vdc p{n}_pin', negatif='n{n}_tahap n{n}_vdc n{n}_pin',
    aux=6, label_rl='RL/DO', kesiapan=True,
)

# Urutan ini juga urutan lembar di layar dan halaman PDF.
FORMULIR = {f.kode: f for f in (FREKUENSI, TEGANGAN, ARUS)}

# Pilihan di data peralatan (devices/device_schema.py).
PILIHAN_SENSING = tuple(f.label for f in FORMULIR.values())


# ── Lembar mana untuk peralatan / laporan ini ────────────────────────

def _jenis(device):
    return device.jenis.name.strip().upper() if device.jenis else ''


def _daftar_spek(device, kunci):
    isi = (device.spesifikasi or {}).get(kunci) or []
    return [isi] if isinstance(isi, str) else list(isi)


def untuk_perangkat(device):
    """Kode lembar menurut sensing relay; [] = bukan relay OPS.18 / belum diisi."""
    jenis = _jenis(device)
    if jenis not in JENIS_FREKUENSI + JENIS_CAMPURAN:
        return []
    sensing = [str(s).strip().lower() for s in _daftar_spek(device, 'sensing_relay')]
    kode = [k for k in FORMULIR if k in sensing]
    return kode or (['frekuensi'] if jenis in JENIS_FREKUENSI else [])


def sensing_belum_diisi(device):
    return _jenis(device) in JENIS_CAMPURAN and not untuk_perangkat(device)


def detail_lembar(maintenance, kode):
    return getattr(maintenance, FORMULIR[kode].model._meta.model_name, None)


def tersimpan(maintenance):
    """Kode lembar yang benar-benar terisi di laporan ini."""
    return [k for k in FORMULIR if detail_lembar(maintenance, k) is not None]


def untuk_form(device, maintenance=None):
    """Kode lembar yang digambar form isian.

    Laporan lama yang diisi di form Master Trip tetap disunting di form itu.
    Lembar tersimpan selalu ikut, walau sensing peralatannya sudah diganti.
    """
    kode = untuk_perangkat(device)
    if maintenance is None:
        return kode
    ada = tersimpan(maintenance)
    if not ada and getattr(maintenance, 'maintenancemastertrip', None) is not None:
        return []
    return [k for k in FORMULIR if k in ada or k in kode]


# ── Pilihan ganda ("coret yang tidak perlu") ─────────────────────────

def pisah(teks):
    """'TRAFO / LINE' → ['TRAFO', 'LINE']. 'UFR ISLAND' (form lama) = 'ISLAND'."""
    if isinstance(teks, (list, tuple)):
        return list(teks)
    bagian = [b.strip() for b in re.split(r'[/,]', teks or '')]
    return ['ISLAND' if b == 'UFR ISLAND' else b for b in bagian if b]


def pilihan_ganda(formulir, nama, tersimpan=''):
    """Pilihan baku ditambah isi lama yang tidak ada di formulir (mis. CDSAS)."""
    baku = {'fungsi': formulir.fungsi, 'target_proteksi': formulir.target}[nama]
    return [(p, p) for p in (*baku, *(x for x in pisah(tersimpan) if x not in baku))]


def nilai_awal(formulir, device):
    """Isian yang sudah diketahui dari data peralatan."""
    skema = {str(s).strip().upper() for s in _daftar_spek(device, 'skema_relay')}
    if _jenis(device) in ('UFLS', 'OFGS'):
        skema.add(_jenis(device))
    elif _jenis(device) == 'UFR ISLAND':
        skema.add('ISLAND')
    return {
        'merek': device.merk or '', 'tipe': device.type or '', 'no_seri': device.serial_number or '',
        'fungsi': PEMISAH.join(f for f in formulir.fungsi if f in skema),
    }


# ── Bahan partial ────────────────────────────────────────────────────

def susun(kode, nilai=None, form=None, *, device=None, lokasi='', waktu_lokal=None,
          pelaksana=(), ttd_nama='', ttd_gambar='', utama=True):
    """Bahan `_relay_kertas.html` untuk satu lembar.

    `nilai`: dict `nilai_tersimpan()`; {} = formulir kosong. `form`: form isian
    lembar itu. `device` mengisi merek/type/no seri yang kosong — laporan dari
    form lama tidak menyimpannya. `utama`: lembar pertama; di form hanya lembar
    ini yang memuat isian tanggal & pelaksana (satu untuk semua lembar).
    """
    f = FORMULIR[kode]
    nilai = dict(nilai or {}) if form is None else nilai_form(form)
    if form is None and device is not None:
        for nama, isi in nilai_awal(f, device).items():
            if nama != 'fungsi' and not nilai.get(nama):
                nilai[nama] = isi

    def teks(nama):
        return Sel(nama, nilai.get(nama), form)

    def pilih(nama):
        return SelPilih(nama, nilai.get(nama), f.model._meta.get_field(nama).choices, form)

    def visual(nama):
        return SelPilih(nama, nilai.get(nama), f.model._meta.get_field(nama).choices, form,
                        teks(f'{nama}_ket'))

    def ganda(nama):
        isi = nilai.get(nama)
        lama = isi if form is None else getattr(form.instance, nama)
        return SelPilih(nama, pisah(isi), pilihan_ganda(f, nama, lama), form, banyak=True)

    def tiga(pola, n):
        return [teks(nama) for nama in pola.format(n=n).split()]

    target = [(teks(nama), teks(f'selektor{n}')) for n, nama in enumerate(f.nama_target, 1)]
    bidang = {x.name for x in f.model._meta.concrete_fields}
    hari, jam = tanggal_dan_waktu(waktu_lokal)

    return {
        'isi':      form is not None,
        'form':     form,
        'utama':    utama,
        'formulir': f,
        'dokumen':  f.dokumen,
        'lokasi':   lokasi,
        'tanggal':  PEMISAH.join(x for x in (hari, jam) if x),
        'visual':   [(label, visual(nama)) for label, nama in f.visual],
        'ukur':     [(label, teks(nama), satuan) for label, nama, satuan in f.ukur],
        'merek':    teks('merek'), 'tipe': teks('tipe'), 'no_seri': teks('no_seri'),
        'rasio':    [(label, teks(a), teks(b)) for label, a, b in f.rasio],
        'vblock':   teks('vblock') if f.vblock else None,
        'target':   ganda('target_proteksi'),
        'fungsi':   ganda('fungsi'),
        # Di kertas: enam baris, dua pasang (Target, Selektor) bersebelahan.
        'tabel_target': [(*target[i], *target[i + 6]) for i in range(6)],
        'setting':  [{'label': '' if label in bidang else label,
                      'nama': teks(label) if label in bidang else None,
                      'nilai': teks(a), 'satuan': satuan, 'waktu': teks(w)}
                     for label, a, satuan, w in f.setting],
        'common':   [(tiga(f.positif, n), tiga(f.negatif, n)) for n in range(1, 8)],
        'aux':      [tiga('aux{n}_rl aux{n}_tf aux{n}_led', n) for n in range(1, f.aux + 1)],
        'kesiapan': [(n, pilih(f'dev{n}_jenis'), teks(f'dev{n}_gi'),
                      pilih(f'dev{n}_ready'), pilih(f'dev{n}_comm')) for n in range(1, 7)]
                    if f.kesiapan else [],
        'supply_dc': None if f.kesiapan else teks('supply_dc'),
        'selektor':  None if f.kesiapan else teks('selektor'),
        'catatan':  teks('catatan'),
        'pelaksana': [str(n) for n in pelaksana if n],
        'ttd_nama': ttd_nama,
        'ttd_gambar': ttd_gambar,
    }


def susun_laporan(maintenance, **bahan):
    """Semua lembar tersimpan satu laporan, siap digambar halaman lihat / PDF."""
    return [susun(k, nilai_tersimpan(detail_lembar(maintenance, k)), device=maintenance.device,
                  utama=i == 0, **bahan)
            for i, k in enumerate(tersimpan(maintenance))]
