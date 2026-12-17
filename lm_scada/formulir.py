"""Spesifikasi formulir Lead Measure SCADA — satu-satunya definisinya.

Dua formulir, bentuknya mengikuti draft baku (lm_scada/aset/lm.xlsx):

* **LM BASIC** — "Form Pengecekan Kesiapan Bay SCADA Gardu Induk". Satu
  formulir per gardu induk, isinya blok 6 baris per bay: Validitas TSD
  (6 peralatan × Panel/RCC), Akurasi TM (P/Q/V/I × Panel/RCC), Rekaman
  Kontrol PMT (Open/Close + catatan), dan Keterangan. Isian = Sesuai/Tidak/N/A.
* **CORR LM** — "Form Corrective Lead Measure SCADA". Satu formulir per
  sinyal yang ditelusuri: identitas sinyal + daftar periksa baku (bagian B–E)
  yang berlaku menurut jenis sinyal (TSD/TM/RC), status OK/NOK/N/A.

Halaman lihat, editor, validasi simpan, dan ekspor Excel semuanya membaca dari
modul ini; aturan kesimpulan/capaian di sini sama dengan rumus di draft Excel.
"""
import re
import secrets
from dataclasses import dataclass

AREA = ('Makassar', 'Palu', 'Kendari')
TEGANGAN = ('500', '150', '70', '20')

# ── LM BASIC ─────────────────────────────────────────────────────────────────

PILIHAN = ('Sesuai', 'Tidak', 'N/A')
TSD = ('PMS BUSBAR A', 'PMS BUSBAR B', 'PMS LINE', 'PMS GND', 'PMT', 'L/R')
TM = ('P', 'Q', 'V', 'I')
KONTROL = (('open', 'KONTROL OPEN'), ('close', 'KONTROL CLOSE'))
BARIS_PER_BAY = len(TSD)            # 6 baris per blok bay, seperti formulir
BLOK_MINIMAL = 6                    # formulir kertas selalu punya 6 blok bay

# Sel pilihan (Sesuai/Tidak/N/A) satu bay — 22 sel, sama dengan kolom bantu L
# di draft (5+4+4+5+2+2).
SEL_TSD = tuple(f'tsd{i}_{s}' for i in range(len(TSD)) for s in ('panel', 'rcc'))
SEL_TM = tuple(f'tm{i}_{s}' for i in range(len(TM)) for s in ('panel', 'rcc'))
SEL_KONTROL = tuple(f'kontrol_{k}' for k, _ in KONTROL)
SEL_PILIHAN = SEL_TSD + SEL_TM + SEL_KONTROL
# Sel teks bebas: catatan rekaman kontrol (I:J digabung 2 baris) dan keterangan.
SEL_TEKS = {'ket_open': 150, 'ket_close': 150}
MAKS_KETERANGAN = 500
MAKS_BAY = 40

KESIMPULAN = {
    'kosong': 'ISI NAMA BAY',
    'tidak': 'ADA KETIDAKSESUAIAN',
    'cek': 'DALAM PENGECEKAN',
    'siap': 'SIAP – semua sesuai',
}

KETERANGAN_LM = (
    '* TSD Status = kesesuaian status SCADA vs Panel → sesuai / tidak sesuai',
    '* Akurasi TM = kesesuaian nilai telemetering (P, Q, V, I) di Panel dan RCC → sesuai / tidak sesuai',
    '* Rekaman Kontrol GI = histori pengoperasian kontrol dari gardu induk (Sesuai = terekam & sesuai)',
)

# ── CORR LM ──────────────────────────────────────────────────────────────────

STATUS = ('OK', 'NOK', 'N/A')
PROTOKOL = ('IEC 104', 'IEC 101')
JENIS_SINYAL = {
    'TSD': 'TSD – Telesignaling Double: status 2-bit peralatan (Open / Close / indeterminate), '
           'dari kontak aux ke DI RTU.',
    'TM': 'TM – Telemetering: besaran analog (MW, MVAr, kV, A, Hz) dari transducer / CT-VT ke '
          'input analog RTU.',
    'RC': 'RC – Remote Control: perintah Open/Close dari Master Station lewat DO RTU, rele bantu, '
          'hingga peralatan.',
}
PILIHAN_JENIS = [(k, k) for k in JENIS_SINYAL]


