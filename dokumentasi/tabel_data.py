"""
dokumentasi/tabel_data.py — logika Tabel Data (tabel dinamis di menu Dokumentasi).

Satu bentuk data dipakai di mana-mana, disebut "isi":

    {
      'judul': str, 'deskripsi': str,
      'kolom': [{'kunci', 'nama', 'kelompok', 'duplikat'}, ...],
      'baris': [{'kunci', 'sel': [teks per kolom, urut sama dengan 'kolom']}, ...],
    }

Payload editor, salinan revisi, tampilan halaman, dan ekspor Excel memakai
bentuk yang sama — jadi aturan duplikat, urutan, dan pembersihan teks hanya
ditulis SEKALI di modul ini. Jangan menyalinnya ke JavaScript template.
"""
import csv
import datetime
import io
import re
import secrets
from collections import defaultdict

from django.db import transaction

MAKS_KOLOM = 60
MAKS_BARIS = 5000
MAKS_BARIS_BARU = 500          # jumlah baris kosong saat membuat tabel baru
MAKS_SEL = 1000                # karakter per sel
MAKS_REVISI = 30               # revisi yang disimpan per tabel
MAKS_UNGGAH = 10 * 1024 * 1024
BARIS_CARI_HEADER = 20         # header Excel dicari di N baris pertama

KUNCI_RE = re.compile(r'^[a-z0-9]{4,16}$')
DUPLIKAT_SAH = ('', 'kolom', 'gabungan')


class IsiTidakValid(ValueError):
    """Pesan error-nya ditampilkan apa adanya ke pengguna."""


class Bentrok(Exception):
    """Tabel sudah disimpan orang lain sejak halaman editor dibuka."""

    def __init__(self, tabel):
        super().__init__('versi tabel berubah')
        self.tabel = tabel


def buat_kunci():
    return secrets.token_hex(5)


def _teks(nilai, maks):
    """Sel selalu SATU baris teks. Ganti baris di-Excel jadi spasi: kotak isian
    editor (input) membuang ganti baris diam-diam, jadi kalau dibiarkan,
    membuka lalu menyimpan tabel saja sudah mengubah isinya."""
    if nilai is None:
        return ''
    if isinstance(nilai, bool) or not isinstance(nilai, (str, int, float)):
        raise IsiTidakValid('Isi sel harus berupa teks.')
    return ' '.join(str(nilai).split())[:maks]


# ── Validasi payload ─────────────────────────────────────────────────────────

def bersihkan_isi(data):
    """Payload mentah (JSON editor / revisi) → isi yang sudah bersih.
    Melempar IsiTidakValid dengan pesan yang bisa ditampilkan."""
    if not isinstance(data, dict):
        raise IsiTidakValid('Format data tidak dikenali.')

    judul = _teks(data.get('judul'), 200)
    if not judul:
        raise IsiTidakValid('Judul tabel wajib diisi.')
    deskripsi = data.get('deskripsi') or ''
    if not isinstance(deskripsi, str):
        raise IsiTidakValid('Deskripsi harus berupa teks.')
    deskripsi = deskripsi.replace('\r\n', '\n').strip()[:2000]

    kolom_mentah = data.get('kolom')
    if not isinstance(kolom_mentah, list) or not kolom_mentah:
        raise IsiTidakValid('Tabel harus punya minimal satu kolom.')
    if len(kolom_mentah) > MAKS_KOLOM:
        raise IsiTidakValid(f'Maksimal {MAKS_KOLOM} kolom per tabel.')

    kolom, terpakai = [], set()
    for i, k in enumerate(kolom_mentah, 1):
        if not isinstance(k, dict):
            raise IsiTidakValid(f'Kolom ke-{i} tidak valid.')
        kunci = k.get('kunci')
        if not isinstance(kunci, str) or not KUNCI_RE.match(kunci) or kunci in terpakai:
            raise IsiTidakValid(f'Kunci kolom ke-{i} tidak valid.')
        terpakai.add(kunci)
        duplikat = k.get('duplikat') or ''
        if duplikat not in DUPLIKAT_SAH:
            raise IsiTidakValid(f'Penanda duplikat kolom ke-{i} tidak dikenal.')
        kolom.append({
            'kunci':    kunci,
            'nama':     _teks(k.get('nama'), 150) or f'Kolom {i}',
            'kelompok': _teks(k.get('kelompok'), 100),
            'duplikat': duplikat,
        })

    baris_mentah = data.get('baris') or []
    if not isinstance(baris_mentah, list):
        raise IsiTidakValid('Daftar baris tidak valid.')
    if len(baris_mentah) > MAKS_BARIS:
        raise IsiTidakValid(f'Maksimal {MAKS_BARIS} baris per tabel.')

    n_kolom = len(kolom)
    baris, terpakai = [], set()
    for j, b in enumerate(baris_mentah, 1):
        if not isinstance(b, dict):
            raise IsiTidakValid(f'Baris ke-{j} tidak valid.')
        kunci = b.get('kunci')
        if not isinstance(kunci, str) or not KUNCI_RE.match(kunci) or kunci in terpakai:
            raise IsiTidakValid(f'Kunci baris ke-{j} tidak valid.')
        terpakai.add(kunci)
        sel = b.get('sel') or []
        if not isinstance(sel, list) or len(sel) > n_kolom:
            raise IsiTidakValid(f'Jumlah sel baris ke-{j} tidak cocok dengan jumlah kolom.')
        sel = [_teks(v, MAKS_SEL) for v in sel] + [''] * (n_kolom - len(sel))
        baris.append({'kunci': kunci, 'sel': sel})

    return {'judul': judul, 'deskripsi': deskripsi, 'kolom': kolom, 'baris': baris}


