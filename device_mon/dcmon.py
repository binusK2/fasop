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

Bentuk isi yang sebenarnya (contoh dari pengguna, Des 2026): satu titik ukur
per baris — `<id>, <nama titik>, <nilai>` — dengan nama titik berpola
`<GI>_RECTIF<n>_<VDC|IDC><k>`, mis. `TELLO5_RECTIF1_VDC1  53.77`.
`kelompokkan_rectifier()` mengurai pola itu jadi satu baris per (GI,
rectifier). Arti yang dikonfirmasi pengguna: **VDC1 = tegangan baterai,
VDC2 = tegangan beban**. VDC3 dan IDC1..3 belum dikonfirmasi, jadi labelnya
dibiarkan netral (nama titiknya sendiri).

Status rectifier dihitung di sini (Python), bukan di JavaScript, dari ambang
batas per besaran yang diatur di site admin (`device_mon.AmbangDcmon`):
  gangguan — semua nilai 0 (rectifier tidak terbaca/mati), atau ada besaran
             yang mencapai batas minimum/maksimum (zona merah gauge)
  warning  — ada besaran di luar rentang aman
  normal   — semua besaran yang punya ambang berada di rentang aman
  unknown  — tidak ada satu pun besaran ber-ambang yang terbaca
Rectifier mengambil status TERBURUK dari besaran-besarannya.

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


# ── Rectifier: <GI>_RECTIF<n>_<VDC|IDC><k> ─────────────────────────────
POLA_TITIK = re.compile(r'^\s*([A-Za-z0-9]+)_(RECTIF\d+)_((?:VDC|IDC)\d+)\s*$', re.IGNORECASE)

LABEL_BESARAN = {
    'VDC1': 'V Baterai',
    'VDC2': 'V Beban',
}

_KUNCI_NILAI = ('VALUE', 'NILAI', 'VAL')


def _angka(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float, decimal.Decimal)):
        return float(v)
    try:
        return float(str(v).strip().replace(',', '.'))
    except ValueError:
        return None


def kolom_titik_dan_nilai(kolom, baris):
    """
    (indeks kolom nama titik, indeks kolom nilai) atau (None, None).

    Kolom titik = kolom yang mayoritas isinya cocok POLA_TITIK. Kolom nilai =
    kolom bernama VALUE/NILAI kalau ada, selain itu kolom numerik terakhir
    selain kolom titik (kolom pertama biasanya ID baris).
    """
    if not baris:
        return None, None
    i_titik = None
    for i in range(len(kolom)):
        cocok = sum(1 for r in baris if isinstance(r[i], str) and POLA_TITIK.match(r[i]))
        if cocok and cocok >= len(baris) / 2:
            i_titik = i
            break
    if i_titik is None:
        return None, None

    kandidat = [i for i in range(len(kolom)) if i != i_titik]
    for i in kandidat:
        if kolom[i].upper() in _KUNCI_NILAI:
            return i_titik, i
    numerik = [i for i in kandidat
               if all(_angka(r[i]) is not None for r in baris if r[i] is not None)
               and any(r[i] is not None for r in baris)]
    if not numerik:
        return i_titik, None
    # Kolom ID biasanya paling kiri; ambil numerik paling kanan.
    return i_titik, numerik[-1]


BOBOT_STATUS = {'gangguan': 0, 'warning': 1, 'unknown': 2, 'normal': 3}


def info_besaran(kode, peta=None):
    """Label, satuan, skala gauge & ambang satu besaran — dari admin bila ada."""
    peta = _peta_ambang() if peta is None else peta
    a = peta.get(kode)
    if a is not None:
        return a.sebagai_dict()
    return {'kode': kode, 'label': LABEL_BESARAN.get(kode, kode),
            'satuan': 'A' if kode.startswith('IDC') else 'V', 'gauge': False,
            'polos': kode.startswith('IDC'),
            'skala_min': 0, 'skala_maks': 60, 'batas_min': None, 'aman_min': None,
            'aman_maks': None, 'batas_maks': None}


def _peta_ambang():
    from .models import AmbangDcmon
    return AmbangDcmon.peta()