@dataclass(frozen=True)
class Item:
    kode: str
    item: str
    standar: str
    berlaku: tuple

    @property
    def berlaku_teks(self):
        return ', '.join(self.berlaku)


@dataclass(frozen=True)
class Bagian:
    judul: str
    item: tuple


_S = ('TSD', 'TM', 'RC')
BAGIAN = (
    Bagian('B.  DATABASE RTU / GATEWAY SAS', (
        Item('1.1', 'Point terdaftar sesuai point list (ASDU, IOA, nama)', 'Sesuai point list', _S),
        Item('1.2', 'Tipe data & Type ID sesuai jenis sinyal', 'Sesuai spesifikasi protokol', _S),
        Item('1.3', 'Mapping modul / channel I/O di database', 'Sama dengan wiring diagram', _S),
        Item('1.4', 'Logika & polaritas (invert) status / perintah', 'Sesuai kondisi lapangan', ('TSD', 'RC')),
        Item('1.5', 'Quality flag point', 'Valid (tanpa IV / NT / SB / BL)', ('TSD', 'TM')),
        Item('1.6', 'Time-tag / SOE', 'Sesuai waktu RTU, urutan benar', ('TSD',)),
        Item('1.7', 'Scaling, range & deadband TM', 'Sesuai setting engineering', ('TM',)),
        Item('1.8', 'Parameter RC (SBO / direct, durasi pulsa, timeout)', 'Sesuai setting engineering', ('RC',)),
    )),
    Bagian('C.  WIRING INTERNAL PANEL RTU  (DI / DO / AI)', (
        Item('2.1', 'Terminal & port DI / DO / AI (modul – channel)', 'Sesuai wiring diagram', _S),
        Item('2.2', 'Tegangan common / aux modul DI', 'Sesuai rating modul DI', ('TSD',)),
        Item('2.3', 'Tegangan terminal DI saat kontak ON & OFF', 'ON ≈ common; OFF ≈ 0 V', ('TSD',)),
        Item('2.4', 'Tegangan common / supply modul DO', 'Sesuai rating modul DO', ('RC',)),
        Item('2.5', 'Kontak DO saat perintah dikirim', 'Close saat perintah, kembali Open', ('RC',)),
        Item('2.6', 'Input analog AI / transducer (mA atau V)', 'Sesuai range (mis. 4–20 mA)', ('TM',)),
        Item('2.7', 'Terminal, ferrule & label kabel', 'Kencang, bersih, berlabel', _S),
        Item('2.8', 'Fuse / MCB supply & grounding shield', 'Normal; shield ter-grounding', _S),
    )),
    Bagian('D.  CONTROL RELAY PANEL (CRP) & AUX', (
        Item('3.1', 'Kontak aux NO / NC sesuai posisi peralatan', 'Sesuai skema (52a/52b, 89a/89b)', ('TSD', 'RC')),
        Item('3.2', 'Perubahan kontak aux saat Open / Close', 'Berubah mengikuti posisi', ('TSD',)),
        Item('3.3', 'Tegangan aux / kontrol di terminal CRP', 'Sesuai rating', ('TSD', 'RC')),
        Item('3.4', 'Switch Local / Remote (L/R)', 'Posisi Remote saat uji RC', ('RC',)),
        Item('3.5', 'Rele bantu / interposing & coil perintah', 'Bekerja sesuai perintah', ('RC',)),
        Item('3.6', 'Fuse / MCB kontrol & aux CRP', 'Normal', ('TSD', 'RC')),
        Item('3.7', 'Sumber ukur TM (CT / VT / transducer)', 'Rasio & polaritas sesuai', ('TM',)),
        Item('3.8', 'Kondisi terminal CRP', 'Baik; tidak panas / korosi', _S),
    )),
    Bagian('E.  UJI FUNGSI END-TO-END', (
        Item('4.1', 'Status berubah di RTU & Master Station saat manuver', 'Sesuai posisi peralatan', ('TSD',)),
        Item('4.2', 'Nilai TM di RTU & Master Station vs nilai lapangan', 'Selisih dalam toleransi', ('TM',)),
        Item('4.3', 'Perintah RC dari Master Station tereksekusi + feedback',
             'Eksekusi sukses, feedback sesuai', ('RC',)),
    )),
)
ITEM = {it.kode: it for b in BAGIAN for it in b.item}
MAKS_TEKS_ITEM = 200
MAKS_TEMUAN = 2000