def isi_kosong(judul, deskripsi, n_kolom, n_baris):
    """Tabel baru 'berapa kolom, berapa baris' — semua sel kosong."""
    kolom = [{'kunci': buat_kunci(), 'nama': f'Kolom {i}', 'kelompok': '', 'duplikat': ''}
             for i in range(1, n_kolom + 1)]
    baris = [{'kunci': buat_kunci(), 'sel': [''] * n_kolom} for _ in range(n_baris)]
    return bersihkan_isi({'judul': judul, 'deskripsi': deskripsi, 'kolom': kolom, 'baris': baris})


# ── Baca & simpan ────────────────────────────────────────────────────────────

def snapshot(tabel):
    """Isi tabel di database dalam bentuk 'isi'."""
    kolom = list(tabel.kolom.all())
    kunci = [k.kunci for k in kolom]
    return {
        'judul': tabel.judul,
        'deskripsi': tabel.deskripsi,
        'kolom': [{'kunci': k.kunci, 'nama': k.nama, 'kelompok': k.kelompok,
                   'duplikat': k.duplikat} for k in kolom],
        'baris': [{'kunci': b.kunci, 'sel': [str(b.nilai.get(k, '')) for k in kunci]}
                  for b in tabel.baris.all()],
    }


def ringkas_perubahan(lama, baru):
    """Daftar kalimat pendek tentang apa yang berubah. Kosong = tidak ada."""
    hasil = []
    if lama['judul'] != baru['judul']:
        hasil.append('judul diubah')
    if lama['deskripsi'] != baru['deskripsi']:
        hasil.append('deskripsi diubah')

    k_lama = {k['kunci']: k for k in lama['kolom']}
    k_baru = {k['kunci']: k for k in baru['kolom']}
    tambah = [k['nama'] for k in baru['kolom'] if k['kunci'] not in k_lama]
    hapus = [k['nama'] for k in lama['kolom'] if k['kunci'] not in k_baru]
    if tambah:
        hasil.append(f'+{len(tambah)} kolom ({", ".join(tambah[:3])}{"…" if len(tambah) > 3 else ""})')
    if hapus:
        hasil.append(f'−{len(hapus)} kolom ({", ".join(hapus[:3])}{"…" if len(hapus) > 3 else ""})')
    sama = [kk for kk in k_baru if kk in k_lama]
    for kk in sama:
        if k_lama[kk]['nama'] != k_baru[kk]['nama']:
            hasil.append(f'kolom "{k_lama[kk]["nama"]}" → "{k_baru[kk]["nama"]}"')
    if any((k_lama[kk]['kelompok'], k_lama[kk]['duplikat'])
           != (k_baru[kk]['kelompok'], k_baru[kk]['duplikat']) for kk in sama):
        hasil.append('pengaturan kolom diubah')
    if [kk for kk in (k['kunci'] for k in lama['kolom']) if kk in k_baru] != sama:
        hasil.append('urutan kolom diubah')

    i_lama = {k['kunci']: i for i, k in enumerate(lama['kolom'])}
    i_baru = {k['kunci']: i for i, k in enumerate(baru['kolom'])}
    b_lama = {b['kunci']: b for b in lama['baris']}
    b_baru = {b['kunci']: b for b in baru['baris']}
    n_tambah = sum(1 for kk in b_baru if kk not in b_lama)
    n_hapus = sum(1 for kk in b_lama if kk not in b_baru)
    n_ubah = 0
    for kk, b in b_baru.items():
        if kk not in b_lama:
            continue
        lm = b_lama[kk]['sel']
        if any(lm[i_lama[kol]] != b['sel'][i_baru[kol]] for kol in sama):
            n_ubah += 1
    if n_tambah:
        hasil.append(f'+{n_tambah} baris')
    if n_hapus:
        hasil.append(f'−{n_hapus} baris')
    if n_ubah:
        hasil.append(f'{n_ubah} baris diubah')
    urut_lama = [b['kunci'] for b in lama['baris'] if b['kunci'] in b_baru]
    urut_baru = [b['kunci'] for b in baru['baris'] if b['kunci'] in b_lama]
    if urut_lama != urut_baru:
        hasil.append('urutan baris diubah')
    return hasil