def status_rectifier(nilai, peta=None):
    """
    (kelas, alasan) dari dict besaran -> angka satu rectifier.

    Aturan per besaran ada di `AmbangDcmon.status_nilai()` — sama dengan zona
    warna gauge. Yang terburuk menang; alasan menyebut semua besaran bermasalah.
    """
    angka = [v for v in nilai.values() if v is not None]
    if angka and all(v == 0 for v in angka):
        return 'gangguan', 'Semua titik bernilai 0 (rectifier tidak terbaca / mati)'
    peta = _peta_ambang() if peta is None else peta
    hasil = []
    for kode, a in peta.items():
        if kode not in nilai:
            continue
        kelas, alasan = a.status_nilai(nilai[kode])
        if kelas:
            hasil.append((kelas, alasan))
    if not hasil:
        return 'unknown', 'Belum ada ambang batas untuk titik rectifier ini (atur di site admin)'
    terburuk = min(hasil, key=lambda x: BOBOT_STATUS[x[0]])[0]
    alasan = '; '.join(a for k, a in hasil if k == terburuk and a)
    return terburuk, alasan


def kelompokkan_rectifier(kolom, baris):
    """
    Urai baris titik ukur jadi daftar rectifier.

    Return dict {aktif, besaran, rectifier:[...], lain:int}. `aktif` False
    bila kolom titik/nilai tidak ditemukan — halaman lalu jatuh ke tabel mentah.
    """
    i_titik, i_nilai = kolom_titik_dan_nilai(kolom, baris)
    if i_titik is None or i_nilai is None:
        return {'aktif': False, 'besaran': [], 'rectifier': [], 'lain': len(baris),
                'kolom_titik': None, 'kolom_nilai': None}

    grup = {}
    besaran = set()
    lain = 0
    for r in baris:
        m = POLA_TITIK.match(r[i_titik]) if isinstance(r[i_titik], str) else None
        if not m:
            lain += 1
            continue
        gi, rect, bes = m.group(1).upper(), m.group(2).upper(), m.group(3).upper()
        besaran.add(bes)
        grup.setdefault((gi, rect), {})[bes] = _angka(r[i_nilai])

    def _urut_besaran(b):
        return (0 if b.startswith('VDC') else 1, int(re.sub(r'\D', '', b) or 0))

    peta = _peta_ambang()
    daftar = []
    for (gi, rect), nilai in sorted(grup.items()):
        kelas, alasan = status_rectifier(nilai, peta)
        # Warna jarum tiap gauge — aturan yang sama dengan status rectifier.
        per_besaran = {k: (peta[k].status_nilai(v)[0] if k in peta else None)
                       for k, v in nilai.items()}
        daftar.append({'gi': gi, 'rectifier': rect, 'nilai': nilai,
                       'kelas': kelas, 'alasan': alasan, 'kelas_besaran': per_besaran})
    urut = sorted(besaran, key=lambda b: (peta[b].urutan if b in peta else 999,
                                          _urut_besaran(b)))
    return {
        'aktif': True,
        'besaran': [info_besaran(b, peta) for b in urut],
        'rectifier': daftar,
        'lain': lain,
        'kolom_titik': kolom[i_titik],
        'kolom_nilai': kolom[i_nilai],
    }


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


def baca_mentah(info=None):
    """
    (kolom, baris) isi tabel sys_dcmon menurut `DCMON_SOURCE`.

    Satu-satunya tempat aturan lokasi tabel — dipakai halaman (`baca_dcmon`)
    DAN cron riwayat (`collect_dcmon`), supaya keduanya tidak pernah membaca
    tabel yang berbeda. `info` (dict) diisi 'sumber' & 'tabel' yang dipakai.
    Melempar exception bila gagal.
    """
    info = {} if info is None else info
    mode = mode_sumber()
    if mode in ('auto', 'postgres'):
        tabel = _tabel_pg_ada(nama_tabel_pg())
        if tabel:
            info['sumber'], info['tabel'] = 'PostgreSQL FASOP', tabel
            return _baca_pg(tabel)
        if mode == 'postgres':
            raise LookupError(
                f'Tabel "{nama_tabel_pg()}" tidak ditemukan di database FASOP.')

    tabel = nama_tabel_mssql()
    if not _TABLE_RE.match(tabel or ''):
        raise ValueError(f'Nama tabel DCMON_MSSQL_TABLE tidak sah: {tabel!r}')
    info['sumber'], info['tabel'] = 'Historian MSSQL', tabel
    return _baca_mssql(tabel)


