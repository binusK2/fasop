"""Point to Point SCADA.

1. Spesifikasi formulir: jumlah kolom web = kolom Excel, daftar point baku sah,
   validasi menolak isian yang tidak bisa dicetak ke formulir.
2. Ekspor Excel: kepala dari templat baku, sel digabung per point, centang
   Wingdings 2, blok tanda tangan.
3. View: buat P2P → lembar baku, simpan isian (versi optimistis), soft delete.
4. Akses: Viewer/Management hanya melihat — tanpa form POST maupun tautan ubah.
5. TTD digital Pengawas UP2B Sistem Makassar: peran, kunci isian, pembatalan,
   Excel & PDF.
"""
import io
import json
import re
from datetime import date

import openpyxl
from django.test import TestCase
from django.urls import reverse
from openpyxl.utils import column_index_from_string

from auditlog.models import AuditLog
from devices.models import SiteLocation
from devices.tests_management import AKSI_FORM_BOLEH, POLA_TAUTAN_UBAH, TAUTAN_BACA, _user
from devices.tests_ttd import MediaTtdMixin, WeasyPalsu, beri_ttd

from . import ekspor, formulir
from .models import LembarP2P, P2P


def _isi_tss(data):
    """Isi lembar TSS baku seperti contoh formulir BANTAENG SMELTER."""
    for i, t in enumerate(data['titik']):
        t['l'], t['m'], t['h'] = str(86 + i), '1', '0'
        for lk in t['langkah']:
            lk.update(ied='11.44.05.343', hmi='11.44.05.400', rcc='11.44.06.000',
                      event_list='ya', alarm_list='ya', annunciator='tidak', rcc_event='ya', hasil='ok')
    data['titik'][1]['langkah'][0]['hasil'] = 'nok'
    data['titik'][2]['ket'] = 'N/A'
    for lk in data['titik'][2]['langkah']:
        lk['hasil'] = ''
    return data