def terapkan(tabel, isi, user, versi_dasar=None, ringkasan=None):
    """Simpan `isi` (sudah lewat bersihkan_isi) ke tabel.

    versi_dasar — versi yang dilihat editor saat dibuka; kalau berbeda dengan
    versi di database, Bentrok dilempar dan TIDAK ada yang disimpan. Tanpa ini,
    dua orang yang mengedit bersamaan saling menimpa tanpa tahu.

    Mengembalikan (ringkasan, berubah). Tanpa perubahan apa pun tidak ada versi
    baru maupun revisi — kalau tidak, riwayat penuh entri kosong tiap tombol
    Simpan ditekan."""
    from .models import BarisTabel, KolomTabel, RevisiTabel, TabelData

    with transaction.atomic():
        t = TabelData.objects.select_for_update().get(pk=tabel.pk)
        if versi_dasar is not None and t.versi != versi_dasar:
            raise Bentrok(t)

        perubahan = ringkas_perubahan(snapshot(t), isi)
        if not perubahan and t.versi > 0:   # versi 0 = tabel yang baru dibuat
            return '', False

        # Kolom
        lama = {k.kunci: k for k in t.kolom.all()}
        baru, ubah = [], []
        for i, k in enumerate(isi['kolom']):
            obj = lama.pop(k['kunci'], None)
            nilai = (k['nama'], k['kelompok'], k['duplikat'], i)
            if obj is None:
                baru.append(KolomTabel(tabel=t, kunci=k['kunci'], nama=k['nama'],
                                       kelompok=k['kelompok'], duplikat=k['duplikat'], urutan=i))
            elif (obj.nama, obj.kelompok, obj.duplikat, obj.urutan) != nilai:
                obj.nama, obj.kelompok, obj.duplikat, obj.urutan = nilai
                ubah.append(obj)
        if lama:
            KolomTabel.objects.filter(pk__in=[o.pk for o in lama.values()]).delete()
        KolomTabel.objects.bulk_create(baru)
        KolomTabel.objects.bulk_update(ubah, ['nama', 'kelompok', 'duplikat', 'urutan'])

        # Baris — sel kosong tidak disimpan; kunci kolom yang sudah dihapus
        # ikut hilang dari JSON baris karena `nilai` dirakit ulang dari kolom kini.
        kunci_kolom = [k['kunci'] for k in isi['kolom']]
        lama = {b.kunci: b for b in t.baris.all()}
        baru, ubah = [], []
        for i, b in enumerate(isi['baris']):
            nilai = {kk: v for kk, v in zip(kunci_kolom, b['sel']) if v != ''}
            obj = lama.pop(b['kunci'], None)
            if obj is None:
                baru.append(BarisTabel(tabel=t, kunci=b['kunci'], urutan=i, nilai=nilai))
            elif obj.nilai != nilai or obj.urutan != i:
                obj.nilai, obj.urutan = nilai, i
                ubah.append(obj)
        if lama:
            BarisTabel.objects.filter(pk__in=[o.pk for o in lama.values()]).delete()
        BarisTabel.objects.bulk_create(baru, batch_size=500)
        BarisTabel.objects.bulk_update(ubah, ['nilai', 'urutan'], batch_size=500)

        t.judul = isi['judul']
        t.deskripsi = isi['deskripsi']
        t.versi += 1
        t.updated_by = user
        t.save()

        teks = (ringkasan or '; '.join(perubahan))[:255]
        RevisiTabel.objects.create(
            tabel=t, versi=t.versi, isi=isi, ringkasan=teks, dibuat_oleh=user,
            jumlah_kolom=len(isi['kolom']), jumlah_baris=len(isi['baris']),
        )
        lewat = list(RevisiTabel.objects.filter(tabel=t).order_by('-versi')
                     .values_list('pk', flat=True)[MAKS_REVISI:])
        if lewat:
            RevisiTabel.objects.filter(pk__in=lewat).delete()

    tabel.refresh_from_db()
    return teks, True