# Baris Excel templat CORR LM: judul bagian B di baris 13, item menyusul,
# lalu judul bagian berikutnya (B 13, 14–21 · C 22, 23–30 · D 31, 32–39 · E 40, 41–43).
BARIS_BAGIAN_AWAL = 13


def baris_korektif():
    """[(baris_excel, Bagian, None) untuk judul | (baris_excel, Bagian, Item)]."""
    hasil, r = [], BARIS_BAGIAN_AWAL
    for b in BAGIAN:
        hasil.append((r, b, None))
        r += 1
        for it in b.item:
            hasil.append((r, b, it))
            r += 1
    return hasil


# ── Validasi ─────────────────────────────────────────────────────────────────

class DataTidakValid(ValueError):
    """Isian tidak bisa disimpan; pesannya ditampilkan ke pengguna."""


KUNCI_RE = re.compile(r'^[a-z0-9]{4,16}$')


def kunci_baru():
    return secrets.token_hex(4)


def teks(nilai, label, maks=200):
    """Satu baris teks: spasi/ganti baris dirapatkan."""
    if nilai is None:
        return ''
    if not isinstance(nilai, (str, int, float)) or isinstance(nilai, bool):
        raise DataTidakValid(f'{label} tidak dikenali.')
    s = re.sub(r'\s+', ' ', str(nilai)).strip()
    if len(s) > maks:
        raise DataTidakValid(f'{label} maksimal {maks} karakter.')
    return s


def teks_panjang(nilai, label, maks):
    """Teks bebas berbaris (keterangan, temuan) — ganti baris dipertahankan."""
    if nilai is None:
        return ''
    if not isinstance(nilai, str):
        raise DataTidakValid(f'{label} tidak dikenali.')
    s = '\n'.join(re.sub(r'[ \t]+', ' ', b).strip() for b in nilai.replace('\r\n', '\n').split('\n'))
    s = re.sub(r'\n{3,}', '\n\n', s).strip()
    if len(s) > maks:
        raise DataTidakValid(f'{label} maksimal {maks} karakter.')
    return s


def _pilihan(nilai, sah, label):
    if nilai in (None, ''):
        return ''
    if nilai not in sah:
        raise DataTidakValid(f'{label}: isian "{nilai}" tidak dikenali (pilih {" / ".join(sah)}).')
    return nilai


# ── LM BASIC: data & aturan ──────────────────────────────────────────────────

def bay_baru(nama=''):
    b = {'kunci': kunci_baru(), 'bay': nama, 'keterangan': ''}
    b.update({s: '' for s in SEL_PILIHAN})
    b.update({s: '' for s in SEL_TEKS})
    return b


def data_lm_kosong():
    return {'bay': []}


def data_lm_dari_daftar(nama_bay):
    return {'bay': [bay_baru(n) for n in nama_bay][:MAKS_BAY]}


def daftar_bay(teks_bay):
    """Teks satu-bay-per-baris (form buat LM) → daftar nama bay unik."""
    hasil, terpakai = [], set()
    for baris in (teks_bay or '').splitlines():
        n = teks(baris, 'Nama bay', 100)
        # Kembar tanpa membedakan huruf besar/kecil — aturan yang sama dengan bersihkan_lm(),
        # kalau tidak LM yang baru dibuat tidak akan pernah bisa disimpan dari editor.
        if n and n.casefold() not in terpakai:
            terpakai.add(n.casefold())
            hasil.append(n)
    if len(hasil) > MAKS_BAY:
        raise DataTidakValid(f'Maksimal {MAKS_BAY} bay dalam satu formulir.')
    return hasil


