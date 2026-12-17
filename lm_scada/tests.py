"""LM SCADA — dua formulir mandiri: LM BASIC dan Corrective LM.

1. Spesifikasi formulir sama dengan templat draft: label TSD/TM/KONTROL,
   item CORR LM beserta kolom Berlaku-nya; kesimpulan & capaian mengikuti rumus
   draft; validasi menolak isian yang tidak bisa dicetak.
2. Ekspor Excel: sel, rumus, dropdown & pewarnaan bersyarat ikut melebar saat
   bay lebih dari 6, blok tanda tangan bergeser; satu berkas per formulir.
3. View: pilih jenis → buat, isian (versi optimistis), Telusuri dari LM BASIC,
   dua tab daftar, soft delete.
4. Akses: Viewer/Management hanya melihat — tanpa form POST maupun tautan ubah.
5. TTD Engineer UP2B → AM per formulir: urutan, peran, kunci isian, pembatalan,
   Excel & PDF.
6. Migrasi 0002–0004: corrective lama mewarisi GI, TTD, dan status hapus LM-nya.
"""
import io
import json
import re
import sys
from datetime import date, datetime
from unittest import mock, skipUnless

import openpyxl
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from auditlog.models import AuditLog
from devices.models import SiteLocation
from devices.tests_management import AKSI_FORM_BOLEH, POLA_TAUTAN_UBAH, TAUTAN_BACA, _user
from devices.tests_ttd import MediaTtdMixin, WeasyPalsu, beri_ttd
from fasop.hashids_helper import encode

from . import ekspor, formulir
from .models import CorrectiveLM, LeadMeasure


def _bay(nama, nilai='Sesuai', **lain):
    b = formulir.bay_baru(nama)
    for s in formulir.SEL_PILIHAN:
        b[s] = nilai
    b.update(lain)
    return b


def _buka(isi):
    return openpyxl.load_workbook(io.BytesIO(isi))


def _sqref(ws, rumus):
    """sqref dropdown yang rumusnya `rumus` (mis. '"Sesuai,Tidak,N/A"')."""
    return [str(dv.sqref) for dv in ws.data_validations.dataValidation if dv.formula1 == rumus]


class FormulirTest(TestCase):

    def test_label_templat_sama_dengan_spesifikasi(self):
        ws = openpyxl.load_workbook(ekspor.ASET)[ekspor.SHEET_LM]
        for blok in range(2):
            r = ekspor.BARIS_DATA + blok * formulir.BARIS_PER_BAY
            with self.subTest(blok=blok):
                self.assertEqual(tuple(ws[f'C{r + k}'].value for k in range(len(formulir.TSD))), formulir.TSD)
                self.assertEqual(tuple(ws[f'F{r + k}'].value for k in range(len(formulir.TM))), formulir.TM)
                self.assertEqual(ws[f'I{r}'].value, 'KONTROL OPEN')
                self.assertEqual(ws[f'I{r + 3}'].value, 'KONTROL CLOSE')
        self.assertEqual(ekspor.BLOK[1][1] + 1, ekspor.BARIS_DATA + 2 * formulir.BARIS_PER_BAY)

    def test_item_korektif_sama_dengan_templat(self):
        ws = openpyxl.load_workbook(ekspor.ASET)[ekspor.SHEET_KOREKTIF]
        baris = formulir.baris_korektif()
        for r, bagian, it in baris:
            with self.subTest(baris=r):
                if it is None:
                    self.assertEqual(ws[f'A{r}'].value, bagian.judul)
                else:
                    self.assertEqual((ws[f'A{r}'].value, ws[f'B{r}'].value, ws[f'C{r}'].value, ws[f'E{r}'].value),
                                     (it.kode, it.item, it.standar, it.berlaku_teks))
        # Bagian E berakhir tepat sebelum "F. TEMUAN & TINDAK LANJUT".
        self.assertEqual(baris[-1][0] + 1, 44)
        self.assertTrue(str(ws['A44'].value).startswith('F.'))

    def test_templat_bersih_dari_contoh(self):
        wb = openpyxl.load_workbook(ekspor.ASET)
        ws = wb[ekspor.SHEET_LM]
        for sel in ('C3', 'K3', 'C4', 'K4', 'B10', 'D10', 'G10', 'J10', 'K10', 'J54'):
            self.assertIsNone(ws[sel].value, sel)
        ws = wb[ekspor.SHEET_KOREKTIF]
        for sel in ('C4', 'C5', 'C7', 'G7', 'D14', 'F14', 'A45'):
            self.assertIsNone(ws[sel].value, sel)

    def test_kesimpulan(self):
        kosong = formulir.data_lm_kosong()
        self.assertEqual(formulir.ringkas_lm(kosong)['kode'], 'kosong')
        cek = formulir.data_lm_dari_daftar(['Trafo-1'])
        self.assertEqual(formulir.ringkas_lm(cek)['kode'], 'cek')
        self.assertEqual(formulir.ringkas_lm(cek)['kosong'], len(formulir.SEL_PILIHAN))
        siap = {'bay': [_bay('Trafo-1'), _bay('Line-1', 'N/A')]}
        r = formulir.ringkas_lm(siap)
        self.assertEqual((r['kode'], r['sesuai'], r['na'], r['tidak']), ('siap', 22, 22, 0))
        siap['bay'][1]['tsd0_rcc'] = 'Tidak'
        self.assertEqual(formulir.ringkas_lm(siap)['kode'], 'tidak')
        self.assertEqual(formulir.ketidaksesuaian(siap), [('Line-1', 'PMS BUSBAR A', 'TSD', 'RCC')])

    def test_validasi_lm(self):
        with self.assertRaises(formulir.DataTidakValid):
            formulir.bersihkan_lm({'bay': [_bay('A', 'Ya')]})
        with self.assertRaises(formulir.DataTidakValid):
            formulir.bersihkan_lm({'bay': [_bay('Trafo-1'), _bay('trafo-1 ')]})
        with self.assertRaises(formulir.DataTidakValid):
            formulir.bersihkan_lm({'bay': [_bay('', keterangan='ada isi')]})
        hasil = formulir.bersihkan_lm({'bay': [formulir.bay_baru(''), _bay('  Line  1 ', kunci='ZZ!')]})
        self.assertEqual(len(hasil['bay']), 1, 'bay tanpa nama yang kosong dibuang')
        self.assertEqual(hasil['bay'][0]['bay'], 'Line 1')
        self.assertRegex(hasil['bay'][0]['kunci'], formulir.KUNCI_RE)

    def test_capaian_korektif_hanya_item_berlaku(self):
        tm = [it for it in formulir.ITEM.values() if formulir.berlaku(it, 'TM')]
        rc = [it for it in formulir.ITEM.values() if formulir.berlaku(it, 'RC')]
        self.assertTrue(0 < len(tm) < len(formulir.ITEM))
        data = {'item': {tm[0].kode: {'status': 'OK'}, tm[1].kode: {'status': 'NOK'},
                         tm[2].kode: {'status': 'N/A'}}}
        r = formulir.ringkas_korektif('TM', data)
        self.assertEqual((r['item'], r['ok'], r['nok'], r['na'], r['belum']), (len(tm), 1, 1, 1, len(tm) - 3))
        self.assertEqual(r['capaian'], round(3 * 100 / len(tm)))
        hanya_rc = next(it for it in rc if not formulir.berlaku(it, 'TM'))
        self.assertEqual(formulir.ringkas_korektif('TM', {'item': {hanya_rc.kode: {'status': 'OK'}}})['ok'], 0)

    def test_validasi_korektif(self):
        with self.assertRaises(formulir.DataTidakValid):
            formulir.bersihkan_korektif({'item': {'9.9': {'status': 'OK'}}})
        with self.assertRaises(formulir.DataTidakValid):
            formulir.bersihkan_korektif({'item': {'1.1': {'status': 'Baik'}}})
        self.assertEqual(formulir.bersihkan_korektif({'item': {'1.1': {'hasil': ' ', 'status': ''}}}), {'item': {}})


