"""Ekspor lembar P2P ke Excel dalam format formulir baku FR.01–FR.04 OPS.09.

Kepala formulir (logo PLN, judul, label Nama GI/Hari-Tanggal, kepala tabel,
lebar kolom, pengaturan cetak) DISALIN dari templat asli di p2p/aset/ — bukan
digambar ulang — supaya berkasnya tetap dokumen baku yang sama. Yang ditulis
kode ini hanya isian: baris point (sel yang digabung per point persis seperti
formulir kertas), catatan, dan blok tanda tangan.

Templat di p2p/aset/ berisi kepala + SATU baris contoh (isinya kosong) yang
gaya hurufnya dipakai untuk sel data; lihat CLAUDE.md "Point to Point SCADA".
"""
import io
import re
from copy import copy, deepcopy
from pathlib import Path

import openpyxl
from openpyxl.cell.cell import MergedCell
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import column_index_from_string, get_column_letter

from . import formulir

ASET = Path(__file__).resolve().parent / 'aset'

HARI = ['SENIN', 'SELASA', 'RABU', 'KAMIS', 'JUMAT', 'SABTU', 'MINGGU']
BULAN = ['', 'JANUARI', 'FEBRUARI', 'MARET', 'APRIL', 'MEI', 'JUNI', 'JULI', 'AGUSTUS',
         'SEPTEMBER', 'OKTOBER', 'NOVEMBER', 'DESEMBER']

# Wingdings 2: "P" = ✓, "O" = ✗ — sama dengan isian formulir yang sudah ada.
CENTANG = 'P'
SILANG = 'O'


def tanggal_panjang(t):
    """KAMIS, 17 DESEMBER 2020 — seperti isian Hari/Tanggal di formulir."""
    if not t:
        return ''
    return f'{HARI[t.weekday()]}, {t.day} {BULAN[t.month]} {t.year}'


class _Templat:
    """Templat satu jenis formulir, dibaca sekali per ekspor."""

    def __init__(self, jenis):
        self.j = formulir.JENIS[jenis]
        self.wb = openpyxl.load_workbook(ASET / f'{jenis}.xlsx')
        self.ws = self.wb.active
        self.maks_kolom = column_index_from_string(self.j.kolom_akhir)
        # Bytes gambar dibaca SEKALI: Image._data() membaca stream yang sama dan
        # panggilan kedua bisa mendapat stream yang sudah habis.
        self.gambar = [(im._data(), deepcopy(im.anchor), im.width, im.height) for im in self.ws._images]
        contoh = self.j.kepala_akhir + 1
        self.gaya_contoh = {c.column_letter: c for c in self.ws[contoh][:self.maks_kolom]}
        self.tinggi_baris = self.ws.row_dimensions[contoh].height or 18
        tepi = self.ws.cell(row=self.j.kepala_akhir, column=3).border
        self.garis = tepi.left.style or tepi.bottom.style or 'thin'
        self.baris_kepala_tabel = next(
            (r for r in range(1, self.j.kepala_akhir + 1)
             if str(self.ws.cell(row=r, column=2).value or '').strip() == 'Nama Substation'),
            self.j.kepala_akhir)

    def salin_kepala(self, dst):
        src, j = self.ws, self.j
        for kunci, dim in src.column_dimensions.items():
            try:
                idx = column_index_from_string(kunci)
            except ValueError:
                continue
            if idx <= self.maks_kolom + 1 and dim.width:
                dst.column_dimensions[kunci].width = dim.width
        for rng in src.merged_cells.ranges:
            if rng.max_row <= j.kepala_akhir:
                dst.merge_cells(str(rng))
        for r in range(1, j.kepala_akhir + 1):
            if src.row_dimensions[r].height:
                dst.row_dimensions[r].height = src.row_dimensions[r].height
            for c in src[r][:self.maks_kolom]:
                d = dst.cell(row=r, column=c.column)
                if not isinstance(c, MergedCell) and not isinstance(d, MergedCell):
                    d.value = c.value
                if c.has_style:
                    # Lintas workbook: salin objek gayanya, bukan indeks _style.
                    d.font, d.border, d.fill = copy(c.font), copy(c.border), copy(c.fill)
                    d.alignment, d.protection = copy(c.alignment), copy(c.protection)
                    d.number_format = c.number_format
        ps, dps = src.page_setup, dst.page_setup
        dps.orientation, dps.paperSize = ps.orientation, ps.paperSize
        dps.fitToWidth, dps.fitToHeight, dps.scale = ps.fitToWidth, ps.fitToHeight, ps.scale
        if src.sheet_properties.pageSetUpPr:
            dst.sheet_properties.pageSetUpPr = copy(src.sheet_properties.pageSetUpPr)
        dst.page_margins = copy(src.page_margins)
        dst.print_options = copy(src.print_options)
        dst.sheet_view.showGridLines = src.sheet_view.showGridLines
        dst.sheet_view.zoomScale = src.sheet_view.zoomScale
        for data, anchor, w, h in self.gambar:
            im = Image(io.BytesIO(data))
            im.anchor, im.width, im.height = deepcopy(anchor), w, h
            dst.add_image(im)