class FormulirTest(TestCase):

    def test_kepala_web_sama_lebar_dengan_kolom(self):
        for kode, j in formulir.JENIS.items():
            with self.subTest(kode=kode):
                # Satu baris kepala penuh = colspan baris 1 (sel rowspan 2 ikut terhitung).
                self.assertEqual(sum(c for _, c, _ in j.kepala_web[0]), len(j.kolom))
                bawah = sum(c for _, c, r in j.kepala_web[1])
                atas_satu_baris = sum(c for _, c, r in j.kepala_web[0] if r == 1)
                self.assertEqual(bawah, atas_satu_baris)

    def test_kolom_excel_urut_dan_di_dalam_formulir(self):
        for kode, j in formulir.JENIS.items():
            with self.subTest(kode=kode):
                akhir = column_index_from_string(j.kolom_akhir)
                urut = [column_index_from_string(k.kolom_excel) for k in j.kolom]
                self.assertEqual(urut, sorted(urut))
                self.assertEqual(len(set(urut)), len(urut), 'dua kolom menulis ke sel yang sama')
                self.assertLess(max(urut), akhir)
                for rng in j.tanda_tangan + (j.kolom_catatan,):
                    a, _, b = rng.partition(':')
                    self.assertLessEqual(column_index_from_string(b or a), akhir)

    def test_templat_baku_cocok_dengan_spesifikasi(self):
        """Kepala tabel di templat ada di baris & kolom yang dipakai ekspor."""
        for kode, j in formulir.JENIS.items():
            with self.subTest(kode=kode):
                ws = openpyxl.load_workbook(ekspor.ASET / f'{kode}.xlsx').active
                self.assertIn('POINT-TO-POINT', ws['A2'].value)
                baris_kepala = next(r for r in range(1, j.kepala_akhir + 1) if ws.cell(r, 2).value == 'Nama Substation')
                kolom = {k.kunci: k for k in j.kolom}
                self.assertIn('No', str(ws[f'{kolom["no"].kolom_excel}{baris_kepala}'].value))
                self.assertIn('Bay', str(ws[f'{kolom["bay"].kolom_excel}{baris_kepala}'].value))
                self.assertIn('GI', str(ws[f'B{int(j.sel_gi[1:])}'].value).upper())
                self.assertEqual(len(ws._images), 1, 'logo PLN')
                # Templat tidak membawa isian contoh (nama orang, data GI lain).
                self.assertEqual(len(ws.parent.sheetnames), 1)
                self.assertLessEqual(ws.max_row, j.kepala_akhir + 1)

    def test_data_baku_sah_dan_sesuai_formulir(self):
        jumlah = {'tm': 20, 'tss': 19, 'tsd': 8, 'rcd': 4}
        for kode in formulir.JENIS:
            with self.subTest(kode=kode):
                data = formulir.data_baku(kode, 'SMLTR-3')
                self.assertEqual(len(data['titik']), jumlah[kode])
                self.assertEqual(formulir.bersihkan_data(kode, data), data)
        tm = formulir.data_baku('tm', 'KOPEL')
        f = [t for t in tm['titik'] if t['nama'] == 'F']
        self.assertEqual([t['bay'] for t in f], ['Busbar-1', 'Busbar-2'])
        self.assertEqual([lk['input'] for lk in f[0]['langkah']], ['49.00', '50.00', '51.00'])
        self.assertEqual(next(t for t in tm['titik'] if t['nama'] == 'Ir')['bay'], 'KOPEL')
        self.assertEqual(len(next(t for t in tm['titik'] if t['nama'] == 'P')['langkah']), 5)
        tsd = formulir.data_baku('tsd')
        lr = next(t for t in tsd['titik'] if t['nama'] == 'LR')
        self.assertEqual([lk['input'] for lk in lr['langkah']], ['Remote', 'Local', 'Invalid'])
        self.assertEqual([lk['injeksi'] for lk in lr['langkah']], ['2', '1', '0'])
        rcd = formulir.data_baku('rcd')['titik'][0]
        self.assertEqual([(lk['status'], lk['lr']) for lk in rcd['langkah']],
                         [('Open', 'L'), ('Open', 'R'), ('Close', 'L'), ('Close', 'R')])

    def test_alamat_sama_dengan_rumus_formulir(self):
        self.assertEqual(formulir.alamat({'l': '86', 'm': '1', 'h': '0'}), '342')
        self.assertEqual(formulir.alamat({'l': '17', 'm': '129', 'h': '0'}), str(17 + 129 * 256))
        self.assertEqual(formulir.alamat({'l': '1', 'm': '0', 'h': '2'}), str(1 + 2 * 65536))
        self.assertEqual(formulir.alamat({'l': '', 'm': '', 'h': ''}), '')

    def test_validasi_menolak_isian_rusak(self):
        def data_dengan(**ubah):
            d = formulir.data_baku('tss')
            d['titik'] = d['titik'][:1]
            d['titik'][0].update(ubah)
            return d
        for d, pesan in (
                (data_dengan(l='256'), '0–255'),
                (data_dengan(m='1.5'), '0–255'),
                (data_dengan(h='abc'), '0–255'),
                (data_dengan(langkah=[]), 'minimal satu'),
                (data_dengan(kunci='../x'), 'Penanda'),
                (data_dengan(nama='x' * 201), 'terlalu panjang'),
                ({'titik': 'bukan list'}, 'tidak lengkap')):
            with self.subTest(pesan=pesan):
                with self.assertRaisesRegex(formulir.DataTidakValid, pesan):
                    formulir.bersihkan_data('tss', d)
        d = formulir.data_baku('tss')
        d['titik'][0]['langkah'][0]['hasil'] = 'mantap'
        with self.assertRaises(formulir.DataTidakValid):
            formulir.bersihkan_data('tss', d)
        d = formulir.data_baku('tss')
        d['titik'][0]['langkah'][0]['event_list'] = 'v'
        with self.assertRaises(formulir.DataTidakValid):
            formulir.bersihkan_data('tss', d)
        d = formulir.data_baku('tss')
        d['titik'][1]['kunci'] = d['titik'][0]['kunci']
        with self.assertRaises(formulir.DataTidakValid):
            formulir.bersihkan_data('tss', d)

    def test_validasi_menormalkan_dan_membuang_field_asing(self):
        d = formulir.data_baku('rcd')
        t = d['titik'][0]
        t.update(l='17.0', m=' 129 ', nama='  CB\n1 ', palsu='<script>')
        t['langkah'][0]['tidak_ada'] = 'x'
        bersih = formulir.bersihkan_data('rcd', d)['titik'][0]
        self.assertEqual((bersih['l'], bersih['m'], bersih['nama']), ('17', '129', 'CB 1'))
        self.assertNotIn('palsu', bersih)
        self.assertNotIn('tidak_ada', bersih['langkah'][0])

    def test_status_titik(self):
        tm = formulir.data_baku('tm')['titik'][0]
        self.assertEqual(formulir.status_titik('tm', tm), 'belum')
        tm['hasil'] = 'ok'
        self.assertEqual(formulir.status_titik('tm', tm), 'ok')
        tss = formulir.data_baku('tss')['titik'][0]
        tss['langkah'][0]['hasil'] = 'ok'
        self.assertEqual(formulir.status_titik('tss', tss), 'belum')
        tss['langkah'][1]['hasil'] = 'nok'
        self.assertEqual(formulir.status_titik('tss', tss), 'nok')