def _bay_terisi(b):
    return any(b.get(s) for s in SEL_PILIHAN) or any(b.get(s) for s in SEL_TEKS) or b.get('keterangan')


def bersihkan_lm(data):
    """Validasi isian LM BASIC dari editor. Bay tanpa nama yang masih kosong
    dibuang; bay tanpa nama yang sudah berisi ditolak (tidak bisa dicetak)."""
    if not isinstance(data, dict) or not isinstance(data.get('bay'), list):
        raise DataTidakValid('Isian formulir tidak dikenali — muat ulang halaman.')
    daftar = data['bay']
    if len(daftar) > MAKS_BAY:
        raise DataTidakValid(f'Maksimal {MAKS_BAY} bay dalam satu formulir.')
    hasil, kunci_terpakai, nama_terpakai = [], set(), set()
    for i, b in enumerate(daftar, 1):
        if not isinstance(b, dict):
            raise DataTidakValid('Isian bay tidak dikenali — muat ulang halaman.')
        nama = teks(b.get('bay'), f'Nama bay ke-{i}', 100)
        bersih = {'bay': nama}
        for s in SEL_PILIHAN:
            bersih[s] = _pilihan(b.get(s), PILIHAN, f'Bay {nama or i}')
        for s, maks in SEL_TEKS.items():
            bersih[s] = teks(b.get(s), f'Catatan rekaman kontrol bay {nama or i}', maks)
        bersih['keterangan'] = teks_panjang(b.get('keterangan'), f'Keterangan bay {nama or i}',
                                            MAKS_KETERANGAN)
        if not nama:
            if _bay_terisi(bersih):
                raise DataTidakValid(f'Bay ke-{i} sudah diisi tapi belum diberi nama.')
            continue
        if nama.casefold() in nama_terpakai:
            raise DataTidakValid(f'Bay "{nama}" tertulis lebih dari sekali.')
        nama_terpakai.add(nama.casefold())
        kunci = b.get('kunci')
        if not isinstance(kunci, str) or not KUNCI_RE.match(kunci) or kunci in kunci_terpakai:
            kunci = kunci_baru()
        kunci_terpakai.add(kunci)
        hasil.append({'kunci': kunci, **bersih})
    return {'bay': hasil}


def ringkas_lm(data):
    """Kesimpulan + jumlah — sama dengan rumus A6/F6/I6 di draft LM BASIC.

    sesuai/tidak dihitung atas semua sel; 'kosong' hanya sel wajib bay yang
    bernama (22 sel per bay, kolom bantu L/M di draft)."""
    daftar = (data or {}).get('bay') or []
    hitung = {p: 0 for p in PILIHAN}
    bernama = kosong = 0
    for b in daftar:
        for s in SEL_PILIHAN:
            v = b.get(s) or ''
            if v in hitung:
                hitung[v] += 1
            elif b.get('bay'):
                kosong += 1
        if b.get('bay'):
            bernama += 1
    if not bernama:
        kode = 'kosong'
    elif hitung['Tidak']:
        kode = 'tidak'
    elif kosong:
        kode = 'cek'
    else:
        kode = 'siap'
    wajib = bernama * len(SEL_PILIHAN)
    return {
        'bay': bernama,
        'sesuai': hitung['Sesuai'],
        'tidak': hitung['Tidak'],
        'na': hitung['N/A'],
        'kosong': kosong,
        'wajib': wajib,
        'terisi': wajib - kosong,
        'kode': kode,
        'kesimpulan': KESIMPULAN[kode],
    }


def baris_bay(b):
    """Enam baris tampilan satu blok bay, urutan dan isi persis formulir."""
    baris = []
    for k in range(BARIS_PER_BAY):
        r = {
            'k': k,
            'tsd': TSD[k],
            'tsd_panel': b.get(f'tsd{k}_panel', ''),
            'tsd_rcc': b.get(f'tsd{k}_rcc', ''),
            'tm': TM[k] if k < len(TM) else None,
            'tm_panel': b.get(f'tm{k}_panel', '') if k < len(TM) else '',
            'tm_rcc': b.get(f'tm{k}_rcc', '') if k < len(TM) else '',
        }
        if k == 0:
            r['kontrol'] = ('KONTROL OPEN', b.get('kontrol_open', ''))
        elif k == 1:
            r['ket_kontrol'] = b.get('ket_open', '')
        elif k == 3:
            r['kontrol'] = ('KONTROL CLOSE', b.get('kontrol_close', ''))
        elif k == 4:
            r['ket_kontrol'] = b.get('ket_close', '')
        baris.append(r)
    return baris