def _rentang(excel):
    a, _, b = excel.partition(':')
    return column_index_from_string(a), column_index_from_string(b or a)


def _angka(v):
    return int(v) if isinstance(v, str) and v.isdigit() else v


class _Penulis:
    def __init__(self, ws, tpl):
        self.ws, self.tpl, self.j = ws, tpl, tpl.j
        s = Side(style=tpl.garis)
        self.kotak = Border(left=s, right=s, top=s, bottom=s)

    def _font(self, kolom, centang=False):
        contoh = self.tpl.gaya_contoh.get(kolom.kolom_excel)
        f = copy(contoh.font) if contoh is not None and contoh.has_style else Font(name='Arial', size=10)
        if centang:
            return Font(name='Wingdings 2', size=max(f.sz or 10, 14), bold=True)
        return f

    def sel(self, r1, c1, r2, c2, nilai, kolom, centang=False):
        ws = self.ws
        if (r1, c1) != (r2, c2):
            ws.merge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)
        sel = ws.cell(row=r1, column=c1)
        sel.value = nilai if nilai != '' else None
        sel.font = self._font(kolom, centang)
        sel.alignment = Alignment(horizontal='left' if kolom.kunci == 'ket' else 'center',
                                  vertical='center', wrap_text=True)
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                ws.cell(row=r, column=c).border = self.kotak

    def tulis_titik(self, r0, t, no):
        j, n = self.j, len(t['langkah'])
        for k in j.kolom:
            c1, c2 = _rentang(k.excel)
            if k.tingkat == 'gi':
                continue
            if k.tingkat in ('no', 'titik'):
                if k.tingkat == 'no':
                    v = no
                elif k.tipe == 'alamat':
                    v = _angka(formulir.alamat(t))
                elif k.tipe == 'hasil':
                    v = CENTANG if t.get('hasil') == k.pilihan else ''
                else:
                    v = _angka(t.get(k.kunci, '')) if k.tipe == 'oktet' else t.get(k.kunci, '')
                self.sel(r0, c1, r0 + n - 1, c2, v, k, centang=k.tipe == 'hasil')
                continue
            rentang = (formulir.rentang_sama(t['langkah'], k.kunci) if k.gabung_sama
                       else {i: 1 for i in range(n)})
            for i, panjang in rentang.items():
                lk = t['langkah'][i]
                if k.tipe == 'hasil':
                    v, centang = (CENTANG if lk.get('hasil') == k.pilihan else ''), True
                elif k.tipe == 'centang':
                    v, centang = {'ya': CENTANG, 'tidak': SILANG}.get(lk.get(k.kunci, ''), ''), True
                else:
                    v, centang = lk.get(k.kunci, ''), False
                self.sel(r0 + i, c1, r0 + i + panjang - 1, c2, v, k, centang)
        for r in range(r0, r0 + n):
            self.ws.row_dimensions[r].height = self.tpl.tinggi_baris
        return r0 + n

    def tulis_footer(self, r, p2p, catatan):
        ws, j = self.ws, self.j
        tebal = Font(name='Arial', size=11, bold=True)
        ws.cell(row=r, column=2, value='Catatan :').font = tebal
        c1, c2 = _rentang(j.kolom_catatan)
        ws.merge_cells(start_row=r + 1, start_column=c1, end_row=r + 5, end_column=c2)
        sel = ws.cell(row=r + 1, column=c1, value=catatan or None)
        sel.font = Font(name='Arial', size=10)
        sel.alignment = Alignment(horizontal='left', vertical='top', wrap_text=True)
        for rng, (peran, instansi, nama) in zip(j.tanda_tangan, p2p.tanda_tangan()):
            a, b = _rentang(rng)
            for baris, teks, font in (
                    (r, peran, tebal),
                    (r + 1, instansi, tebal),
                    (r + 5, nama or '_' * 30, Font(name='Arial', size=11, bold=True, underline='single' if nama else None))):
                if a != b:
                    ws.merge_cells(start_row=baris, start_column=a, end_row=baris, end_column=b)
                s = ws.cell(row=baris, column=a, value=teks or None)
                s.font = font
                s.alignment = Alignment(horizontal='center', vertical='center')
        for i in range(6):
            ws.row_dimensions[r + i].height = 18
        return r + 6