class DasarLM(TestCase):

    def setUp(self):
        self.lokasi = SiteLocation.objects.create(nama='TELLO')
        self.tek = _user('tek', 'technician')
        data = {'bay': [_bay('Trafo-1', keterangan='Uji 12 Des', ket_open='Success Remote 10:01'),
                        _bay('Line Bosowa', tsd4_rcc='Tidak', kontrol_close='Tidak')]}
        self.lm = LeadMeasure.objects.create(lokasi=self.lokasi, nama_gi='GI Tello', area='Makassar',
                                             tegangan_kv='150', tanggal=date(2026, 12, 12),
                                             data=formulir.bersihkan_lm(data), pelaksana=['Andi', 'Budi'],
                                             mengetahui='Citra', created_by=self.tek)
        self.k = CorrectiveLM.objects.create(lm=self.lm, lokasi=self.lokasi, nama_gi='GI Tello', area='Makassar',
                                             jenis_sinyal='TSD', bay='Line Bosowa',
                                             nama_sinyal='PMT', asdu_ioa='1 / 2051', protokol='IEC 104',
                                             tanggal=date(2026, 12, 13), pelaksana='Andi', team_leader='Dedi',
                                             data={'item': {'1.1': {'hasil': 'Ada', 'status': 'OK', 'catatan': ''},
                                                            '2.3': {'hasil': '0 V', 'status': 'NOK',
                                                                    'catatan': 'Kabel putus'}}},
                                             temuan='Kabel DI putus, diganti.', created_by=self.tek)

    def _korektif_lain(self, **isi):
        isi = {'lokasi': self.lokasi, 'nama_gi': 'GI Tello', 'area': 'Makassar', 'tanggal': date(2026, 12, 14),
               'jenis_sinyal': 'TM', 'created_by': self.tek, **isi}
        return CorrectiveLM.objects.create(**isi)


class EksporTest(DasarLM):

    def test_lm_basic(self):
        wb = _buka(ekspor.tulis_excel(self.lm))
        self.assertEqual(wb.sheetnames, ['LM BASIC'])        # Corrective LM punya berkas sendiri
        ws = wb['LM BASIC']
        self.assertEqual((ws['C3'].value, ws['K3'].value, ws['K4'].value), ('GI Tello', 'Makassar', 150))
        self.assertEqual(ws['C4'].value.date(), date(2026, 12, 12))
        self.assertEqual(ws['C4'].number_format.replace('\\', ''), 'dd-mmm-yyyy')
        self.assertEqual((ws['A10'].value, ws['B10'].value, ws['B16'].value), (1, 'Trafo-1', 'Line Bosowa'))
        self.assertEqual((ws['D10'].value, ws['H13'].value, ws['J10'].value), ('Sesuai', 'Sesuai', 'Sesuai'))
        self.assertEqual((ws['E20'].value, ws['J19'].value), ('Tidak', 'Tidak'))
        self.assertEqual((ws['I11'].value, ws['K10'].value), ('Success Remote 10:01', 'Uji 12 Des'))
        # Blok 3–6 tetap tergambar kosong seperti formulir kertas.
        self.assertEqual((ws['A45'].value, ws['A40'].value), (None, 6))
        self.assertIsNone(ws['B40'].value)
        self.assertIn('B10:B15', [str(m) for m in ws.merged_cells.ranges])
        self.assertEqual(ws['F6'].value,
                         '=COUNTIF(D10:E45,"Sesuai")+COUNTIF(G10:H45,"Sesuai")+COUNTIF(J10:J45,"Sesuai")')
        self.assertIn('SUM(L10:L45)', ws['A6'].value)
        self.assertEqual(ws['L10'].value, '=IF($B$10<>"",5,0)')
        self.assertEqual((ws['J54'].value, ws['J55'].value, ws['B57'].value), ('Andi', 'Budi', '( Citra )'))
        self.assertTrue(ws.column_dimensions['L'].hidden and ws.column_dimensions['M'].hidden)
        self.assertIn('$A$1:$K$58', str(ws.print_area))
        self.assertTrue(any('D10:E45' in s for s in _sqref(ws, '"Sesuai,Tidak,N/A"')))
        self.assertTrue(any('D10:E45' in str(cf.sqref) for cf in ws.conditional_formatting))

    def test_lebih_dari_enam_bay_memanjang(self):
        self.lm.data = {'bay': [_bay(f'Bay {i}') for i in range(1, 9)]}
        ws = _buka(ekspor.tulis_excel(self.lm))['LM BASIC']
        akhir = ekspor.BARIS_DATA + 8 * formulir.BARIS_PER_BAY - 1            # 57
        self.assertEqual((ws['A52'].value, ws['B52'].value), (8, 'Bay 8'))
        self.assertIn(f'D10:E{akhir}', ws['I6'].value)
        geser = akhir - 45
        self.assertEqual(ws[f'A{47 + geser}'].value, 'Keterangan :')
        self.assertEqual(ws[f'J{54 + geser}'].value, 'Andi')
        self.assertEqual(ws[f'B{57 + geser}'].value, '( Citra )')
        self.assertIn(f'$A$1:$K${58 + geser}', str(ws.print_area))
        self.assertEqual(ws.page_setup.fitToHeight, 0)
        self.assertEqual(str(ws.print_title_rows).replace('$', ''), '8:9')
        self.assertTrue(any(f'D10:E{akhir}' in s for s in _sqref(ws, '"Sesuai,Tidak,N/A"')))

    def test_corrective(self):
        ws = _buka(ekspor.tulis_excel_korektif(self.k))['CORR LM']
        self.assertEqual((ws['C4'].value, ws['C5'].value, ws['C6'].value, ws['G7'].value, ws['G8'].value),
                         ('Makassar', 'GI Tello', 'Line Bosowa', 'TSD', 'IEC 104'))
        r = {it.kode: rr for rr, _, it in formulir.baris_korektif() if it}
        self.assertEqual((ws[f'D{r["1.1"]}'].value, ws[f'F{r["1.1"]}'].value), ('Ada', 'OK'))
        self.assertEqual((ws[f'F{r["2.3"]}'].value, ws[f'G{r["2.3"]}'].value), ('NOK', 'Kabel putus'))
        self.assertEqual(ws['A45'].value, 'Kabel DI putus, diganti.')
        self.assertEqual(ws['C50'].value, 'Nama / Tanggal : Dedi')
        self.assertTrue(str(ws['G11'].value or '').startswith('=') or ws['G11'].value is None)
        self.assertTrue(_sqref(ws, '"OK,NOK,N/A"'))
        self.assertTrue(len(ws.conditional_formatting) >= 2)

    def test_corrective_tanpa_lm_basic(self):
        """Gardu induk & area milik Corrective LM sendiri, bukan LM BASIC yang dirujuknya."""
        lain = SiteLocation.objects.create(nama='PALU BARU')
        k = self._korektif_lain(lokasi=lain, nama_gi='GI Palu Baru', area='Palu', bay='Trafo-2')
        ws = _buka(ekspor.tulis_excel_korektif(k))['CORR LM']
        self.assertEqual((ws['C4'].value, ws['C5'].value, ws['C6'].value), ('Palu', 'GI Palu Baru', 'Trafo-2'))