def ketidaksesuaian(data):
    """Sel bertanda "Tidak" → bahan Corrective LM: (bay, sinyal, jenis, posisi)."""
    hasil = []
    for b in (data or {}).get('bay') or []:
        for k, nama in enumerate(TSD):
            for s, posisi in (('panel', 'Panel'), ('rcc', 'RCC')):
                if b.get(f'tsd{k}_{s}') == 'Tidak':
                    hasil.append((b['bay'], nama, 'TSD', posisi))
        for k, nama in enumerate(TM):
            for s, posisi in (('panel', 'Panel'), ('rcc', 'RCC')):
                if b.get(f'tm{k}_{s}') == 'Tidak':
                    hasil.append((b['bay'], nama, 'TM', posisi))
        for k, nama in KONTROL:
            if b.get(f'kontrol_{k}') == 'Tidak':
                hasil.append((b['bay'], nama, 'RC', 'Rekaman'))
    return hasil


# ── CORR LM: data & aturan ───────────────────────────────────────────────────

def data_korektif_kosong():
    return {'item': {}}


def berlaku(item, jenis):
    return bool(jenis) and jenis in item.berlaku


def bersihkan_korektif(data):
    """Isian daftar periksa: {'item': {kode: {hasil, status, catatan}}}."""
    if not isinstance(data, dict) or not isinstance(data.get('item'), dict):
        raise DataTidakValid('Isian daftar periksa tidak dikenali — muat ulang halaman.')
    hasil = {}
    for kode, isi in data['item'].items():
        if kode not in ITEM:
            raise DataTidakValid(f'Item {kode} tidak ada di formulir.')
        if not isinstance(isi, dict):
            raise DataTidakValid(f'Isian item {kode} tidak dikenali.')
        bersih = {
            'hasil': teks(isi.get('hasil'), f'Hasil ukur item {kode}', MAKS_TEKS_ITEM),
            'status': _pilihan(isi.get('status'), STATUS, f'Status item {kode}'),
            'catatan': teks(isi.get('catatan'), f'Catatan item {kode}', MAKS_TEKS_ITEM),
        }
        if any(bersih.values()):
            hasil[kode] = bersih
    return {'item': hasil}


def ringkas_korektif(jenis, data):
    """ITEM / OK / NOK / BELUM / CAPAIAN — sama dengan rumus A11:G11 draft CORR LM:
    hanya item yang berlaku untuk jenis sinyal; N/A dihitung sudah diperiksa."""
    isi = (data or {}).get('item') or {}
    r = {'item': 0, 'ok': 0, 'nok': 0, 'na': 0, 'belum': 0}
    for it in ITEM.values():
        if not berlaku(it, jenis):
            continue
        r['item'] += 1
        st = (isi.get(it.kode) or {}).get('status', '')
        if st == 'OK':
            r['ok'] += 1
        elif st == 'NOK':
            r['nok'] += 1
        elif st == 'N/A':
            r['na'] += 1
        else:
            r['belum'] += 1
    r['capaian'] = round((r['item'] - r['belum']) * 100 / r['item']) if r['item'] else 0
    return r


def baris_korektif_tampilan(jenis, data):
    """Baris tabel daftar periksa untuk halaman lihat/isi."""
    isi = (data or {}).get('item') or {}
    hasil = []
    for _, bagian, it in baris_korektif():
        if it is None:
            hasil.append({'judul': bagian.judul})
            continue
        nilai = isi.get(it.kode) or {}
        hasil.append({
            'item': it,
            'berlaku': berlaku(it, jenis),
            'hasil': nilai.get('hasil', ''),
            'status': nilai.get('status', ''),
            'catatan': nilai.get('catatan', ''),
        })
    return hasil
