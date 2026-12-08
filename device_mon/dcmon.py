"""
DC Monitoring — baca tabel `sys_dcmon` untuk halaman /device-mon/dc/.

Tabel ini diisi sistem lain (bukan FASOP), jadi struktur kolomnya TIDAK
dipatok di kode: semua kolom dibaca apa adanya (`SELECT *`), lalu perannya
ditebak dari nama kolom & tipe nilainya (`tebak_peran()`):

  nama   — kolom identitas baris (GI / RTU / titik / tag)
  status — kolom status teks (UP/DOWN, NORMAL/ALARM, ...)
  waktu  — kolom datetime (update terakhir)
  nilai  — kolom numerik (tegangan, arus, dsb.)

Dengan begitu kolom baru di `sys_dcmon` langsung ikut tampil tanpa ubah kode;
yang ditebak hanya pewarnaan dan kartu ringkasan.

Lokasi tabel (`DCMON_SOURCE` di .env):

  auto (bawaan) — pakai PostgreSQL FASOP kalau tabel `DCMON_TABLE` ada di sana,
                  selain itu historian MSSQL (`DCMON_MSSQL_TABLE`)
  postgres      — hanya PostgreSQL FASOP
  mssql         — hanya historian MSSQL (read-only, lewat opsis.mssql)

Nama tabel datang dari settings, bukan input pengguna, tapi tetap divalidasi
regex yang sama dengan opsis.mssql sebelum menyentuh SQL.
"""
import datetime
import decimal
import logging
import re

from django.conf import settings
from django.db import connection

logger = logging.getLogger(__name__)

BATAS_BARIS = 2000

_TABLE_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_\[\].]*$')

# Kata kunci nama kolom (huruf kapital, dicocokkan sebagai substring).
_KUNCI_NAMA   = ('NAMA', 'NAME', 'RTU', 'STATION', 'GARDU', 'LOKASI', 'SITE',
                 'PATH1', 'B1', 'ANALOG', 'POINT', 'TAG', 'DEVICE', 'PERALATAN', 'GI')
_KUNCI_STATUS = ('STATE', 'STATUS', 'KONDISI', 'ALARM')
_KUNCI_WAKTU  = ('TIME', 'DATE', 'WAKTU', 'UPDATE', 'TGL', 'TANGGAL')

# Klasifikasi nilai status teks. Angka 0/1 sengaja TIDAK ikut ditebak: di satu
# tabel 1 berarti "alarm", di tabel lain "normal".
STATUS_NORMAL   = {'UP', 'NORMAL', 'OK', 'ON', 'GOOD', 'HEALTHY', 'VALID',
                   'ONLINE', 'AMAN', 'BAIK', 'CONNECTED'}
STATUS_GANGGUAN = {'DOWN', 'ALARM', 'FAIL', 'FAILED', 'FAULT', 'OFF', 'ABNORMAL',
                   'ERROR', 'BAD', 'INVALID', 'TRIP', 'OFFLINE', 'GANGGUAN',
                   'DISCONNECTED', 'CRITICAL'}
STATUS_WARNING  = {'WARNING', 'WARN', 'WASPADA', 'MINOR'}


def nama_tabel_pg():
    return getattr(settings, 'DCMON_TABLE', 'sys_dcmon')


def nama_tabel_mssql():
    return getattr(settings, 'DCMON_MSSQL_TABLE', 'dbo.SYS_DCMON')


def mode_sumber():
    mode = (getattr(settings, 'DCMON_SOURCE', 'auto') or 'auto').strip().lower()
    return mode if mode in ('auto', 'postgres', 'mssql') else 'auto'