def buat_tabel(isi, user, ringkasan='Tabel dibuat'):
    from .models import TabelData

    with transaction.atomic():
        t = TabelData.objects.create(judul=isi['judul'], deskripsi=isi['deskripsi'], versi=0,
                                     created_by=user, updated_by=user)
        terapkan(t, isi, user, ringkasan=ringkasan)
    return t


# ── Duplikat, urutan, tampilan ───────────────────────────────────────────────

def _norm(v):
    return ' '.join(v.split()).casefold()


def tandai_duplikat(isi):
    """{(indeks_baris, indeks_kolom): 'merah'|'oranye'} + jumlah baris tiap warna.

    - Kolom 'kolom' (oranye): nilai yang sama muncul di lebih dari satu baris.
    - Kolom 'gabungan' (merah): KOMBINASI semua kolom bertanda merah sama —
      mis. IP + Port. IP serial server yang sama dengan port berbeda bukan
      bentrok; menandai kolom IP sendirian akan salah alarm, persis seperti
      spreadsheet lama.
    Sel kosong tidak pernah dianggap duplikat."""
    kolom, baris = isi['kolom'], isi['baris']
    penanda = {}

    for i, k in enumerate(kolom):
        if k['duplikat'] != 'kolom':
            continue
        grup = defaultdict(list)
        for r, b in enumerate(baris):
            v = _norm(b['sel'][i])
            if v:
                grup[v].append(r)
        for rs in grup.values():
            if len(rs) > 1:
                for r in rs:
                    penanda[(r, i)] = 'oranye'

    gabungan = [i for i, k in enumerate(kolom) if k['duplikat'] == 'gabungan']
    if gabungan:
        grup = defaultdict(list)
        for r, b in enumerate(baris):
            kunci = tuple(_norm(b['sel'][i]) for i in gabungan)
            if any(kunci):
                grup[kunci].append(r)
        for rs in grup.values():
            if len(rs) > 1:
                for r in rs:
                    for i in gabungan:
                        penanda[(r, i)] = 'merah'

    jumlah = {
        'merah': len({r for (r, _), w in penanda.items() if w == 'merah'}),
        'oranye': len({r for (r, _), w in penanda.items() if w == 'oranye'}),
    }
    return penanda, jumlah


_IPV4 = re.compile(r'^\d{1,3}(?:\.\d{1,3}){3}$')
_ANGKA = re.compile(r'^[-+]?\d+(?:[.,]\d+)?$')


def kunci_urut(v):
    """Urutan alami: IP per oktet (200.40.1.9 sebelum 200.40.1.61), angka
    sebagai angka (9 sebelum 10), sisanya teks tanpa membedakan huruf besar."""
    s = v.strip()
    if _IPV4.match(s):
        return (0, tuple(int(p) for p in s.split('.')), '')
    if _ANGKA.match(s):
        return (1, (float(s.replace(',', '.')),), '')
    return (2, (), s.casefold())