class ViewTest(DasarLM):

    def setUp(self):
        super().setUp()
        self.client.force_login(self.tek)

    def _post_json(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type='application/json')

    def test_halaman_terbuka(self):
        for url in (reverse('lm_list'), reverse('lm_list') + '?q=tello', reverse('lm_list') + '?jenis=korektif',
                    reverse('lm_list') + '?jenis=korektif&q=pmt', reverse('lm_baru'), reverse('lm_baru_basic'),
                    reverse('lm_korektif_baru'), reverse('lm_korektif_baru') + f'?lm={encode(self.lm.pk)}',
                    reverse('lm_detail', kwargs={'pk': self.lm.pk}),
                    reverse('lm_ubah', kwargs={'pk': self.lm.pk}),
                    reverse('lm_isian', kwargs={'pk': self.lm.pk}),
                    reverse('lm_korektif_detail', kwargs={'pk': self.k.pk}),
                    reverse('lm_korektif_data', kwargs={'pk': self.k.pk}),
                    reverse('lm_korektif_ubah', kwargs={'pk': self.k.pk})):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                self.assertNotIn('{#', resp.content.decode())
        isi = self.client.get(reverse('lm_list') + '?q=tello').content.decode()
        self.assertIn('GI Tello', isi)
        # Nama bay dicari di tab Corrective LM; tab LM BASIC hanya identitas formulirnya.
        self.assertEqual(self.client.get(reverse('lm_list') + '?q=bosowa').context['jumlah'],
                         {'basic': 0, 'korektif': 1})
        resp = self.client.get(reverse('lm_list'))
        self.assertEqual(resp.context['jenis'], 'basic')
        self.assertEqual(resp.context['jumlah'], {'basic': 1, 'korektif': 1})
        self.assertEqual(resp.context['halaman'].object_list[0].n_korektif, 1)
        resp = self.client.get(reverse('lm_list') + '?jenis=korektif&q=pmt')
        self.assertEqual(list(resp.context['halaman'].object_list), [self.k])
        self.assertIn(self.k.nomor, resp.content.decode())
        # Jenis tak dikenal → tab LM BASIC, bukan error.
        self.assertEqual(self.client.get(reverse('lm_list') + '?jenis=xx').context['jenis'], 'basic')

    def test_pilih_jenis(self):
        isi = self.client.get(reverse('lm_baru')).content.decode()
        self.assertIn(reverse('lm_baru_basic'), isi)
        self.assertIn(reverse('lm_korektif_baru'), isi)

    def test_detail_menyebut_isian_tidak(self):
        isi = self.client.get(reverse('lm_detail', kwargs={'pk': self.lm.pk})).content.decode()
        self.assertIn('ADA KETIDAKSESUAIAN', isi)
        # PMT Line Bosowa sudah ditelusuri self.k → tautan ke sana, bukan Telusuri lagi.
        self.assertIn(reverse('lm_korektif_detail', kwargs={'pk': self.k.pk}), isi)
        self.assertIn(f'Sudah ditelusuri lewat {self.k.nomor}', isi)
        # KONTROL CLOSE belum → tautan membuat Corrective LM yang sudah terisi.
        telusuri = (f'{reverse("lm_korektif_baru")}?lm={encode(self.lm.pk)}&amp;jenis=RC'
                    f'&amp;bay=Line+Bosowa&amp;sinyal=KONTROL+CLOSE')
        self.assertIn(telusuri, isi)

    def test_buat_lm(self):
        resp = self.client.post(reverse('lm_baru_basic'), {
            'lokasi': self.lokasi.pk, 'nama_gi': '', 'area': 'Palu', 'tegangan_kv': '70',
            'tanggal': '2026-12-15', 'mengetahui': '', 'pelaksana_1': 'Eko',
            'daftar_bay': 'Trafo-1\nLine-1\n\ntrafo-1\n'})
        lm = LeadMeasure.objects.exclude(pk=self.lm.pk).get()
        self.assertRedirects(resp, reverse('lm_isian', kwargs={'pk': lm.pk}))
        self.assertRegex(lm.nomor, r'^LM-\d{6}-\d{4}$')
        self.assertEqual(lm.nama_gi, 'GI TELLO')
        self.assertEqual(lm.nama_bay, ['Trafo-1', 'Line-1'])
        self.assertEqual(lm.pelaksana, ['Eko'])
        self.assertTrue(AuditLog.objects.filter(model_name='LeadMeasure', object_id=str(lm.pk)).exists())

    def test_simpan_isian(self):
        url = reverse('lm_isian', kwargs={'pk': self.lm.pk})
        data = json.loads(json.dumps(self.lm.data))
        data['bay'][1]['tsd4_rcc'] = 'Sesuai'
        data['bay'][1]['kontrol_close'] = 'Sesuai'
        data['bay'].append(formulir.bay_baru(''))
        resp = self._post_json(url, {'versi': 1, 'tetap': True, 'data': data})
        self.assertEqual(resp.status_code, 200, resp.content)
        j = resp.json()
        self.assertEqual((j['versi'], j['berubah'], j['ringkas']['kode']), (2, True, 'siap'))
        self.assertEqual(len(j['data']['bay']), 2)
        self.lm.refresh_from_db()
        self.assertEqual(self.lm.versi, 2)
        # Tanpa perubahan: versi tetap, tanpa audit log baru.
        n = AuditLog.objects.count()
        j = self._post_json(url, {'versi': 2, 'tetap': True, 'data': data}).json()
        self.assertEqual((j['versi'], j['berubah']), (2, False))
        self.assertEqual(AuditLog.objects.count(), n)
        # Versi lama → 409, isi tidak tertimpa.
        data['bay'][0]['tsd0_panel'] = 'Tidak'
        resp = self._post_json(url, {'versi': 1, 'data': data})
        self.assertEqual(resp.status_code, 409)
        self.lm.refresh_from_db()
        self.assertEqual(self.lm.data['bay'][0]['tsd0_panel'], 'Sesuai')
        # Isian tidak sah → 400.
        data['bay'][0]['tsd0_panel'] = 'Mungkin'
        self.assertEqual(self._post_json(url, {'versi': 2, 'data': data}).status_code, 400)
        self.assertEqual(self._post_json(url, {'data': data}).status_code, 400)

    def test_corrective_dari_telusuri(self):
        url = (f'{reverse("lm_korektif_baru")}?lm={encode(self.lm.pk)}&jenis=RC&bay=Line+Bosowa'
               f'&sinyal=KONTROL+CLOSE')
        awal = self.client.get(url).context['form'].initial
        self.assertEqual((awal['lokasi'], awal['nama_gi'], awal['area'], awal['jenis_sinyal'], awal['bay'],
                          awal['nama_sinyal']), (self.lokasi, 'GI Tello', 'Makassar', 'RC', 'Line Bosowa',
                                                 'KONTROL CLOSE'))
        resp = self.client.post(url, {'lokasi': self.lokasi.pk, 'nama_gi': 'GI Tello', 'area': 'Makassar',
                                      'tanggal': '2026-12-14', 'jenis_sinyal': 'RC', 'bay': ' Line Bosowa ',
                                      'nama_sinyal': 'KONTROL CLOSE'})
        k = CorrectiveLM.objects.exclude(pk=self.k.pk).get()
        self.assertRedirects(resp, reverse('lm_korektif_ubah', kwargs={'pk': k.pk}))
        self.assertRegex(k.nomor, r'^CLM-\d{6}-\d{4}$')
        self.assertEqual((k.lm, k.pelaksana, k.mengetahui, k.bay), (self.lm, 'Andi', 'Citra', 'Line Bosowa'))
        self.assertTrue(AuditLog.objects.filter(model_name='CorrectiveLM', object_id=str(k.pk)).exists())
        # Sudah ditelusuri: tautan Telusuri berganti jadi tautan ke Corrective LM itu.
        isi = self.client.get(reverse('lm_detail', kwargs={'pk': self.lm.pk})).content.decode()
        self.assertIn(f'Sudah ditelusuri lewat {k.nomor}', isi)
        self.assertNotIn('sinyal=KONTROL+CLOSE', isi)

        url = reverse('lm_korektif_ubah', kwargs={'pk': k.pk})
        payload = {'versi': 1, 'tetap': True, 'tanggal': '2026-12-14', 'pelaksana': 'Andi', 'bay': 'Line Bosowa',
                   'rtu': 'RTU-01', 'nama_sinyal': 'KONTROL CLOSE', 'jenis_sinyal': 'RC', 'asdu_ioa': '45/3001',
                   'protokol': 'IEC 104', 'temuan': 'Relay interposing\nmacet', 'team_leader': 'Dedi',
                   'mengetahui': 'Citra', 'data': {'item': {'3.5': {'hasil': 'Tidak kerja', 'status': 'NOK'}}}}
        j = self._post_json(url, payload).json()
        self.assertEqual((j['versi'], j['berubah'], j['ringkas']['nok']), (2, True, 1))
        k.refresh_from_db()
        self.assertEqual((k.tanggal, k.rtu, k.temuan), (date(2026, 12, 14), 'RTU-01', 'Relay interposing\nmacet'))
        self.assertEqual(self._post_json(url, payload).status_code, 409)
        payload.update(versi=2, protokol='Modbus')
        self.assertEqual(self._post_json(url, payload).status_code, 400)
        payload.update(protokol='', jenis_sinyal='XX')
        self.assertEqual(self._post_json(url, payload).status_code, 400)

    def test_corrective_langsung(self):
        """Tanpa ?lm= : Corrective LM berdiri sendiri, gardu induknya dipilih di form."""
        resp = self.client.post(reverse('lm_korektif_baru') + '?lm=bukanhashid', {
            'lokasi': self.lokasi.pk, 'nama_gi': '', 'area': 'Kendari', 'tanggal': '2026-12-16',
            'jenis_sinyal': 'TM', 'bay': 'Trafo-1', 'nama_sinyal': 'P'})
        k = CorrectiveLM.objects.exclude(pk=self.k.pk).get()
        self.assertRedirects(resp, reverse('lm_korektif_ubah', kwargs={'pk': k.pk}))
        self.assertEqual((k.lm, k.nama_gi, k.area, k.pelaksana), (None, 'GI TELLO', 'Kendari', ''))
        isi = self.client.get(reverse('lm_korektif_detail', kwargs={'pk': k.pk})).content.decode()
        self.assertIn('tidak merujuk LM BASIC', isi)
        # Wajib: gardu induk, tanggal, jenis.
        resp = self.client.post(reverse('lm_korektif_baru'), {'area': 'Makassar'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(set(resp.context['form'].errors), {'lokasi', 'tanggal', 'jenis_sinyal'})

    def test_ubah_data_corrective(self):
        lain = SiteLocation.objects.create(nama='PALU BARU')
        url = reverse('lm_korektif_data', kwargs={'pk': self.k.pk})
        self.assertNotIn('jenis_sinyal', self.client.get(url).context['form'].fields)
        resp = self.client.post(url, {'lokasi': lain.pk, 'nama_gi': '', 'area': 'Palu', 'jenis_sinyal': 'RC'})
        self.assertRedirects(resp, reverse('lm_korektif_detail', kwargs={'pk': self.k.pk}))
        self.k.refresh_from_db()
        self.assertEqual((self.k.lokasi, self.k.nama_gi, self.k.area, self.k.jenis_sinyal),
                         (lain, 'GI PALU BARU', 'Palu', 'TSD'))

    def test_ekspor(self):
        resp = self.client.get(reverse('lm_ekspor', kwargs={'pk': self.lm.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('LM GI Tello', resp['Content-Disposition'])
        self.assertEqual(_buka(resp.content).sheetnames, ['LM BASIC'])
        resp = self.client.get(reverse('lm_korektif_ekspor', kwargs={'pk': self.k.pk}))
        self.assertIn('CLM GI Tello TSD Line Bosowa', resp['Content-Disposition'])
        self.assertEqual(_buka(resp.content).sheetnames, ['CORR LM'])

    def test_hapus_soft(self):
        resp = self.client.post(reverse('lm_korektif_hapus', kwargs={'pk': self.k.pk}))
        self.assertRedirects(resp, reverse('lm_list') + '?jenis=korektif')
        self.assertTrue(CorrectiveLM.objects.get(pk=self.k.pk).is_deleted)
        self.assertEqual(self.client.get(reverse('lm_korektif_detail', kwargs={'pk': self.k.pk})).status_code, 404)
        # LM BASIC dihapus: Corrective LM yang menelusurinya tetap ada (dokumen terpisah).
        k2 = self._korektif_lain(lm=self.lm, bay='Trafo-1')
        resp = self.client.post(reverse('lm_hapus', kwargs={'pk': self.lm.pk}))
        self.assertRedirects(resp, reverse('lm_list'))
        self.lm.refresh_from_db()
        self.assertEqual((self.lm.is_deleted, self.lm.deleted_by), (True, self.tek))
        self.assertEqual(self.client.get(reverse('lm_detail', kwargs={'pk': self.lm.pk})).status_code, 404)
        self.assertNotIn('GI Tello', self.client.get(reverse('lm_list')).content.decode())
        resp = self.client.get(reverse('lm_korektif_detail', kwargs={'pk': k2.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('sudah dihapus', resp.content.decode())
        self.assertNotIn(reverse('lm_detail', kwargs={'pk': self.lm.pk}), resp.content.decode())


class AksesTest(DasarLM):

    def _post_json(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type='application/json')

    def test_viewer_hanya_melihat(self):
        self.client.force_login(_user('viewer', 'viewer'))
        for url in (reverse('lm_list'), reverse('lm_list') + '?jenis=korektif',
                    reverse('lm_detail', kwargs={'pk': self.lm.pk}),
                    reverse('lm_korektif_detail', kwargs={'pk': self.k.pk}),
                    reverse('lm_ekspor', kwargs={'pk': self.lm.pk}),
                    reverse('lm_korektif_ekspor', kwargs={'pk': self.k.pk})):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        for url in (reverse('lm_baru'), reverse('lm_baru_basic'), reverse('lm_korektif_baru'),
                    reverse('lm_ubah', kwargs={'pk': self.lm.pk}),
                    reverse('lm_isian', kwargs={'pk': self.lm.pk}),
                    reverse('lm_korektif_data', kwargs={'pk': self.k.pk}),
                    reverse('lm_korektif_ubah', kwargs={'pk': self.k.pk})):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self._post_json(reverse('lm_isian', kwargs={'pk': self.lm.pk}),
                                         {'versi': 1, 'data': self.lm.data}).status_code, 403)
        self.assertEqual(self.client.post(reverse('lm_korektif_baru'), {'jenis_sinyal': 'TSD'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('lm_hapus', kwargs={'pk': self.lm.pk})).status_code, 403)
        self.assertEqual(self.client.post(reverse('lm_korektif_ttd', kwargs={'pk': self.k.pk}),
                                          {'peran': 'engineer'}).status_code, 403)

    def test_am_bisa_isi_tapi_tidak_hapus(self):
        self.client.force_login(_user('am', 'asisten_manager'))
        self.assertEqual(self.client.get(reverse('lm_isian', kwargs={'pk': self.lm.pk})).status_code, 200)
        self.assertEqual(self.client.post(reverse('lm_korektif_hapus', kwargs={'pk': self.k.pk})).status_code, 403)
        isi = self.client.get(reverse('lm_detail', kwargs={'pk': self.lm.pk})).content.decode()
        self.assertNotIn(reverse('lm_hapus', kwargs={'pk': self.lm.pk}), isi)
        self.assertIn(reverse('lm_korektif_baru') + '?lm=', isi)
        isi = self.client.get(reverse('lm_korektif_detail', kwargs={'pk': self.k.pk})).content.decode()
        self.assertIn(reverse('lm_korektif_ubah', kwargs={'pk': self.k.pk}), isi)
        self.assertNotIn(reverse('lm_korektif_hapus', kwargs={'pk': self.k.pk}), isi)

    def test_management_tanpa_aksi_tulis(self):
        self.client.force_login(_user('mgmt', 'management'))
        dashboard = self.client.get(reverse('dashboard')).content.decode()
        self.assertIn(f'href="{reverse("lm_list")}"', dashboard)
        CorrectiveLM.objects.all().delete()             # tab kosong juga menawarkan tombol "Buat"
        for url in (reverse('lm_list'), reverse('lm_list') + '?jenis=korektif',
                    reverse('lm_detail', kwargs={'pk': self.lm.pk}),
                    reverse('lm_korektif_detail', kwargs={'pk': self._korektif_lain(lm=self.lm).pk})):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                isi = resp.content.decode()
                for tag in re.findall(r'<form\b[^>]*>', isi, flags=re.I):
                    if re.search(r'method=["\']post["\']', tag, flags=re.I):
                        aksi = re.search(r'action=["\']([^"\']*)["\']', tag)
                        self.assertTrue(aksi and any(a in aksi.group(1) for a in AKSI_FORM_BOLEH), tag)
                self.assertFalse([t for t in POLA_TAUTAN_UBAH.findall(isi) if t not in TAUTAN_BACA])
                self.assertNotIn(reverse('lm_korektif_baru'), isi)
        self.assertEqual(self._post_json(reverse('lm_korektif_ubah', kwargs={'pk': self.k.pk}),
                                         {'versi': 1}).status_code, 403)


class TtdTest(MediaTtdMixin, DasarLM):
    """TTD Engineer UP2B lalu AM, per formulir; selama ada TTD, formulir itu terkunci."""

    def setUp(self):
        super().setUp()
        beri_ttd(self.tek)
        self.am = beri_ttd(_user('am', 'asisten_manager'))
        self.url = reverse('lm_detail', kwargs={'pk': self.lm.pk})

    def _ttd(self, user, peran):
        self.client.force_login(user)
        return self.client.post(reverse('lm_ttd', kwargs={'pk': self.lm.pk}), {'peran': peran})

    def _batal(self, user, peran):
        self.client.force_login(user)
        return self.client.post(reverse('lm_ttd_batal', kwargs={'pk': self.lm.pk}), {'peran': peran})

    def test_alur_engineer_lalu_am(self):
        from notifikasi.models import Notifikasi
        self.assertRedirects(self._ttd(self.tek, 'engineer'), self.url)
        self.lm.refresh_from_db()
        self.assertEqual(self.lm.status_ttd, 'engineer')
        self.assertEqual(self.lm.ttd_engineer, self.tek)
        self.assertEqual(self.lm.ttd_engineer_nama, self.tek.profile.get_display_name())
        self.assertTrue(self.lm.ttd_engineer_gambar.startswith('data:image/png;base64,'))
        notif = Notifikasi.objects.get(user=self.am, tipe='lm_ttd_am')
        self.assertEqual(notif.judul, 'LM BASIC SCADA Menunggu TTD AM')
        self.assertEqual(notif.url, self.url)
        self.assertTrue(AuditLog.objects.filter(model_name='LeadMeasure', detail__contains='TTD Engineer').exists())

        self.assertRedirects(self._ttd(self.am, 'am'), self.url)
        self.lm.refresh_from_db()
        self.assertEqual(self.lm.status_ttd, 'selesai')
        self.assertEqual(self.lm.nama_mengetahui, self.am.profile.get_display_name())
        isi = self.client.get(self.url).content.decode()
        self.assertIn(self.lm.ttd_engineer_gambar, isi)
        self.assertIn(self.lm.ttd_am_gambar, isi)

    def test_urutan_dan_peran_dijaga(self):
        self.assertEqual(self._ttd(self.am, 'engineer').status_code, 403)
        self.assertEqual(self._ttd(self.tek, 'am').status_code, 403)
        self._ttd(self.am, 'am')                       # AM sebelum Engineer: ditolak
        self.lm.refresh_from_db()
        self.assertIsNone(self.lm.ttd_am_at)
        self.client.force_login(_user('mgmt', 'management'))
        self.assertEqual(self.client.post(reverse('lm_ttd', kwargs={'pk': self.lm.pk}),
                                          {'peran': 'engineer'}).status_code, 403)
        self.assertEqual(self.client.get(reverse('lm_ttd', kwargs={'pk': self.lm.pk})).status_code, 405)

    def test_tanpa_gambar_profil_tidak_tersimpan(self):
        tek2 = _user('tek2', 'technician')
        resp = self._ttd(tek2, 'engineer')
        self.assertRedirects(resp, self.url)
        self.lm.refresh_from_db()
        self.assertIsNone(self.lm.ttd_engineer_at)
        pesan = [str(m) for m in resp.wsgi_request._messages]
        self.assertTrue(any('Profil' in m for m in pesan), pesan)

    def test_terkunci_setelah_ttd(self):
        self._ttd(self.tek, 'engineer')
        isi = self.client.get(self.url).content.decode()
        for nama in ('lm_isian', 'lm_ubah', 'lm_hapus'):
            self.assertNotIn(reverse(nama, kwargs={'pk': self.lm.pk}), isi, nama)
        # Menelusuri temuan LM yang sudah ditandatangani justru alur normalnya.
        self.assertIn(reverse('lm_korektif_baru') + '?lm=', isi)
        self.assertRedirects(self.client.get(reverse('lm_isian', kwargs={'pk': self.lm.pk})), self.url)
        self.assertRedirects(self.client.get(reverse('lm_ubah', kwargs={'pk': self.lm.pk})), self.url)
        resp = self.client.post(reverse('lm_isian', kwargs={'pk': self.lm.pk}),
                                data=json.dumps({'versi': self.lm.versi, 'data': self.lm.data}),
                                content_type='application/json')
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(resp.json()['terkunci'])
        self.assertIn('LM BASIC ini sudah ditandatangani', resp.json()['error'])
        self.client.post(reverse('lm_hapus', kwargs={'pk': self.lm.pk}))
        self.lm.refresh_from_db()
        self.assertFalse(self.lm.is_deleted)
        # TTD berlaku per formulir: Corrective LM yang merujuknya tidak ikut terkunci.
        self.k.refresh_from_db()
        self.assertFalse(self.k.terkunci)
        self.assertEqual(self.client.get(reverse('lm_korektif_ubah', kwargs={'pk': self.k.pk})).status_code, 200)

    def test_pembatalan(self):
        self._ttd(self.tek, 'engineer')
        self._ttd(self.am, 'am')
        # Engineer tidak bisa menarik TTD-nya selama AM sudah menandatangani.
        self.assertEqual(self._batal(self.tek, 'engineer').status_code, 403)
        self.assertEqual(self._batal(_user('tek3', 'technician'), 'am').status_code, 403)
        self._batal(self.am, 'am')
        self._batal(self.tek, 'engineer')
        self.lm.refresh_from_db()
        self.assertFalse(self.lm.terkunci)
        self.assertEqual(self.lm.ttd_engineer_gambar, '')
        self.assertEqual(self.client.get(reverse('lm_isian', kwargs={'pk': self.lm.pk})).status_code, 200)
        # AM boleh mengembalikan TTD Engineer untuk diperbaiki.
        self._ttd(self.tek, 'engineer')
        self._batal(self.am, 'engineer')
        self.lm.refresh_from_db()
        self.assertIsNone(self.lm.ttd_engineer_at)

    def test_excel_memuat_nama_penanda_tangan(self):
        self._ttd(self.tek, 'engineer')
        self._ttd(self.am, 'am')
        self.lm.refresh_from_db()
        wb = _buka(self.client.get(reverse('lm_ekspor', kwargs={'pk': self.lm.pk})).content)
        ws = wb[ekspor.SHEET_LM]
        nilai = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
        tgl = f'{timezone.localdate():%d-%m-%Y}'
        self.assertIn(f'( {self.lm.ttd_engineer_nama} / {tgl} )', nilai)
        self.assertIn(f'( {self.lm.ttd_am_nama} / {tgl} )', nilai)
        self.assertIn('Engineer UP2B Sistem Makassar', nilai)
        # Corrective LM tidak ikut tertandatangani oleh TTD LM BASIC.
        corr = _buka(self.client.get(reverse('lm_korektif_ekspor', kwargs={'pk': self.k.pk})).content)['CORR LM']
        self.assertEqual(corr['E50'].value, 'Nama / Tanggal :')


class KorektifTtdTest(MediaTtdMixin, DasarLM):
    """Corrective LM ditandatangani sendiri — Engineer UP2B lalu AM, sama dengan LM BASIC."""

    def setUp(self):
        super().setUp()
        beri_ttd(self.tek)
        self.am = beri_ttd(_user('am', 'asisten_manager'))
        self.url = reverse('lm_korektif_detail', kwargs={'pk': self.k.pk})

    def _post(self, user, nama, peran, k=None):
        self.client.force_login(user)
        return self.client.post(reverse(nama, kwargs={'pk': (k or self.k).pk}), {'peran': peran})

    def test_alur_dan_kunci(self):
        from notifikasi.models import Notifikasi
        self.assertEqual(self._post(self.am, 'lm_korektif_ttd', 'engineer').status_code, 403)
        self.assertRedirects(self._post(self.tek, 'lm_korektif_ttd', 'engineer'), self.url)
        self.k.refresh_from_db()
        self.assertEqual(self.k.status_ttd, 'engineer')
        self.assertTrue(self.k.ttd_engineer_gambar.startswith('data:image/png;base64,'))
        notif = Notifikasi.objects.get(user=self.am, tipe='lm_ttd_am')
        self.assertEqual((notif.judul, notif.url), ('Corrective LM SCADA Menunggu TTD AM', self.url))
        self.assertIn(self.k.nomor, notif.pesan)
        self.assertTrue(AuditLog.objects.filter(model_name='CorrectiveLM', detail__contains='TTD Engineer').exists())
        # LM BASIC yang dirujuknya tidak ikut tertandatangani.
        self.lm.refresh_from_db()
        self.assertFalse(self.lm.terkunci)

        isi = self.client.get(self.url).content.decode()
        self.assertIn(self.k.ttd_engineer_gambar, isi)
        for nama in ('lm_korektif_ubah', 'lm_korektif_data', 'lm_korektif_hapus'):
            self.assertNotIn(reverse(nama, kwargs={'pk': self.k.pk}), isi, nama)
        self.assertRedirects(self.client.get(reverse('lm_korektif_ubah', kwargs={'pk': self.k.pk})), self.url)
        self.assertRedirects(self.client.get(reverse('lm_korektif_data', kwargs={'pk': self.k.pk})), self.url)
        resp = self.client.post(reverse('lm_korektif_ubah', kwargs={'pk': self.k.pk}),
                                data=json.dumps({'versi': self.k.versi}), content_type='application/json')
        self.assertEqual(resp.status_code, 409)
        self.assertIn('Corrective LM ini sudah ditandatangani', resp.json()['error'])
        self.client.post(reverse('lm_korektif_data', kwargs={'pk': self.k.pk}),
                         {'lokasi': self.lokasi.pk, 'nama_gi': 'GI Lain', 'area': 'Palu'})
        self.client.post(reverse('lm_korektif_hapus', kwargs={'pk': self.k.pk}))
        self.k.refresh_from_db()
        self.assertEqual((self.k.nama_gi, self.k.is_deleted), ('GI Tello', False))

        self.assertRedirects(self._post(self.am, 'lm_korektif_ttd', 'am'), self.url)
        self.k.refresh_from_db()
        self.assertEqual((self.k.status_ttd, self.k.nama_mengetahui),
                         ('selesai', self.am.profile.get_display_name()))
        corr = _buka(self.client.get(reverse('lm_korektif_ekspor', kwargs={'pk': self.k.pk})).content)['CORR LM']
        self.assertIn(self.k.ttd_am_nama, corr['E50'].value)
        palsu = WeasyPalsu()
        with palsu.pasang():
            self.client.get(reverse('lm_korektif_pdf', kwargs={'pk': self.k.pk}))
        self.assertIn(self.k.ttd_engineer_gambar, palsu.html[0])
        self.assertIn(self.k.ttd_am_gambar, palsu.html[0])

        # Batal: AM dulu, lalu Engineer — isi terbuka lagi.
        self.assertEqual(self._post(self.tek, 'lm_korektif_ttd_batal', 'engineer').status_code, 403)
        self._post(self.am, 'lm_korektif_ttd_batal', 'am')
        self._post(self.tek, 'lm_korektif_ttd_batal', 'engineer')
        self.k.refresh_from_db()
        self.assertFalse(self.k.terkunci)
        self.assertEqual(self.client.get(reverse('lm_korektif_ubah', kwargs={'pk': self.k.pk})).status_code, 200)

    def test_formulir_kosong_belum_bisa_ttd(self):
        k = self._korektif_lain()                    # tanpa bay maupun nama sinyal
        resp = self._post(self.tek, 'lm_korektif_ttd', 'engineer', k)
        self.assertRedirects(resp, reverse('lm_korektif_detail', kwargs={'pk': k.pk}))
        k.refresh_from_db()
        self.assertIsNone(k.ttd_engineer_at)
        self.assertIn(k.pesan_belum_siap, [str(m) for m in resp.wsgi_request._messages])


class PdfLmTest(MediaTtdMixin, DasarLM):

    def setUp(self):
        super().setUp()
        self.client.force_login(beri_ttd(self.tek))

    def test_pdf_lm_basic(self):
        self.client.post(reverse('lm_ttd', kwargs={'pk': self.lm.pk}), {'peran': 'engineer'})
        self.lm.refresh_from_db()
        palsu = WeasyPalsu()
        with palsu.pasang():
            resp = self.client.get(reverse('lm_pdf', kwargs={'pk': self.lm.pk}))
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertIn('LM GI Tello 2026-12-12.pdf', resp['Content-Disposition'])
        html = palsu.html[0]
        self.assertEqual(html.count('<section class="halaman">'), 1)   # LM BASIC saja
        self.assertIn(f'<title>{self.lm.nomor} — LM BASIC GI Tello</title>', html)
        self.assertIn('FORM PENGECEKAN KESIAPAN BAY SCADA GARDU INDUK', html)
        self.assertNotIn('FORM CORRECTIVE LEAD MEASURE SCADA', html)
        self.assertIn(self.lm.ttd_engineer_gambar, html)
        self.assertIn('Engineer UP2B Sistem Makassar', html)
        self.assertIn('Line Bosowa', html)
        self.assertNotIn('<script src', html)

    def test_pdf_corrective_dan_cadangan_html(self):
        palsu = WeasyPalsu()
        with palsu.pasang():
            resp = self.client.get(reverse('lm_korektif_pdf', kwargs={'pk': self.k.pk}))
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertIn('CLM GI Tello TSD Line Bosowa PMT 2026-12-13.pdf', resp['Content-Disposition'])
        html = palsu.html[0]
        self.assertEqual(html.count('<section class="halaman">'), 1)
        self.assertEqual(html.count('FORM CORRECTIVE LEAD MEASURE SCADA'), 1)
        self.assertNotIn('FORM PENGECEKAN KESIAPAN BAY', html)
        self.assertIn('Kabel putus', html)
        with mock.patch.dict(sys.modules, {'weasyprint': None}):
            resp = self.client.get(reverse('lm_pdf', kwargs={'pk': self.lm.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Ctrl+P', resp.content.decode())

    def test_viewer_boleh_unduh_pdf(self):
        self.client.force_login(_user('viewer', 'viewer'))
        with WeasyPalsu().pasang():
            self.assertEqual(self.client.get(reverse('lm_pdf', kwargs={'pk': self.lm.pk})).status_code, 200)
            self.assertEqual(self.client.get(reverse('lm_korektif_pdf', kwargs={'pk': self.k.pk})).status_code,
                             200)


@skipUnless(connection.vendor == 'postgresql', 'butuh DDL di dalam transaksi (PostgreSQL)')
class MigrasiKorektifMandiriTest(TestCase):
    """0002–0004: Corrective LM lama (menumpang LM) jadi dokumen mandiri tanpa kehilangan isi.

    Migrasinya dijalankan mundur-maju di dalam transaksi tes — PostgreSQL membatalkan DDL bersama
    isinya saat tes selesai, jadi tidak ada flush seperti TransactionTestCase. Constraint dibuat
    IMMEDIATE supaya ALTER TABLE tidak ditolak karena "pending trigger events".
    """

    awal = [('lm_scada', '0001_initial')]
    akhir = [('lm_scada', '0004_korektif_wajib')]

    def test_identitas_ttd_dan_hapus_disalin(self):
        with connection.cursor() as c:
            c.execute('SET CONSTRAINTS ALL IMMEDIATE')
        executor = MigrationExecutor(connection)
        executor.migrate(self.awal)
        apps = executor.loader.project_state(self.awal).apps
        User = apps.get_model('auth', 'User')
        Lokasi = apps.get_model('devices', 'SiteLocation')
        LM = apps.get_model('lm_scada', 'LeadMeasure')
        CLM = apps.get_model('lm_scada', 'CorrectiveLM')
        tek = User.objects.create(username='tek-migrasi')
        lokasi = Lokasi.objects.create(nama='TELLO')
        waktu = timezone.make_aware(datetime(2026, 12, 15, 9, 0))
        lm = LM.objects.create(nomor='LM-202612-0001', lokasi=lokasi, nama_gi='GI Tello', area='Palu',
                               tanggal=date(2026, 12, 12), ttd_engineer=tek, ttd_engineer_nama='Tek',
                               ttd_engineer_gambar='data:image/png;base64,AAA', ttd_engineer_at=waktu)
        mati = LM.objects.create(nomor='LM-202612-0002', lokasi=lokasi, nama_gi='GI Mati', tanggal=date(2026, 12, 1),
                                 is_deleted=True, deleted_by=tek)
        k1 = CLM.objects.create(lm=lm, jenis_sinyal='TSD', bay='Line-1', urutan=1)
        k2 = CLM.objects.create(lm=lm, jenis_sinyal='TM', bay='Trafo-1', urutan=2, tanggal=date(2026, 12, 14))
        k3 = CLM.objects.create(lm=mati, jenis_sinyal='RC', bay='Line-2', urutan=1)

        executor = MigrationExecutor(connection)
        executor.migrate(self.akhir)
        CLM = executor.loader.project_state(self.akhir).apps.get_model('lm_scada', 'CorrectiveLM')

        k1, k2, k3 = (CLM.objects.get(pk=k.pk) for k in (k1, k2, k3))
        self.assertEqual((k1.lokasi_id, k1.nama_gi, k1.area, k1.tanggal),
                         (lokasi.pk, 'GI Tello', 'Palu', date(2026, 12, 12)))
        self.assertEqual(k2.tanggal, date(2026, 12, 14))      # tanggal sendiri tidak ditimpa
        # TTD LM dulu berlaku untuk corrective-nya → tetap tertandatangani & terkunci.
        self.assertEqual((k1.ttd_engineer_id, k1.ttd_engineer_nama, k1.ttd_engineer_gambar, k1.ttd_engineer_at),
                         (tek.pk, 'Tek', 'data:image/png;base64,AAA', waktu))
        self.assertEqual(k1.lm_id, lm.pk)                     # rujukan "ditelusuri dari" tetap
        # Corrective milik LM terhapus dulu tidak terlihat → tetap tidak terlihat.
        self.assertEqual((k3.is_deleted, k3.deleted_by_id), (True, tek.pk))
        self.assertFalse(k1.is_deleted)
        nomor = sorted(CLM.objects.values_list('nomor', flat=True))
        self.assertEqual(len(set(nomor)), 3)
        self.assertTrue(all(re.fullmatch(r'CLM-\d{6}-\d{4}', n) for n in nomor), nomor)