REFRESH_DETIK_BAWAAN = 5
REFRESH_DETIK_MIN = 2


def refresh_detik():
    """Interval auto-refresh halaman DC Monitoring (DCMON_REFRESH_DETIK, min 2)."""
    try:
        n = int(getattr(settings, 'DCMON_REFRESH_DETIK', REFRESH_DETIK_BAWAAN))
    except (TypeError, ValueError):
        n = REFRESH_DETIK_BAWAAN
    return max(REFRESH_DETIK_MIN, n)


def baca_dcmon_cached():
    """
    `baca_dcmon()` lewat cache singkat per worker (`opsis.cache`).

    Halaman dipoll tiap beberapa detik oleh setiap penonton; tanpa cache tiap
    tab menembak MSSQL sendiri. TTL-nya sedikit di bawah interval refresh,
    jadi satu worker paling banyak membaca tabel sekali per interval berapa
    pun jumlah tab yang terbuka, dan angka di layar tetap baru tiap refresh.
    """
    from opsis.cache import nilai_cached
    ttl = max(1.0, refresh_detik() - 1.0)
    hasil = nilai_cached('dcmon', baca_dcmon, ttl=ttl)
    # None = thread lain sedang membaca untuk pertama kalinya di worker ini.
    return hasil if hasil is not None else baca_dcmon()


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
        'rect': {'aktif': False, 'besaran': [], 'rectifier': [], 'lain': 0},
    }
    try:
        kolom, baris = baca_mentah(hasil)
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

    rect = kelompokkan_rectifier(kolom, baris)
    if rect['aktif']:
        # Kartu ringkasan menghitung RECTIFIER, bukan baris titik ukur.
        for k in ('normal', 'gangguan', 'warning', 'unknown'):
            ringkasan[k] = sum(1 for x in rect['rectifier'] if x['kelas'] == k)
        ringkasan['total'] = len(rect['rectifier'])
        ringkasan['jumlah_gi'] = len({x['gi'] for x in rect['rectifier']})

    hasil.update({
        'ok': True, 'kolom': kolom, 'jenis': jenis, 'peran': peran,
        'baris': data, 'terpotong': len(data) >= BATAS_BARIS, 'rect': rect,
    })
    return hasil


# ── Riwayat (SnapDcmon) ────────────────────────────────────────────────
RETENSI_HARI_BAWAAN = 30
MAKS_JAM_RIWAYAT = 24 * 7
MAKS_TITIK_GRAFIK = 720     # titik per seri; rentang panjang dirata-rata per ember


def urai_titik(nama):
    """(gi, rectifier, besaran) dari nama titik, atau ('', '', '') bila tak berpola."""
    m = POLA_TITIK.match(nama) if isinstance(nama, str) else None
    if not m:
        return '', '', ''
    return m.group(1).upper(), m.group(2).upper(), m.group(3).upper()


def retensi_hari():
    try:
        return max(1, int(getattr(settings, 'DCMON_RETENSI_HARI', RETENSI_HARI_BAWAAN)))
    except (TypeError, ValueError):
        return RETENSI_HARI_BAWAAN


def titik_dan_nilai(kolom, baris):
    """
    [(nama titik, nilai float|None), ...] dari isi mentah sys_dcmon.

    Melempar LookupError bila kolom titik/nilai tidak bisa ditentukan —
    lebih baik cron gagal bersuara daripada diam-diam menyimpan nol baris.
    """
    i_titik, i_nilai = kolom_titik_dan_nilai(kolom, baris)
    if i_titik is None or i_nilai is None:
        raise LookupError(
            'Kolom nama titik (pola GI_RECTIFn_VDC/IDC) atau kolom nilai tidak '
            f'ditemukan di sys_dcmon. Kolom yang ada: {", ".join(map(str, kolom))}')
    hasil, sudah = [], set()
    for r in baris:
        nama = r[i_titik]
        if not isinstance(nama, str) or not nama.strip():
            continue
        nama = nama.strip().upper()
        if nama in sudah:           # titik kembar: pakai yang pertama
            continue
        sudah.add(nama)
        hasil.append((nama, _angka(r[i_nilai])))
    return hasil