def grup_kelompok(kolom):
    """[(nama_kelompok, jumlah_kolom_berurutan), ...] untuk baris judul kelompok."""
    hasil = []
    for k in kolom:
        if hasil and hasil[-1][0] == k['kelompok']:
            hasil[-1][1] += 1
        else:
            hasil.append([k['kelompok'], 1])
    return [tuple(g) for g in hasil]


def siapkan_tampilan(isi, q='', urut='', arah='asc', hanya_duplikat=False):
    """Baris siap gambar untuk halaman detail/revisi. Duplikat dihitung dari
    SELURUH tabel sebelum disaring, jadi mencari satu IP tetap menunjukkan
    bahwa IP itu bentrok dengan baris yang tidak tampil."""
    kolom = isi['kolom']
    penanda, jumlah = tandai_duplikat(isi)
    baris = []
    for r, b in enumerate(isi['baris']):
        sel = [(v, penanda.get((r, i), '')) for i, v in enumerate(b['sel'])]
        baris.append({'no': r + 1, 'sel': sel, 'dup': any(w for _, w in sel)})

    if q:
        qn = _norm(q)
        baris = [b for b in baris if any(qn in _norm(v) for v, _ in b['sel'])]
    if hanya_duplikat:
        baris = [b for b in baris if b['dup']]

    kunci = [k['kunci'] for k in kolom]
    if urut in kunci:
        i = kunci.index(urut)
        terisi = [b for b in baris if b['sel'][i][0].strip()]
        kosong = [b for b in baris if not b['sel'][i][0].strip()]
        terisi.sort(key=lambda b: kunci_urut(b['sel'][i][0]), reverse=(arah == 'desc'))
        baris = terisi + kosong   # sel kosong selalu di bawah, apa pun arahnya
    else:
        urut = ''

    return {
        'kolom': kolom,
        'grup': grup_kelompok(kolom),
        'ada_grup': any(k['kelompok'] for k in kolom),
        'baris': baris,
        'jumlah_dup': jumlah,
        'ada_cek_dup': any(k['duplikat'] for k in kolom),
        'urut': urut,
        'arah': 'desc' if arah == 'desc' else 'asc',
    }


# ── Impor Excel / CSV ────────────────────────────────────────────────────────

def _format_sel(v):
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'Ya' if v else 'Tidak'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return str(round(v, 10))
    if isinstance(v, datetime.datetime):
        if v.time() == datetime.time(0):
            return v.date().isoformat()
        return v.strftime('%Y-%m-%d %H:%M')
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, datetime.time):
        return v.strftime('%H:%M')
    return ' '.join(str(v).split())


def _baca_xlsx(berkas, nama_sheet):
    import openpyxl

    try:
        wb = openpyxl.load_workbook(berkas, data_only=True)
    except Exception as e:  # zip rusak, bukan xlsx, XML cacat — semuanya satu pesan
        raise IsiTidakValid('Berkas Excel tidak bisa dibaca — pastikan formatnya .xlsx.') from e

    if nama_sheet:
        if nama_sheet not in wb.sheetnames:
            raise IsiTidakValid(f'Sheet "{nama_sheet}" tidak ada. Sheet di berkas ini: '
                                f'{", ".join(wb.sheetnames)}.')
        ws = wb[nama_sheet]
    else:
        ws = wb.active

    mentah = []
    for baris in ws.iter_rows(values_only=True):
        mentah.append(list(baris))
        if len(mentah) > MAKS_BARIS + BARIS_CARI_HEADER + 200:
            raise IsiTidakValid(f'Sheet terlalu besar — maksimal {MAKS_BARIS} baris data.')
    return mentah, [r for r in ws.merged_cells.ranges]


def _baca_csv(berkas):
    data = berkas.read()
    for enc in ('utf-8-sig', 'cp1252'):
        try:
            teks = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise IsiTidakValid('Berkas CSV tidak bisa dibaca (encoding tidak dikenal).')
    try:
        dialek = csv.Sniffer().sniff(teks[:4096], delimiters=',;\t')
    except csv.Error:
        dialek = csv.excel
    return [list(r) for r in csv.reader(io.StringIO(teks), dialek)], []


