"""Ekspor Lead Measure SCADA ke Excel dengan format draft baku.

Semua bentuk diambil dari templat lm_scada/aset/lm.xlsx (draft asli yang isian
contohnya sudah dikosongkan): warna, font, garis, lebar kolom, validasi
dropdown, format bersyarat, dan rumus kesimpulan. Yang ditulis di sini hanya
isian FASOP.

* **LM BASIC** dirakit ulang per baris: kepala (baris 1–9), blok bay 6 baris
  (templat menyediakan blok ganjil 10–15 & genap 16–21), dan kaki (46–58).
  Jumlah blok = jumlah bay, minimal 6 seperti formulir kertas. Rumus kolom bantu
  L/M dan kesimpulan ditulis ulang mengikuti jumlah blok.
* **CORR LM** bentuknya tetap: sheet templat disalin per formulir lalu diisi.
"""
import io
from copy import copy

import openpyxl
from django.conf import settings
from django.utils import timezone
from openpyxl.cell.cell import MergedCell
from openpyxl.worksheet.cell_range import CellRange, MultiCellRange

from . import formulir

ASET = settings.BASE_DIR / 'lm_scada' / 'aset' / 'lm.xlsx'
SHEET_LM, SHEET_KOREKTIF = 'LM BASIC', 'CORR LM'

KEPALA = (1, 9)
BLOK = ((10, 15), (16, 21))        # gaya blok bay ganjil / genap
KAKI = (46, 58)
BARIS_PELAKSANA = 54               # J54..J58 di templat: Pelaksana 1–5
BARIS_MENGETAHUI = 57              # B57 di templat: "( Nama / Tanggal )"
# Blok Engineer UP2B Sistem Makassar — TIDAK ada di draft; diletakkan di kolom
# F..H kaki yang kosong (antara Mengetahui dan PELAKSANA), gayanya meniru blok
# Mengetahui. Baris relatif terhadap awal kaki templat.
BARIS_ENGINEER = (53, 54, 57)      # "Diperiksa," / jabatan / "( Nama / Tanggal )"
KOLOM_ENGINEER = ('F', 'H')
BARIS_DATA = 10
KOLOM_AKHIR = 13                   # A..M (L/M kolom bantu rumus kesimpulan)
CETAK_AKHIR = 'K'
# Kolom isian pilihan tiap baris blok (k = 0..5) — sama dengan rumus kolom M draft.
KOLOM_WAJIB = ('DEGHJ', 'DEGH', 'DEGH', 'DEGHJ', 'DE', 'DE')


def _salin_baris(src, r1, r2, dst, ke, nilai=True):
    """Salin baris r1..r2 dari sheet templat ke baris ``ke`` sheet tujuan:
    sel gabung, gaya, tinggi baris, dan (opsional) nilai. Satu workbook, jadi
    gaya cukup disalin lewat _style."""
    geser = ke - r1
    for rng in src.merged_cells.ranges:
        if rng.min_row >= r1 and rng.max_row <= r2:
            dst.merge_cells(start_row=rng.min_row + geser, start_column=rng.min_col,
                            end_row=rng.max_row + geser, end_column=rng.max_col)
    for r in range(r1, r2 + 1):
        tinggi = src.row_dimensions[r].height
        if tinggi is not None:
            dst.row_dimensions[r + geser].height = tinggi
        for c in range(1, KOLOM_AKHIR + 1):
            s = src.cell(r, c)
            d = dst.cell(r + geser, c)
            if s.has_style:
                d._style = copy(s._style)
            if nilai and not isinstance(s, MergedCell) and not isinstance(d, MergedCell):
                d.value = s.value