def simpan_riwayat(pasangan, waktu):
    """
    Tulis satu putaran snapshot. `waktu` di-floor ke menit; titik yang sudah
    tercatat di menit yang sama dilewati (cron yang terpanggil dua kali dalam
    semenit tidak menggandakan baris). Return jumlah baris yang dikirim.
    """
    from .models import SnapDcmon
    waktu = waktu.replace(second=0, microsecond=0)
    objek = []
    for nama, nilai in pasangan:
        gi, rect, bes = urai_titik(nama)
        objek.append(SnapDcmon(titik=nama[:100], gi=gi, rectifier=rect, besaran=bes,
                               waktu=waktu, nilai=nilai))
    SnapDcmon.objects.bulk_create(objek, batch_size=1000, ignore_conflicts=True)
    return len(objek)


def hapus_riwayat_lama(sekarang):
    from .models import SnapDcmon
    batas = sekarang - datetime.timedelta(days=retensi_hari())
    jumlah, _ = SnapDcmon.objects.filter(waktu__lt=batas).delete()
    return jumlah


def _urut_besaran(b):
    return (0 if b.startswith('VDC') else 1, int(re.sub(r'\D', '', b) or 0))


def riwayat_rectifier(gi, rectifier, jam, sekarang):
    """
    Deret riwayat satu rectifier untuk grafik.

    Rentang lebih dari MAKS_TITIK_GRAFIK menit dirata-rata per ember
    (`ember_menit`) supaya grafik 7 hari tidak mengirim 10 ribu titik per seri.
    Celah lebih dari 3 ember diberi titik `None` sehingga garisnya putus —
    tidak mengarang angka di menit yang tidak pernah tercatat.
    """
    from .models import SnapDcmon
    jam = max(1, min(int(jam), MAKS_JAM_RIWAYAT))
    akhir = sekarang
    awal = akhir - datetime.timedelta(hours=jam)
    ember = max(1, -(-jam * 60 // MAKS_TITIK_GRAFIK))
    ember_detik = ember * 60

    baris = (SnapDcmon.objects
             .filter(gi=gi.upper(), rectifier=rectifier.upper(),
                     waktu__gte=awal, waktu__lt=akhir)
             .order_by('waktu')
             .values_list('besaran', 'waktu', 'nilai'))

    kumpul = {}      # besaran -> {ember_ts: [jumlah, n]}
    for bes, waktu, nilai in baris:
        d = kumpul.setdefault(bes, {})
        if nilai is None:
            continue
        ts = int(waktu.timestamp()) // ember_detik * ember_detik
        e = d.setdefault(ts, [0.0, 0])
        e[0] += nilai
        e[1] += 1

    seri = {}
    for bes, d in kumpul.items():
        titik, sebelum = [], None
        for ts in sorted(d):
            if sebelum is not None and ts - sebelum > 3 * ember_detik:
                titik.append([(sebelum + ember_detik) * 1000, None])
            jumlah, n = d[ts]
            titik.append([ts * 1000, round(jumlah / n, 3)])
            sebelum = ts
        seri[bes] = titik

    peta = _peta_ambang()
    urut = sorted(kumpul, key=lambda b: (peta[b].urutan if b in peta else 999,
                                         _urut_besaran(b)))
    return {
        'gi': gi.upper(), 'rectifier': rectifier.upper(), 'jam': jam,
        'ember_menit': ember,
        'awal': int(awal.timestamp() * 1000), 'akhir': int(akhir.timestamp() * 1000),
        'besaran': [info_besaran(b, peta) for b in urut],
        'seri': seri,
        'retensi_hari': retensi_hari(),
    }