def baca_berkas(berkas, judul='', nama_sheet='', baris_header=None):
    """Berkas unggahan (.xlsx/.csv) → isi.

    Header dicari otomatis: baris (di 20 baris pertama) dengan sel TEKS
    terbanyak — baris judul/catatan di atas tabel hanya punya satu-dua sel,
    baris data punya banyak angka. Baris tepat di atas header dipakai sebagai
    'kelompok' kolom kalau isinya tidak seragam (mis. IDENTITAS | ADDRESSING |
    KOMUNIKASI di spreadsheet IP RTU)."""
    nama = (getattr(berkas, 'name', '') or '').lower()
    if getattr(berkas, 'size', 0) > MAKS_UNGGAH:
        raise IsiTidakValid('Ukuran berkas maksimal 10 MB.')
    if nama.endswith('.csv'):
        mentah, gabung = _baca_csv(berkas)
    elif nama.endswith(('.xlsx', '.xlsm')):
        mentah, gabung = _baca_xlsx(berkas, (nama_sheet or '').strip())
    elif nama.endswith('.xls'):
        raise IsiTidakValid('Format .xls lama tidak didukung — buka di Excel lalu '
                            'simpan sebagai .xlsx.')
    else:
        raise IsiTidakValid('Berkas harus .xlsx atau .csv.')

    lebar = max((len(r) for r in mentah), default=0)
    mentah = [list(r) + [None] * (lebar - len(r)) for r in mentah]
    if not lebar or not any(any(v not in (None, '') for v in r) for r in mentah):
        raise IsiTidakValid('Sheet kosong — tidak ada data yang bisa diimpor.')

    # Sel gabungan (merge): nilai hanya ada di sel kiri-atas.
    #  - vertikal (satu kolom, mis. Area "Makassar" untuk 5 baris) → diisikan
    #    ke semua barisnya, supaya tiap baris punya datanya sendiri;
    #  - horizontal hanya dipakai untuk baris kelompok di atas header.
    sel = [[_format_sel(v) for v in r] for r in mentah]
    horizontal = defaultdict(list)   # baris -> [(kol_awal, kol_akhir, nilai)]
    for rg in gabung:
        r0, c0, r1, c1 = rg.min_row - 1, rg.min_col - 1, rg.max_row - 1, rg.max_col - 1
        if r0 >= len(sel) or c0 >= lebar:
            continue
        nilai = sel[r0][c0]
        if c0 == c1:
            for r in range(r0 + 1, min(r1, len(sel) - 1) + 1):
                sel[r][c0] = nilai
        else:
            horizontal[r0].append((c0, min(c1, lebar - 1), nilai))

    if baris_header:
        h = int(baris_header) - 1
        if not 0 <= h < len(sel):
            raise IsiTidakValid(f'Baris header {baris_header} di luar isi sheet '
                                f'({len(sel)} baris).')
    else:
        def skor(r):
            return sum(1 for v in mentah[r] if isinstance(v, str) and v.strip())
        kandidat = range(min(BARIS_CARI_HEADER, len(sel)))
        h = max(kandidat, key=lambda r: (skor(r), -r))
        if skor(h) == 0:
            h = next((r for r in kandidat if any(sel[r])), 0)

    header = sel[h]
    data = [r for r in sel[h + 1:] if any(r)]
    if len(data) > MAKS_BARIS:
        raise IsiTidakValid(f'Maksimal {MAKS_BARIS} baris data — berkas ini {len(data)} baris.')

    # Kolom yang dipakai: punya nama header ATAU ada isinya.
    dipakai = [c for c in range(lebar) if header[c] or any(r[c] for r in data)]
    if not dipakai:
        raise IsiTidakValid('Tidak ada kolom yang bisa diimpor.')
    if len(dipakai) > MAKS_KOLOM:
        raise IsiTidakValid(f'Maksimal {MAKS_KOLOM} kolom — berkas ini {len(dipakai)} kolom.')

    kelompok = [''] * lebar
    if h > 0:
        atas = list(sel[h - 1])
        for c0, c1, nilai in horizontal.get(h - 1, []):
            for c in range(c0, c1 + 1):
                atas[c] = nilai
        nilai_atas = [atas[c] for c in dipakai]
        if len(set(nilai_atas)) > 1:
            kelompok = atas

    kolom, nama_terpakai = [], defaultdict(int)
    for n, c in enumerate(dipakai, 1):
        nama_k = header[c] or f'Kolom {n}'
        nama_terpakai[nama_k.casefold()] += 1
        if nama_terpakai[nama_k.casefold()] > 1:
            nama_k = f'{nama_k} ({nama_terpakai[nama_k.casefold()]})'
        kolom.append({'kunci': buat_kunci(), 'nama': nama_k,
                      'kelompok': kelompok[c], 'duplikat': ''})
    baris = [{'kunci': buat_kunci(), 'sel': [r[c] for c in dipakai]} for r in data]

    if not judul:
        judul = re.sub(r'\.(xlsx|xlsm|csv)$', '', getattr(berkas, 'name', '') or '',
                       flags=re.I) or 'Tabel impor'
    return bersihkan_isi({'judul': judul, 'deskripsi': '', 'kolom': kolom, 'baris': baris})