def _salin_aturan(src, dst, sqref_baru=None):
    """Validasi dropdown & format bersyarat templat → sheet tujuan.
    ``sqref_baru`` memetakan sqref templat ke sqref baru (blok bay berubah)."""
    sqref_baru = sqref_baru or {}
    for dv in src.data_validations.dataValidation:
        baru = copy(dv)
        baru.sqref = MultiCellRange(sqref_baru.get(str(dv.sqref), str(dv.sqref)))
        dst.add_data_validation(baru)
    for cf in src.conditional_formatting:
        rentang = sqref_baru.get(str(cf.sqref), str(cf.sqref))
        for rule in cf.rules:
            dst.conditional_formatting.add(rentang, copy(rule))


def _salin_halaman(src, dst):
    for huruf, dim in src.column_dimensions.items():
        dst.column_dimensions[huruf].width = dim.width
        dst.column_dimensions[huruf].hidden = dim.hidden
    dst.sheet_view.showGridLines = src.sheet_view.showGridLines
    dst.page_setup.orientation = src.page_setup.orientation
    dst.page_setup.paperSize = src.page_setup.paperSize
    dst.page_setup.fitToWidth = src.page_setup.fitToWidth
    dst.page_setup.fitToHeight = src.page_setup.fitToHeight
    dst.sheet_properties.pageSetUpPr = copy(src.sheet_properties.pageSetUpPr)
    dst.page_margins = copy(src.page_margins)
    dst.print_options = copy(src.print_options)


def _nama_ttd(label, nama):
    return f'{label} {nama}' if nama else label


# ── LM BASIC ─────────────────────────────────────────────────────────────────

def _tulis_blok(ws, r, nomor, bay):
    ws[f'A{r}'] = nomor
    for k in range(formulir.BARIS_PER_BAY):
        rr = r + k
        wajib = KOLOM_WAJIB[k]
        ws[f'L{rr}'] = f'=IF($B${r}<>"",{len(wajib)},0)'
        ws[f'M{rr}'] = f'=IF($B${r}<>"",' + '+'.join(f'({c}{rr}="")' for c in wajib) + ',0)'
    if not bay:
        return
    ws[f'B{r}'] = bay['bay']
    for k in range(len(formulir.TSD)):
        ws[f'D{r + k}'] = bay.get(f'tsd{k}_panel') or None
        ws[f'E{r + k}'] = bay.get(f'tsd{k}_rcc') or None
    for k in range(len(formulir.TM)):
        ws[f'G{r + k}'] = bay.get(f'tm{k}_panel') or None
        ws[f'H{r + k}'] = bay.get(f'tm{k}_rcc') or None
    ws[f'J{r}'] = bay.get('kontrol_open') or None
    ws[f'I{r + 1}'] = bay.get('ket_open') or None
    ws[f'J{r + 3}'] = bay.get('kontrol_close') or None
    ws[f'I{r + 4}'] = bay.get('ket_close') or None
    ws[f'K{r}'] = bay.get('keterangan') or None


def _sqref_lm(tpl, akhir, n_blok):
    """sqref templat (6 blok, s.d. baris 45) → sqref untuk n_blok blok."""
    tpl_akhir = BARIS_DATA + formulir.BLOK_MINIMAL * formulir.BARIS_PER_BAY - 1
    pilihan = [f'D{BARIS_DATA}:E{akhir}']
    for i in range(n_blok):
        r = BARIS_DATA + i * formulir.BARIS_PER_BAY
        pilihan += [f'G{r}:H{r + 3}', f'J{r}', f'J{r + 3}']
    peta = {}
    for dv in tpl.data_validations.dataValidation:
        if dv.formula1 and 'Sesuai' in dv.formula1:
            peta[str(dv.sqref)] = ' '.join(pilihan)
    for col in ('D{0}:E{1}', 'G{0}:H{1}', 'J{0}:J{1}'):
        peta[col.format(BARIS_DATA, tpl_akhir)] = col.format(BARIS_DATA, akhir)
    return peta