class DasarP2P(TestCase):

    def setUp(self):
        self.lokasi = SiteLocation.objects.create(nama='GI BANTAENG SMELTER')
        self.tek = _user('tek', 'technician')
        self.p = P2P.objects.create(lokasi=self.lokasi, nama_gi='BANTAENG SMELTER 150kV',
                                    tanggal=date(2020, 12, 17), pengawas1_nama='RIZKY',
                                    pelaksana_instansi='PT SIEMENS INDONESIA', created_by=self.tek)
        self.tss = LembarP2P.objects.create(p2p=self.p, jenis='tss', nama_bay='SMLTR-3', urutan=1,
                                            data=_isi_tss(formulir.data_baku('tss', 'SMLTR-3')))
        self.rcd = LembarP2P.objects.create(p2p=self.p, jenis='rcd', nama_bay='SMLTR-3', urutan=2,
                                            data=formulir.data_baku('rcd', 'SMLTR-3'), catatan='CB uji ulang')


class EksporTest(DasarP2P):

    def _buka(self, isi):
        return openpyxl.load_workbook(io.BytesIO(isi))

    def test_nomor_dan_tanggal_formulir(self):
        self.assertRegex(self.p.nomor, r'^P2P-\d{6}-0001$')
        p2 = P2P.objects.create(lokasi=self.lokasi, nama_gi='X', tanggal=date(2026, 1, 1))
        self.assertTrue(p2.nomor.endswith('-0002'))
        self.assertEqual(ekspor.tanggal_panjang(date(2020, 12, 17)), 'KAMIS, 17 DESEMBER 2020')

    def test_satu_sheet_per_lembar_dengan_kepala_baku(self):
        wb = self._buka(ekspor.tulis_excel(self.p, [self.tss, self.rcd]))
        self.assertEqual(wb.sheetnames, ['TSS SMLTR-3', 'RCD SMLTR-3'])
        ws = wb['TSS SMLTR-3']
        self.assertIn('TELESIGNAL SINGLE', ws['A2'].value)
        self.assertEqual(ws['D9'].value, ': BANTAENG SMELTER 150kV')
        self.assertEqual(ws['D10'].value, ': KAMIS, 17 DESEMBER 2020')
        self.assertEqual(ws['B12'].value, 'Nama Substation')
        self.assertEqual(len(ws._images), 1, 'logo PLN ikut')
        self.assertEqual(ws.page_setup.orientation, 'landscape')
        self.assertTrue(ws.print_area)
        self.assertEqual(wb['RCD SMLTR-3']['C7'].value, 'BANTAENG SMELTER 150kV')

    def test_baris_point_digabung_seperti_formulir(self):
        ws = self._buka(ekspor.tulis_excel(self.p, [self.tss])).active
        gabung = {str(r) for r in ws.merged_cells.ranges}
        # 19 point × 2 baris uji, mulai baris 15. Nama substation digabung semua baris.
        self.assertIn('B15:B52', gabung)
        self.assertIn('C15:C16', gabung)       # No
        self.assertIn('E15:E16', gabung)       # Nama Point
        self.assertIn('T15:T16', gabung)       # Keterangan per point
        self.assertEqual(ws['C15'].value, 1)
        self.assertEqual(ws['E15'].value, 'AR')
        self.assertEqual((ws['G15'].value, ws['H15'].value, ws['I15'].value), (86, 1, 0))
        self.assertEqual(ws['F15'].value, 342)
        self.assertEqual(ws['J15'].value, '"0" OFF')
        self.assertEqual(ws['J16'].value, '"1" ON')
        self.assertEqual(ws['K15'].value, '11.44.05.343')
        # Centang memakai Wingdings 2 seperti formulir: P = ✓, O = ✗.
        self.assertEqual(ws['N15'].value, 'P')
        self.assertEqual(ws['N15'].font.name, 'Wingdings 2')
        self.assertEqual(ws['P15'].value, 'O')
        self.assertEqual(ws['R15'].value, 'P')         # OK
        self.assertIsNone(ws['S15'].value)
        self.assertEqual(ws['S17'].value, 'P')         # point 2 baris 1: NOK
        self.assertEqual(ws['T19'].value, 'N/A')

    def test_status_rcd_digabung_dua_baris(self):
        ws = self._buka(ekspor.tulis_excel(self.p, [self.rcd])).active
        gabung = {str(r) for r in ws.merged_cells.ranges}
        self.assertIn('C13:C16', gabung)       # No, 4 baris uji
        self.assertIn('J13:J14', gabung)       # Open
        self.assertIn('J15:J16', gabung)       # Close
        self.assertEqual((ws['J13'].value, ws['K13'].value, ws['K14'].value), ('Open', 'L', 'R'))

    def test_tanda_tangan_dan_catatan(self):
        ws = self._buka(ekspor.tulis_excel(self.p, [self.rcd])).active
        nilai = {c.value for row in ws.iter_rows(min_row=29) for c in row if c.value}
        for teks in ('Catatan :', 'CB uji ulang', 'Pengawas', 'Pelaksana', 'UP2B SISTEM MAKASSAR',
                     'PT SIEMENS INDONESIA', 'RIZKY'):
            self.assertIn(teks, nilai)

    def test_tm_hasil_per_point(self):
        data = formulir.data_baku('tm', 'KOPEL')
        data['titik'][1]['hasil'] = 'ok'
        tm = LembarP2P.objects.create(p2p=self.p, jenis='tm', nama_bay='KOPEL', data=data)
        ws = self._buka(ekspor.tulis_excel(self.p, [tm])).active
        gabung = {str(r) for r in ws.merged_cells.ranges}
        self.assertEqual(ws['E16'].value, 'F')
        self.assertIn('P16:P18', gabung)       # OK digabung 3 baris (49/50/51 Hz)
        self.assertEqual(ws['P16'].value, 'P')
        self.assertIn('R16:S16', gabung)       # Ket. per baris uji, dua kolom
        self.assertEqual(ws['L16'].value, '49.00')

    def test_lembar_kosong_tetap_terbentuk(self):
        kosong = LembarP2P.objects.create(p2p=self.p, jenis='tsd', nama_bay='SMLTR-3')
        ws = self._buka(ekspor.tulis_excel(self.p, [kosong])).active
        self.assertIn('TELESIGNAL DOUBLE', ws['A2'].value)

    def test_nama_sheet_kembar_dibedakan(self):
        lain = LembarP2P.objects.create(p2p=self.p, jenis='tss', nama_bay='SMLTR-3')
        wb = self._buka(ekspor.tulis_excel(self.p, [self.tss, lain]))
        self.assertEqual(wb.sheetnames, ['TSS SMLTR-3', 'TSS SMLTR-3 (2)'])