def _nama_sheet(lembar, terpakai):
    dasar = re.sub(r'[\[\]:*?/\\]', '', f'{lembar.spek.singkat} {lembar.nama_bay}'.strip())[:28] or 'P2P'
    nama, i = dasar, 2
    while nama.lower() in terpakai:
        nama = f'{dasar[:25]} ({i})'
        i += 1
    terpakai.add(nama.lower())
    return nama


def tulis_excel(p2p, daftar_lembar):
    """Satu workbook, satu sheet per lembar (urut sesuai daftar). Mengembalikan bytes."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    wb.properties.creator = 'FASOP'
    templat, terpakai = {}, set()
    for lembar in daftar_lembar:
        tpl = templat.get(lembar.jenis) or templat.setdefault(lembar.jenis, _Templat(lembar.jenis))
        j = tpl.j
        ws = wb.create_sheet(_nama_sheet(lembar, terpakai))
        tpl.salin_kepala(ws)
        ws[j.sel_gi] = f'{j.awalan_isian}{p2p.nama_gi}'
        ws[j.sel_tanggal] = f'{j.awalan_isian}{tanggal_panjang(lembar.tanggal_uji)}'

        penulis = _Penulis(ws, tpl)
        r0 = r = j.kepala_akhir + 1
        titik = (lembar.data or {}).get('titik', [])
        for no, t in enumerate(titik, 1):
            r = penulis.tulis_titik(r, t, no)
        if r == r0:     # lembar tanpa point: satu baris kosong berbingkai
            for k in j.kolom:
                c1, c2 = _rentang(k.excel)
                penulis.sel(r, c1, r, c2, '', k)
            r += 1
        kolom_gi = next(k for k in j.kolom if k.tingkat == 'gi')
        c1, c2 = _rentang(kolom_gi.excel)
        penulis.sel(r0, c1, r - 1, c2, p2p.nama_gi, kolom_gi)

        akhir = penulis.tulis_footer(r + 1, p2p, lembar.catatan)
        ws.print_area = f'A1:{j.kolom_akhir}{akhir}'
        ws.print_title_rows = f'{tpl.baris_kepala_tabel}:{j.kepala_akhir}'
    if not wb.worksheets:
        wb.create_sheet('P2P')
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