def tulis_lm(wb, tpl, lm):
    ws = wb.create_sheet(SHEET_LM + ' ')
    daftar = [b for b in (lm.data or {}).get('bay') or [] if b.get('bay')]
    n_blok = max(formulir.BLOK_MINIMAL, len(daftar))
    akhir = BARIS_DATA + n_blok * formulir.BARIS_PER_BAY - 1

    _salin_baris(tpl, *KEPALA, ws, KEPALA[0])
    for i in range(n_blok):
        r = BARIS_DATA + i * formulir.BARIS_PER_BAY
        _salin_baris(tpl, *BLOK[i % 2], ws, r)
        _tulis_blok(ws, r, i + 1, daftar[i] if i < len(daftar) else None)
    kaki = akhir + 1
    _salin_baris(tpl, *KAKI, ws, kaki)

    ws['C3'] = lm.nama_gi
    ws['K3'] = lm.area or None
    ws['C4'] = lm.tanggal
    ws['K4'] = int(lm.tegangan_kv) if lm.tegangan_kv else None
    d, e = f'D{BARIS_DATA}:E{akhir}', f'G{BARIS_DATA}:H{akhir}'
    j = f'J{BARIS_DATA}:J{akhir}'
    ws['A6'] = (f'=IF(SUM(L{BARIS_DATA}:L{akhir})=0,"{formulir.KESIMPULAN["kosong"]}",'
                f'IF(I6>0,"{formulir.KESIMPULAN["tidak"]}",IF(SUM(M{BARIS_DATA}:M{akhir})>0,'
                f'"{formulir.KESIMPULAN["cek"]}","{formulir.KESIMPULAN["siap"]}")))')
    ws['F6'] = f'=COUNTIF({d},"Sesuai")+COUNTIF({e},"Sesuai")+COUNTIF({j},"Sesuai")'
    ws['I6'] = f'=COUNTIF({d},"Tidak")+COUNTIF({e},"Tidak")+COUNTIF({j},"Tidak")'

    geser = kaki - KAKI[0]
    for i, nama in enumerate((lm.pelaksana or [])[:5]):
        ws[f'J{BARIS_PELAKSANA + geser + i}'] = nama
    mengetahui = _nama_tanggal(lm.nama_mengetahui, lm.ttd_am_at)
    if mengetahui:
        ws[f'B{BARIS_MENGETAHUI + geser}'] = mengetahui
    _tulis_engineer(ws, geser, lm)

    _salin_halaman(tpl, ws)
    ws.column_dimensions['M'].hidden = True       # kolom bantu rumus, seperti L
    _salin_aturan(tpl, ws, _sqref_lm(tpl, akhir, n_blok))
    ws.print_area = f'A1:{CETAK_AKHIR}{kaki + KAKI[1] - KAKI[0]}'
    if n_blok > formulir.BLOK_MINIMAL:
        # Lebih dari 6 bay tidak muat satu halaman: lebar tetap 1 halaman,
        # tinggi menyusul, kepala tabel diulang di tiap halaman.
        ws.page_setup.fitToHeight = 0
        ws.print_title_rows = '8:9'
    return ws


def _nama_tanggal(nama, waktu):
    """"( Nama / 17-12-2026 )" — tanggal hanya bila sudah ditandatangani digital."""
    if not nama:
        return None
    if waktu:
        return f'( {nama} / {timezone.localtime(waktu):%d-%m-%Y} )'
    return f'( {nama} )'


def _tulis_engineer(ws, geser, lm):
    """Blok tanda tangan Engineer UP2B di kaki LM BASIC (nama saja — gambar TTD hanya di PDF)."""
    k1, k2 = KOLOM_ENGINEER
    judul, jabatan, nama = (b + geser for b in BARIS_ENGINEER)
    gaya = {judul: f'B{BARIS_ENGINEER[0] + geser}', jabatan: f'B{BARIS_ENGINEER[1] + geser}',
            nama: f'B{BARIS_MENGETAHUI + geser}'}
    for baris, nilai in ((judul, 'Diperiksa,'), (jabatan, 'Engineer UP2B Sistem Makassar'),
                         (nama, _nama_tanggal(lm.ttd_engineer_nama, lm.ttd_engineer_at) or '( Nama / Tanggal )')):
        ws.merge_cells(f'{k1}{baris}:{k2}{baris}')
        sel = ws[f'{k1}{baris}']
        sel._style = copy(ws[gaya[baris]]._style)
        al = copy(sel.alignment)
        al.horizontal, al.shrink_to_fit = 'center', True
        sel.alignment = al
        sel.value = nilai