class ViewTest(DasarP2P):

    def setUp(self):
        super().setUp()
        self.client.force_login(self.tek)
        self.url_ubah = reverse('p2p_lembar_ubah', kwargs={'pk': self.tss.pk})

    def _post_json(self, payload, url=None):
        return self.client.post(url or self.url_ubah, data=json.dumps(payload),
                                content_type='application/json')

    def _payload(self, lembar, **ubah):
        p = {'versi': lembar.versi, 'nama_bay': lembar.nama_bay, 'tanggal': None,
             'catatan': lembar.catatan, 'data': lembar.data}
        p.update(ubah)
        return p

    def test_halaman_terbuka(self):
        for url in (reverse('p2p_list'), reverse('p2p_baru'),
                    reverse('p2p_detail', kwargs={'pk': self.p.pk}),
                    reverse('p2p_ubah', kwargs={'pk': self.p.pk}),
                    reverse('p2p_lembar_detail', kwargs={'pk': self.tss.pk}),
                    reverse('p2p_lembar_detail', kwargs={'pk': self.rcd.pk}),
                    self.url_ubah):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        isi = self.client.get(reverse('p2p_lembar_detail', kwargs={'pk': self.tss.pk})).content.decode()
        self.assertIn('KAMIS, 17 DESEMBER 2020', isi)
        self.assertIn('rowspan="38"', isi)     # kolom Nama Substation: 19 point × 2 baris
        # PK tidak pernah tampil mentah di URL (hashid).
        self.assertNotEqual(reverse('p2p_detail', kwargs={'pk': self.p.pk}).split('/')[-2], str(self.p.pk))

    def test_cari_di_daftar(self):
        lain = P2P.objects.create(lokasi=self.lokasi, nama_gi='GI LAIN', tanggal=date(2026, 1, 1))
        isi = self.client.get(reverse('p2p_list'), {'q': 'smltr-3'}).content.decode()
        self.assertIn('BANTAENG SMELTER', isi)
        self.assertNotIn(lain.nama_gi, isi)

    def test_buat_p2p_membuat_lembar_baku(self):
        resp = self.client.post(reverse('p2p_baru'), {
            'lokasi': self.lokasi.pk, 'nama_gi': '', 'tanggal': '2026-12-16', 'pekerjaan': 'Bay baru',
            'pengawas1_instansi': 'UP2B SISTEM MAKASSAR', 'pengawas2_instansi': 'UPP KITRING SULSEL',
            'pelaksana_instansi': 'PT ABC',
            'lembar-jenis': ['tm', 'tsd'], 'lembar-nama_bay': 'KOPEL', 'lembar-isi_baku': 'on'})
        p = P2P.objects.exclude(pk=self.p.pk).get()
        self.assertRedirects(resp, reverse('p2p_detail', kwargs={'pk': p.pk}))
        self.assertEqual(p.nama_gi, 'GI BANTAENG SMELTER')       # kosong = nama lokasi
        self.assertEqual(p.created_by, self.tek)
        lembar = list(p.lembar.all())
        self.assertEqual([(l.jenis, l.nama_bay) for l in lembar], [('tm', 'KOPEL'), ('tsd', 'KOPEL')])
        self.assertEqual(len(lembar[0].data['titik']), 20)
        self.assertTrue(AuditLog.objects.filter(app_label='p2p', action=AuditLog.CREATE).exists())

    def test_tambah_lembar_tanpa_baku(self):
        resp = self.client.post(reverse('p2p_lembar_tambah', kwargs={'pk': self.p.pk}),
                                {'lembar-jenis': ['tsd'], 'lembar-nama_bay': 'SMLTR-4'})
        l = LembarP2P.objects.get(nama_bay='SMLTR-4')
        self.assertRedirects(resp, reverse('p2p_lembar_ubah', kwargs={'pk': l.pk}))
        self.assertEqual(l.data, {'titik': []})
        self.assertEqual(l.urutan, 3)

    def test_simpan_isian(self):
        data = self.tss.data
        data['titik'][0]['langkah'][0]['rcc'] = '11.45.00.000'
        resp = self._post_json(self._payload(self.tss, data=data, catatan='Semua normal', tanggal='2020-12-18'))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.json()['berubah'])
        self.tss.refresh_from_db()
        self.assertEqual(self.tss.versi, 2)
        self.assertEqual(self.tss.data['titik'][0]['langkah'][0]['rcc'], '11.45.00.000')
        self.assertEqual((self.tss.catatan, self.tss.tanggal), ('Semua normal', date(2020, 12, 18)))
        self.assertEqual(self.tss.updated_by, self.tek)
        log = AuditLog.objects.get(app_label='p2p', model_name='LembarP2P', action=AuditLog.UPDATE)
        self.assertIn('NOK', log.detail)

    def test_simpan_tanpa_perubahan_tidak_menaikkan_versi(self):
        resp = self._post_json(self._payload(self.tss, tetap=True))
        self.assertFalse(resp.json()['berubah'])
        self.tss.refresh_from_db()
        self.assertEqual(self.tss.versi, 1)
        self.assertFalse(AuditLog.objects.filter(action=AuditLog.UPDATE).exists())

    def test_versi_lama_ditolak(self):
        self._post_json(self._payload(self.tss, catatan='versi 2'))
        resp = self._post_json(self._payload(self.tss, catatan='tertimpa?'))     # masih versi 1
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(resp.json()['bentrok'])
        self.tss.refresh_from_db()
        self.assertEqual(self.tss.catatan, 'versi 2')

    def test_isian_rusak_ditolak_tanpa_menyimpan(self):
        data = self.tss.data
        data['titik'][0]['l'] = '300'
        resp = self._post_json(self._payload(self.tss, data=data))
        self.assertEqual(resp.status_code, 400)
        self.assertIn('0–255', resp.json()['error'])
        resp = self._post_json(self._payload(self.tss, versi='1'))
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(self.url_ubah, data='bukan json', content_type='application/json')
        self.assertEqual(resp.status_code, 400)
        self.tss.refresh_from_db()
        self.assertEqual(self.tss.versi, 1)

    def test_ekspor(self):
        for url in (reverse('p2p_ekspor', kwargs={'pk': self.p.pk}),
                    reverse('p2p_lembar_ekspor', kwargs={'pk': self.rcd.pk})):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                self.assertIn('spreadsheetml', resp['Content-Type'])
                self.assertIn('BANTAENG SMELTER 150kV', resp['Content-Disposition'])
                openpyxl.load_workbook(io.BytesIO(resp.content))

    def test_hapus_lembar_dan_p2p_soft(self):
        self.client.post(reverse('p2p_lembar_hapus', kwargs={'pk': self.rcd.pk}))
        self.rcd.refresh_from_db()
        self.assertTrue(self.rcd.is_deleted)
        self.assertEqual(self.client.get(reverse('p2p_lembar_detail', kwargs={'pk': self.rcd.pk})).status_code, 404)
        isi = self.client.get(reverse('p2p_detail', kwargs={'pk': self.p.pk})).content.decode()
        self.assertNotIn(reverse('p2p_lembar_detail', kwargs={'pk': self.rcd.pk}), isi)

        self.client.post(reverse('p2p_hapus', kwargs={'pk': self.p.pk}))
        self.p.refresh_from_db()
        self.assertTrue(self.p.is_deleted)
        self.assertEqual(self.p.deleted_by, self.tek)
        self.assertEqual(self.client.get(reverse('p2p_detail', kwargs={'pk': self.p.pk})).status_code, 404)
        # Lembar milik P2P yang terhapus ikut tertutup.
        self.assertEqual(self.client.get(self.url_ubah).status_code, 404)
        self.assertNotIn('BANTAENG', self.client.get(reverse('p2p_list')).content.decode())