# ── Ekspor Excel ─────────────────────────────────────────────────────────────

_ANGKA_BULAT = re.compile(r'^-?(?:0|[1-9]\d{0,14})$')
_ISI_MERAH = 'FECACA'
_ISI_ORANYE = 'FED7AA'


def _nama_sheet(judul):
    nama = re.sub(r'[\[\]:*?/\\]', ' ', judul).strip()[:31]
    return nama or 'Tabel'


def tulis_excel(isi, keterangan=''):
    """isi → bytes .xlsx. Penanda duplikat ikut diwarnai sama seperti di layar,
    dan bentuknya (judul, kelompok, header) bisa diimpor ulang apa adanya."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    kolom, baris = isi['kolom'], isi['baris']
    n = len(kolom)
    penanda, jumlah = tandai_duplikat(isi)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = _nama_sheet(isi['judul'])

    tipis = Side(style='thin', color='CBD5E1')
    garis = Border(left=tipis, right=tipis, top=tipis, bottom=tipis)
    tengah = Alignment(horizontal='center', vertical='center', wrap_text=True)

    ws.cell(row=1, column=1, value=isi['judul']).font = Font(bold=True, size=14)
    info = keterangan
    if jumlah['merah'] or jumlah['oranye']:
        info += (' · Merah = kombinasi kolom bertanda merah sama, '
                 'oranye = nilai kolom sama')
    ws.cell(row=2, column=1, value=info.strip(' ·')).font = Font(italic=True, size=9,
                                                                color='64748B')
    if n > 1:
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=n)

    r = 4
    if any(k['kelompok'] for k in kolom):
        c = 1
        for nama, span in grup_kelompok(kolom):
            sel = ws.cell(row=r, column=c, value=nama or None)
            for cc in range(c, c + span):
                x = ws.cell(row=r, column=cc)
                x.border = garis
                if nama:
                    x.fill = PatternFill('solid', fgColor='0F766E')
            sel.font = Font(bold=True, color='FFFFFF', size=9)
            sel.alignment = tengah
            if span > 1:
                ws.merge_cells(start_row=r, start_column=c, end_row=r, end_column=c + span - 1)
            c += span
        r += 1

    baris_header = r
    for c, k in enumerate(kolom, 1):
        sel = ws.cell(row=r, column=c, value=k['nama'])
        sel.font = Font(bold=True, color='FFFFFF')
        sel.fill = PatternFill('solid', fgColor='134E4A')
        sel.alignment = tengah
        sel.border = garis

    merah = PatternFill('solid', fgColor=_ISI_MERAH)
    oranye = PatternFill('solid', fgColor=_ISI_ORANYE)
    for ri, b in enumerate(baris):
        r += 1
        for ci, v in enumerate(b['sel']):
            sel = ws.cell(row=r, column=ci + 1, value=int(v) if _ANGKA_BULAT.match(v) else (v or None))
            sel.border = garis
            w = penanda.get((ri, ci))
            if w:
                sel.fill = merah if w == 'merah' else oranye

    for c, k in enumerate(kolom, 1):
        panjang = max([len(k['nama'])] + [len(b['sel'][c - 1]) for b in baris[:300]])
        ws.column_dimensions[get_column_letter(c)].width = min(max(panjang + 2, 8), 50)
    ws.freeze_panes = ws.cell(row=baris_header + 1, column=1)
    if baris:
        ws.auto_filter.ref = f'A{baris_header}:{get_column_letter(n)}{r}'

    keluar = io.BytesIO()
    wb.save(keluar)
    return keluar.getvalue()