# ── CORR LM ──────────────────────────────────────────────────────────────────

def tulis_korektif(wb, tpl, lm, k, nama_sheet):
    ws = wb.copy_worksheet(tpl)
    ws.title = nama_sheet
    nilai = {
        'C4': lm.area, 'G4': k.tanggal,
        'C5': lm.nama_gi, 'G5': k.pelaksana,
        'C6': k.bay, 'G6': k.rtu,
        'C7': k.nama_sinyal, 'G7': k.jenis_sinyal,
        'C8': k.asdu_ioa, 'G8': k.protokol,
        'A45': k.temuan,
    }
    for sel, v in nilai.items():
        ws[sel] = v or None
    isi = (k.data or {}).get('item') or {}
    for r, _, it in formulir.baris_korektif():
        if it is None:
            continue
        x = isi.get(it.kode) or {}
        ws[f'D{r}'] = x.get('hasil') or None
        ws[f'F{r}'] = x.get('status') or None
        ws[f'G{r}'] = x.get('catatan') or None
    ws['A50'] = _nama_ttd('Nama / Tanggal :', k.pelaksana)
    ws['C50'] = _nama_ttd('Nama / Tanggal :', k.team_leader)
    mengetahui = k.nama_mengetahui
    if lm.ttd_am_at:
        mengetahui = f'{mengetahui} / {timezone.localtime(lm.ttd_am_at):%d-%m-%Y}'
    ws['E50'] = _nama_ttd('Nama / Tanggal :', mengetahui)
    _salin_halaman(tpl, ws)
    _salin_aturan(tpl, ws)
    ws.print_area = tpl.print_area.split('!')[-1].replace('$', '') if tpl.print_area else 'A1:G50'
    return ws


def _nama_sheet(dasar, terpakai):
    bersih = ''.join(ch for ch in dasar if ch not in '[]:*?/\\').strip()[:31] or 'CORR LM'
    nama, i = bersih, 2
    while nama.lower() in terpakai:
        akhiran = f' ({i})'
        nama = bersih[:31 - len(akhiran)] + akhiran
        i += 1
    terpakai.add(nama.lower())
    return nama


def _simpan(wb):
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def tulis_excel(lm, korektif):
    """Workbook LM: sheet LM BASIC + satu sheet CORR per corrective."""
    wb = openpyxl.load_workbook(ASET)
    tpl_lm, tpl_k = wb[SHEET_LM], wb[SHEET_KOREKTIF]
    ws_lm = tulis_lm(wb, tpl_lm, lm)
    terpakai = {SHEET_LM.lower()}
    for i, k in enumerate(korektif, 1):
        dasar = f'CORR {i} {k.bay or k.nama_sinyal}'.strip()
        tulis_korektif(wb, tpl_k, lm, k, _nama_sheet(dasar, terpakai))
    wb.remove(tpl_lm)
    wb.remove(tpl_k)
    ws_lm.title = SHEET_LM
    wb.move_sheet(ws_lm, offset=-wb.index(ws_lm))
    wb.active = 0
    return _simpan(wb)


def tulis_excel_korektif(k):
    """Satu formulir CORR LM saja."""
    wb = openpyxl.load_workbook(ASET)
    tpl_lm, tpl_k = wb[SHEET_LM], wb[SHEET_KOREKTIF]
    tulis_korektif(wb, tpl_k, k.lm, k, SHEET_KOREKTIF + ' ')
    wb.remove(tpl_lm)
    wb.remove(tpl_k)
    wb.worksheets[0].title = SHEET_KOREKTIF
    wb.active = 0
    return _simpan(wb)