class AksesTest(DasarP2P):

    def _post_json(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type='application/json')

    def test_viewer_hanya_melihat(self):
        self.client.force_login(_user('viewer', 'viewer'))
        self.assertEqual(self.client.get(reverse('p2p_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('p2p_lembar_detail', kwargs={'pk': self.tss.pk})).status_code, 200)
        self.assertEqual(self.client.get(reverse('p2p_lembar_ekspor', kwargs={'pk': self.tss.pk})).status_code, 200)
        for url in (reverse('p2p_baru'), reverse('p2p_ubah', kwargs={'pk': self.p.pk}),
                    reverse('p2p_lembar_ubah', kwargs={'pk': self.tss.pk})):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        resp = self._post_json(reverse('p2p_lembar_ubah', kwargs={'pk': self.tss.pk}),
                               {'versi': 1, 'data': self.tss.data})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self.client.post(reverse('p2p_hapus', kwargs={'pk': self.p.pk})).status_code, 403)

    def test_am_bisa_isi_tapi_tidak_hapus(self):
        self.client.force_login(_user('am', 'asisten_manager'))
        self.assertEqual(self.client.get(reverse('p2p_lembar_ubah', kwargs={'pk': self.tss.pk})).status_code, 200)
        self.assertEqual(self.client.post(reverse('p2p_lembar_hapus', kwargs={'pk': self.tss.pk})).status_code, 403)
        isi = self.client.get(reverse('p2p_detail', kwargs={'pk': self.p.pk})).content.decode()
        self.assertNotIn(reverse('p2p_hapus', kwargs={'pk': self.p.pk}), isi)

    def test_management_tanpa_aksi_tulis(self):
        self.client.force_login(_user('mgmt', 'management'))
        dashboard = self.client.get(reverse('dashboard')).content.decode()
        self.assertIn(f'href="{reverse("p2p_list")}"', dashboard)
        for url in (reverse('p2p_list'),
                    reverse('p2p_detail', kwargs={'pk': self.p.pk}),
                    reverse('p2p_lembar_detail', kwargs={'pk': self.tss.pk}),
                    reverse('p2p_lembar_detail', kwargs={'pk': self.rcd.pk})):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                isi = resp.content.decode()
                for tag in re.findall(r'<form\b[^>]*>', isi, flags=re.I):
                    if re.search(r'method=["\']post["\']', tag, flags=re.I):
                        aksi = re.search(r'action=["\']([^"\']*)["\']', tag)
                        self.assertTrue(aksi and any(a in aksi.group(1) for a in AKSI_FORM_BOLEH), tag)
                self.assertFalse([t for t in POLA_TAUTAN_UBAH.findall(isi) if t not in TAUTAN_BACA])
        resp = self._post_json(reverse('p2p_lembar_ubah', kwargs={'pk': self.tss.pk}),
                               {'versi': 1, 'data': self.tss.data})
        self.assertEqual(resp.status_code, 403)


class TtdTest(MediaTtdMixin, DasarP2P):
    """TTD digital hanya di kolom Pengawas UP2B Sistem Makassar; setelahnya P2P terkunci."""

    def setUp(self):
        super().setUp()
        beri_ttd(self.tek)
        self.url = reverse('p2p_detail', kwargs={'pk': self.p.pk})

    def _ttd(self, user):
        self.client.force_login(user)
        return self.client.post(reverse('p2p_ttd', kwargs={'pk': self.p.pk}))

    def test_engineer_menandatangani_kolom_pengawas_up2b(self):
        self.assertRedirects(self._ttd(self.tek), self.url)
        self.p.refresh_from_db()
        nama = self.tek.profile.get_display_name()
        self.assertTrue(self.p.terkunci)
        self.assertEqual(self.p.ttd_pengawas_nama, nama)
        peran, instansi, nama1 = self.p.tanda_tangan()[0]
        self.assertEqual((instansi, nama1), ('UP2B SISTEM MAKASSAR', nama))
        # Kolom lain tetap nama ketikan, tanpa TTD digital.
        self.assertEqual([t['slot'] for t in self.p.kolom_ttd()[1:]], [None, None])
        isi = self.client.get(reverse('p2p_lembar_detail', kwargs={'pk': self.tss.pk})).content.decode()
        self.assertIn(self.p.ttd_pengawas_gambar, isi)
        self.assertEqual(isi.count('<img src="data:image/png'), 1)
        wb = openpyxl.load_workbook(io.BytesIO(
            self.client.get(reverse('p2p_lembar_ekspor', kwargs={'pk': self.tss.pk})).content))
        nilai = [c.value for ws in wb for row in ws.iter_rows() for c in row]
        self.assertIn(nama, nilai)
        self.assertNotIn('RIZKY', nilai)
        self.assertTrue(AuditLog.objects.filter(model_name='P2P', detail__contains='TTD Pengawas').exists())

    def test_hanya_engineer_dan_perlu_lembar(self):
        self.assertEqual(self._ttd(beri_ttd(_user('am', 'asisten_manager'))).status_code, 403)
        self.assertEqual(self._ttd(_user('mgmt', 'management')).status_code, 403)
        self.p.lembar.update(is_deleted=True)
        self._ttd(self.tek)
        self.p.refresh_from_db()
        self.assertFalse(self.p.terkunci)

    def test_terkunci_dan_pembatalan(self):
        self._ttd(self.tek)
        isi = self.client.get(self.url).content.decode()
        for url in (reverse('p2p_ubah', kwargs={'pk': self.p.pk}), reverse('p2p_hapus', kwargs={'pk': self.p.pk}),
                    reverse('p2p_lembar_tambah', kwargs={'pk': self.p.pk}),
                    reverse('p2p_lembar_ubah', kwargs={'pk': self.tss.pk})):
            self.assertNotIn(url, isi)
        self.assertRedirects(self.client.get(reverse('p2p_ubah', kwargs={'pk': self.p.pk})), self.url)
        self.assertRedirects(self.client.get(reverse('p2p_lembar_ubah', kwargs={'pk': self.tss.pk})),
                             reverse('p2p_lembar_detail', kwargs={'pk': self.tss.pk}))
        resp = self.client.post(reverse('p2p_lembar_ubah', kwargs={'pk': self.tss.pk}),
                                data=json.dumps({'versi': self.tss.versi, 'data': self.tss.data}),
                                content_type='application/json')
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(resp.json()['terkunci'])
        self.client.post(reverse('p2p_lembar_tambah', kwargs={'pk': self.p.pk}), {'lembar-jenis': ['tm']})
        self.client.post(reverse('p2p_lembar_hapus', kwargs={'pk': self.tss.pk}))
        self.client.post(reverse('p2p_hapus', kwargs={'pk': self.p.pk}))
        self.assertEqual(self.p.lembar.filter(is_deleted=False).count(), 2)
        self.p.refresh_from_db()
        self.assertFalse(self.p.is_deleted)
        # Teknisi lain tidak bisa membatalkan TTD orang lain; penanda tangannya bisa.
        self.client.force_login(_user('tek2', 'technician'))
        self.assertEqual(self.client.post(reverse('p2p_ttd_batal', kwargs={'pk': self.p.pk})).status_code, 403)
        self.client.force_login(self.tek)
        self.client.post(reverse('p2p_ttd_batal', kwargs={'pk': self.p.pk}))
        self.p.refresh_from_db()
        self.assertFalse(self.p.terkunci)
        self.assertEqual(self.p.tanda_tangan()[0][2], 'RIZKY')
        self.assertEqual(self.client.get(reverse('p2p_ubah', kwargs={'pk': self.p.pk})).status_code, 200)

    def test_pdf_semua_lembar_dan_satu_lembar(self):
        self._ttd(self.tek)
        self.p.refresh_from_db()
        palsu = WeasyPalsu()
        with palsu.pasang():
            resp = self.client.get(reverse('p2p_pdf', kwargs={'pk': self.p.pk}))
            satu = self.client.get(reverse('p2p_lembar_pdf', kwargs={'pk': self.rcd.pk}))
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertIn('P2P BANTAENG SMELTER 150kV 2020-12-17.pdf', resp['Content-Disposition'])
        semua, rcd = palsu.html
        self.assertEqual(semua.count('<section class="halaman">'), 2)
        self.assertEqual(rcd.count('<section class="halaman">'), 1)
        self.assertIn('FR.02', semua)
        self.assertIn('FR.04', rcd)
        self.assertIn('CB uji ulang', rcd)
        self.assertEqual(semua.count(self.p.ttd_pengawas_gambar), 2)
        self.assertEqual(semua.count('<div class="logo"><img src="data:image/png;base64,'), 2)
        self.assertNotIn('/static/', semua)
        self.assertEqual(satu.status_code, 200)

    def test_pdf_tanpa_lembar_kembali_ke_halaman(self):
        self.client.force_login(self.tek)
        self.p.lembar.update(is_deleted=True)
        self.assertRedirects(self.client.get(reverse('p2p_pdf', kwargs={'pk': self.p.pk})), self.url)