# ── Normalisasi nilai ──────────────────────────────────────────────────
def _nilai_json(v):
    if v is None:
        return None
    if isinstance(v, datetime.datetime):
        return v.isoformat(sep=' ', timespec='seconds')
    if isinstance(v, (datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    return str(v).strip()


def _jenis(nilai_kolom):
    """Tipe kolom dari nilai-nilainya: 'waktu' / 'angka' / 'teks' / 'kosong'."""
    ada = [v for v in nilai_kolom if v is not None]
    if not ada:
        return 'kosong'
    if all(isinstance(v, (datetime.datetime, datetime.date)) for v in ada):
        return 'waktu'
    if all(isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool) for v in ada):
        return 'angka'
    return 'teks'


def klasifikasi_status(nilai):
    """'normal' / 'gangguan' / 'warning' / 'unknown' dari satu nilai status."""
    if nilai is None:
        return 'unknown'
    s = str(nilai).strip().upper()
    if s in STATUS_NORMAL:
        return 'normal'
    if s in STATUS_GANGGUAN:
        return 'gangguan'
    if s in STATUS_WARNING:
        return 'warning'
    return 'unknown'


def _cocok(nama, kunci):
    n = nama.upper()
    return any(k == n or k in n for k in kunci)


def tebak_peran(kolom, jenis):
    """
    kolom: list nama kolom, jenis: dict nama -> jenis.
    Return dict {nama, status, waktu, nilai:[...]} — None bila tak ketemu.
    """
    teks  = [k for k in kolom if jenis.get(k) == 'teks']
    waktu = [k for k in kolom if jenis.get(k) == 'waktu']

    status = next((k for k in teks if _cocok(k, _KUNCI_STATUS)), None)
    nama = next((k for k in teks if k != status and _cocok(k, _KUNCI_NAMA)), None)
    if nama is None:
        nama = next((k for k in teks if k != status), None)
    kolom_waktu = next((k for k in waktu if _cocok(k, _KUNCI_WAKTU)), None) or \
        (waktu[0] if waktu else None)
    nilai = [k for k in kolom if jenis.get(k) == 'angka']
    return {'nama': nama, 'status': status, 'waktu': kolom_waktu, 'nilai': nilai}


# ── Pembacaan ──────────────────────────────────────────────────────────
def _tabel_pg_ada(nama):
    try:
        daftar = connection.introspection.table_names()
    except Exception as e:   # pragma: no cover — DB bermasalah
        logger.error('dcmon: gagal membaca daftar tabel: %s', e)
        return None
    for t in daftar:
        if t.lower() == nama.lower():
            return t
    return None


def _baca_pg(tabel):
    with connection.cursor() as cur:
        cur.execute(
            f'SELECT * FROM {connection.ops.quote_name(tabel)} LIMIT %s',
            [BATAS_BARIS],
        )
        kolom = [d[0] for d in cur.description]
        baris = cur.fetchall()
    return kolom, [list(r) for r in baris]


def _baca_mssql(tabel):
    from opsis import mssql
    if not getattr(settings, 'MSSQL_HOST', ''):
        raise ConnectionError('MSSQL_HOST belum diatur di .env.')
    conn = mssql._get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT TOP {BATAS_BARIS} * FROM {tabel} WITH (NOLOCK)')
        kolom = [d[0] for d in cur.description]
        baris = [list(r) for r in cur.fetchall()]
    finally:
        conn.close()
    return kolom, baris


def baca_dcmon():
    """
    Baca seluruh isi tabel DC Monitoring.

    Tidak pernah melempar exception — kegagalan dikembalikan sebagai `error`
    supaya halaman bisa menjelaskan kenapa kosong.
    """
    hasil = {
        'ok': False, 'sumber': None, 'tabel': None, 'error': None,
        'kolom': [], 'jenis': {}, 'peran': {}, 'baris': [],
        'ringkasan': {'total': 0, 'normal': 0, 'gangguan': 0, 'warning': 0,
                      'unknown': 0, 'update_terakhir': None},
        'terpotong': False,
    }
    mode = mode_sumber()
    kolom, baris = None, None

    try:
        if mode in ('auto', 'postgres'):
            tabel = _tabel_pg_ada(nama_tabel_pg())
            if tabel:
                kolom, baris = _baca_pg(tabel)
                hasil['sumber'], hasil['tabel'] = 'PostgreSQL FASOP', tabel
            elif mode == 'postgres':
                raise LookupError(
                    f'Tabel "{nama_tabel_pg()}" tidak ditemukan di database FASOP.')

        if kolom is None:
            tabel = nama_tabel_mssql()
            if not _TABLE_RE.match(tabel or ''):
                raise ValueError(f'Nama tabel DCMON_MSSQL_TABLE tidak sah: {tabel!r}')
            hasil['sumber'], hasil['tabel'] = 'Historian MSSQL', tabel
            kolom, baris = _baca_mssql(tabel)
    except Exception as e:
        logger.error('dcmon: gagal membaca %s: %s', hasil['tabel'] or nama_tabel_pg(), e)
        hasil['error'] = str(e) or e.__class__.__name__
        return hasil

    jenis = {k: _jenis([r[i] for r in baris]) for i, k in enumerate(kolom)}
    peran = tebak_peran(kolom, jenis)
    i_status = kolom.index(peran['status']) if peran['status'] else None
    i_waktu  = kolom.index(peran['waktu']) if peran['waktu'] else None

    ringkasan = hasil['ringkasan']
    terakhir = None
    data = []
    for r in baris:
        kelas = klasifikasi_status(r[i_status]) if i_status is not None else 'unknown'
        ringkasan[kelas] += 1
        if i_waktu is not None and isinstance(r[i_waktu], datetime.datetime):
            if terakhir is None or r[i_waktu] > terakhir:
                terakhir = r[i_waktu]
        data.append({'kelas': kelas, 'sel': [_nilai_json(v) for v in r]})

    ringkasan['total'] = len(data)
    ringkasan['update_terakhir'] = _nilai_json(terakhir)
    hasil.update({
        'ok': True, 'kolom': kolom, 'jenis': jenis, 'peran': peran,
        'baris': data, 'terpotong': len(data) >= BATAS_BARIS,
    })
    return hasil
