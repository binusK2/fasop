"""Daftar peralatan berstatus Tidak Operasi beserta usulan status barunya (Excel, hanya membaca).

Sebelum ada Standby ON/OFF, "Tidak Operasi" menampung alat rusak MAUPUN alat yang
sekadar dimatikan. Command ini tidak mengubah apa pun: usulannya tebakan dari
kolom keterangan, jadi Teknisi yang memutuskan lalu mengubahnya lewat Edit Peralatan.

    python manage.py usulan_status_operasi
    python manage.py usulan_status_operasi --keluar /tmp/usulan.xlsx
"""
import re

from django.core.management.base import BaseCommand
from django.db.models import Max
from django.utils import timezone

from devices import status_operasi as so
from devices.models import Device

# Urutan menentukan: "HDD rusak, posisi OFF" = rusak, bukan Standby OFF.
ATURAN = (
    (r'\brusak\b|tidak berfungsi|\bterbakar\b|tegangan output tidak keluar', so.TIDAK_OPERASI, 'keterangan menyebut rusak'),
    (r'sudah dilepas|digantikan|\bdiganti\b|\bdibongkar\b', 'dibongkar', 'keterangan menyebut sudah dilepas/diganti'),
    (r'\boff\b|\bspare\b|tidak (?:ter|di)(?:pakai|gunakan)|belum memiliki izin', so.STANDBY_OFF,
     'keterangan menyebut off/spare/tidak digunakan'),
)
LABEL_USULAN = {**so.LABEL, 'dibongkar': 'Catat Pembongkaran di Riwayat Kejadian', '': 'Perlu dicek di lapangan'}


def usulan(keterangan):
    """(kode usulan, alasan); kode '' bila keterangannya tidak memberi petunjuk."""
    teks = (keterangan or '').lower()
    for pola, kode, alasan in ATURAN:
        if re.search(pola, teks):
            return kode, alasan
    if re.search(r'stand\s*-?by', teks):
        return '', 'keterangan menyebut standby — cek alatnya menyala (Standby ON) atau mati (Standby OFF)'
    return '', 'keterangan kosong' if not teks.strip() else 'keterangan tidak menjelaskan kondisinya'


class Command(BaseCommand):
    help = 'Tulis Excel usulan status baru untuk peralatan berstatus Tidak Operasi (tidak mengubah data).'

    def add_arguments(self, parser):
        parser.add_argument('--keluar', default='usulan_status_operasi.xlsx', help='Path berkas Excel hasil')

    def handle(self, *args, **opsi):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from maintenance.models import Maintenance

        alat = list(so.dengan_tanda_dibongkar(
            Device.objects.filter(is_deleted=False, status_operasi=so.TIDAK_OPERASI)
        ).select_related('jenis').order_by('lokasi', 'jenis__name', 'nama'))
        terakhir = dict(Maintenance.objects.filter(device__in=[d.pk for d in alat])
                        .order_by().values_list('device_id').annotate(t=Max('date')))

        wb = Workbook()
        ws = wb.active
        ws.title = 'Usulan Status'
        kepala = ['No', 'Lokasi', 'Jenis', 'Nama', 'Merk / Tipe', 'Keterangan', 'Pemeliharaan Terakhir',
                  'Usulan', 'Dasar Usulan', 'Keputusan']
        ws.append(kepala)
        for sel in ws[1]:
            sel.font = Font(bold=True, color='FFFFFF')
            sel.fill = PatternFill('solid', fgColor='0F172A')
        hitung = {}
        for no, d in enumerate(alat, 1):
            kode, alasan = usulan(d.keterangan)
            if d.sudah_dibongkar:
                kode, alasan = so.TIDAK_OPERASI, 'sudah tercatat di gudang bongkar'
            hitung[kode] = hitung.get(kode, 0) + 1
            tgl = terakhir.get(d.pk)
            ws.append([no, d.lokasi, d.jenis.name if d.jenis else '', d.nama,
                       ' '.join(filter(None, [d.merk, d.type])), d.keterangan or '',
                       timezone.localtime(tgl).date() if tgl else None, LABEL_USULAN[kode], alasan, ''])
        for baris in ws.iter_rows(min_row=2):
            for sel in baris:
                sel.alignment = Alignment(vertical='top', wrap_text=True)
                # Isian pengguna berawalan "=" jangan sampai dibaca Excel sebagai rumus.
                if sel.data_type == 'f':
                    sel.data_type = 's'
            baris[6].number_format = 'dd/mm/yyyy'
        for huruf, lebar in zip('ABCDEFGHIJ', (5, 26, 18, 34, 24, 40, 14, 26, 34, 18)):
            ws.column_dimensions[huruf].width = lebar
        ws.freeze_panes = 'A2'
        ws.auto_filter.ref = ws.dimensions
        if alat:
            from openpyxl.worksheet.datavalidation import DataValidation
            dv = DataValidation(type='list', formula1='"%s"' % ','.join([*so.LABEL.values(), 'Sudah dibongkar']))
            ws.add_data_validation(dv)
            dv.add(f'J2:J{len(alat) + 1}')
        wb.save(opsi['keluar'])

        self.stdout.write(f'{len(alat)} peralatan berstatus {so.LABEL[so.TIDAK_OPERASI]}:')
        for kode, n in sorted(hitung.items(), key=lambda x: -x[1]):
            self.stdout.write(f'  {n:4d}  {LABEL_USULAN[kode]}')
        self.stdout.write(self.style.SUCCESS(f'Ditulis ke {opsi["keluar"]} (data tidak diubah).'))
