"""Tes Tabel Data — tabel dinamis di menu Dokumentasi.

Yang dijaga:
1. Aturan duplikat: IP serial server yang sama dengan port berbeda BUKAN
   bentrok (salah alarm merah di spreadsheet lama), IP+port sama bentrok.
2. Simpan berbasis selisih + versi: dua editor yang bersamaan tidak saling
   menimpa diam-diam; riwayat bisa memulihkan isi lama.
3. Impor Excel membaca bentuk spreadsheet nyata (judul di atas, baris
   kelompok ter-merge, header bergaris baru, angka 150.0 → "150").
4. Akses: Viewer/Management hanya melihat — tanpa form POST maupun tautan ubah.
"""
import io
import json
import re
from unittest import mock

import openpyxl
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from auditlog.models import AuditLog
from devices.tests_management import AKSI_FORM_BOLEH, POLA_TAUTAN_UBAH, TAUTAN_BACA, _user

from . import tabel_data as td
from .models import BarisTabel, KolomTabel, RevisiTabel, TabelData


def _isi(kolom, baris, judul='Uji', duplikat=None):
    """kolom: daftar nama; baris: daftar list sel. duplikat: {indeks: jenis}."""
    duplikat = duplikat or {}
    return td.bersihkan_isi({
        'judul': judul, 'deskripsi': '',
        'kolom': [{'kunci': f'k{i:04d}', 'nama': n, 'kelompok': '', 'duplikat': duplikat.get(i, '')}
                  for i, n in enumerate(kolom)],
        'baris': [{'kunci': f'b{i:04d}', 'sel': s} for i, s in enumerate(baris)],
    })


# ── Logika murni ─────────────────────────────────────────────────────────────

class DuplikatTest(TestCase):
    def test_ip_sama_port_beda_bukan_bentrok(self):
        isi = _isi(['GI', 'IP', 'Port'], [
            ['POLMAS', '200.40.1.61', '4001'],
            ['BAKARU', '200.40.1.61', '4002'],
            ['MAJENE', '200.40.1.61', '4004'],
        ], duplikat={1: 'gabungan', 2: 'gabungan'})
        penanda, jumlah = td.tandai_duplikat(isi)
        self.assertEqual(penanda, {})
        self.assertEqual(jumlah, {'merah': 0, 'oranye': 0})

    def test_ip_dan_port_sama_bentrok_merah(self):
        isi = _isi(['GI', 'IP', 'Port'], [
            ['POLMAS', '200.40.1.61', '4001'],
            ['BAKARU', ' 200.40.1.61 ', '4001'],   # spasi tidak menyelamatkan
            ['MAJENE', '200.40.1.61', '4004'],
        ], duplikat={1: 'gabungan', 2: 'gabungan'})
        penanda, jumlah = td.tandai_duplikat(isi)
        self.assertEqual(jumlah['merah'], 2)
        self.assertEqual(penanda[(0, 1)], 'merah')
        self.assertEqual(penanda[(1, 2)], 'merah')
        self.assertNotIn((2, 1), penanda)
        self.assertNotIn((0, 0), penanda)   # kolom GI tidak ikut ditandai

    def test_kolom_oranye_dan_sel_kosong(self):
        isi = _isi(['GI', 'ASDU'], [['BILIBILI', '1'], ['BAKARU', '1'], ['A', ''], ['B', ''],
                                     ['X', 'Abc'], ['Y', 'abc']],
                   duplikat={1: 'kolom'})
        penanda, jumlah = td.tandai_duplikat(isi)
        self.assertEqual({r for (r, _) in penanda}, {0, 1, 4, 5})   # kosong tidak kembar
        self.assertEqual(jumlah['oranye'], 4)

    def test_urutan_alami_ip_dan_angka(self):
        nilai = ['200.40.1.61', '200.40.1.9', '200.40.1.100']
        self.assertEqual(sorted(nilai, key=td.kunci_urut),
                         ['200.40.1.9', '200.40.1.61', '200.40.1.100'])
        self.assertEqual(sorted(['10', '9', '100'], key=td.kunci_urut), ['9', '10', '100'])

    def test_tampilan_cari_urut_dan_duplikat_dihitung_dari_seluruh_tabel(self):
        isi = _isi(['GI', 'IP'], [['B', '10.0.0.2'], ['A', '10.0.0.1'], ['C', '10.0.0.1'], ['D', '']],
                   duplikat={1: 'kolom'})
        t = td.siapkan_tampilan(isi, q='a', urut='k0001', arah='asc')
        # Hanya baris "A" yang cocok dicari, tapi tetap ditandai kembar dengan "C".
        self.assertEqual([b['no'] for b in t['baris']], [2])
        self.assertEqual(t['baris'][0]['sel'][1], ('10.0.0.1', 'oranye'))
        t = td.siapkan_tampilan(isi, urut='k0001', arah='desc')
        self.assertEqual([b['sel'][0][0] for b in t['baris']], ['B', 'A', 'C', 'D'])  # kosong di bawah
        t = td.siapkan_tampilan(isi, hanya_duplikat=True)
        self.assertEqual([b['no'] for b in t['baris']], [2, 3])


class BersihkanIsiTest(TestCase):
    def test_teks_dirapikan_dan_nama_kolom_bawaan(self):
        isi = _isi(['', 'Nama'], [['  a \n b ', None], [5, 1.5]])
        self.assertEqual(isi['kolom'][0]['nama'], 'Kolom 1')
        self.assertEqual(isi['baris'][0]['sel'], ['a b', ''])
        self.assertEqual(isi['baris'][1]['sel'], ['5', '1.5'])

    def test_sel_lebih_sedikit_dilengkapi(self):
        isi = _isi(['A', 'B', 'C'], [['x']])
        self.assertEqual(isi['baris'][0]['sel'], ['x', '', ''])

    def test_payload_tidak_sah_ditolak(self):
        dasar = {'judul': 'T', 'kolom': [{'kunci': 'abcd1234', 'nama': 'A'}], 'baris': []}
        kasus = [
            {**dasar, 'judul': '  '},
            {**dasar, 'kolom': []},
            {**dasar, 'kolom': [{'kunci': 'A B!', 'nama': 'A'}]},
            {**dasar, 'kolom': [{'kunci': 'abcd1234'}, {'kunci': 'abcd1234'}]},
            {**dasar, 'kolom': [{'kunci': 'abcd1234', 'duplikat': 'ungu'}]},
            {**dasar, 'baris': [{'kunci': 'baris001', 'sel': ['1', '2']}]},
            {**dasar, 'baris': [{'kunci': 'baris001', 'sel': [{'x': 1}]}]},
            {**dasar, 'baris': [{'kunci': 'baris001'}, {'kunci': 'baris001'}]},
            'bukan dict',
        ]
        for data in kasus:
            with self.subTest(data=data), self.assertRaises(td.IsiTidakValid):
                td.bersihkan_isi(data)

    def test_batas_kolom(self):
        with self.assertRaises(td.IsiTidakValid):
            _isi([f'K{i}' for i in range(td.MAKS_KOLOM + 1)], [])


# ── Simpan, versi, riwayat ───────────────────────────────────────────────────

class SimpanTest(TestCase):
    def setUp(self):
        self.u = _user('tek', 'technician')
        self.t = td.buat_tabel(_isi(['GI', 'IP', 'Port'], [['A', '1.1.1.1', '1'], ['B', '1.1.1.2', '2']],
                                    judul='IP RTU'), self.u)

    def test_buat_dan_snapshot(self):
        self.assertTrue(self.t.nomor.startswith('TB-'))
        self.assertEqual(self.t.versi, 1)
        isi = td.snapshot(self.t)
        self.assertEqual([k['nama'] for k in isi['kolom']], ['GI', 'IP', 'Port'])
        self.assertEqual(isi['baris'][1]['sel'], ['B', '1.1.1.2', '2'])
        rev = RevisiTabel.objects.get(tabel=self.t)
        self.assertEqual((rev.versi, rev.jumlah_kolom, rev.jumlah_baris), (1, 3, 2))

    def test_ubah_kolom_dan_baris(self):
        isi = td.snapshot(self.t)
        isi['kolom'][0]['nama'] = 'Gardu Induk'
        del isi['kolom'][2]                       # hapus Port
        for b in isi['baris']:
            del b['sel'][2]
        isi['baris'][0]['sel'][1] = '9.9.9.9'
        isi['baris'].append({'kunci': 'barubaru1', 'sel': ['C', '']})
        ringkasan, berubah = td.terapkan(self.t, td.bersihkan_isi(isi), self.u, versi_dasar=1)

        self.assertTrue(berubah)
        self.assertEqual(self.t.versi, 2)
        for frasa in ('−1 kolom (Port)', 'kolom "GI" → "Gardu Induk"', '+1 baris', '1 baris diubah'):
            self.assertIn(frasa, ringkasan)
        # Kunci kolom yang dihapus ikut hilang dari JSON baris, sel kosong tidak disimpan.
        port = 'k0002'
        for b in BarisTabel.objects.filter(tabel=self.t):
            self.assertNotIn(port, b.nilai)
        self.assertEqual(BarisTabel.objects.get(tabel=self.t, kunci='barubaru1').nilai, {'k0000': 'C'})
        self.assertEqual(KolomTabel.objects.filter(tabel=self.t).count(), 2)

    def test_tanpa_perubahan_tidak_menaikkan_versi(self):
        ringkasan, berubah = td.terapkan(self.t, td.snapshot(self.t), self.u, versi_dasar=1)
        self.assertFalse(berubah)
        self.assertEqual(self.t.versi, 1)
        self.assertEqual(RevisiTabel.objects.filter(tabel=self.t).count(), 1)

    def test_versi_basi_ditolak_tanpa_menyimpan(self):
        isi = td.snapshot(self.t)
        isi['baris'][0]['sel'][0] = 'ORANG PERTAMA'
        td.terapkan(self.t, td.bersihkan_isi(isi), self.u, versi_dasar=1)
        basi = td.snapshot(self.t)
        basi['baris'][0]['sel'][0] = 'ORANG KEDUA'
        with self.assertRaises(td.Bentrok):
            td.terapkan(self.t, td.bersihkan_isi(basi), self.u, versi_dasar=1)
        self.assertEqual(td.snapshot(self.t)['baris'][0]['sel'][0], 'ORANG PERTAMA')

    def test_revisi_dipangkas(self):
        with mock.patch.object(td, 'MAKS_REVISI', 3):
            for i in range(5):
                isi = td.snapshot(self.t)
                isi['baris'][0]['sel'][0] = f'v{i}'
                td.terapkan(self.t, td.bersihkan_isi(isi), self.u)
        versi = list(RevisiTabel.objects.filter(tabel=self.t).values_list('versi', flat=True))
        self.assertEqual(versi, [6, 5, 4])


# ── Impor / ekspor Excel ─────────────────────────────────────────────────────

def _xlsx_spreadsheet_ip():
    """Meniru 'LIST IP IEC 104 & SERIAL SERVER 101 AREA MAKASSAR'."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'IP RTU'
    ws['A1'] = 'LIST IP IEC 104 & SERIAL SERVER 101 AREA MAKASSAR'
    ws.merge_cells('A1:G1')
    ws['A2'] = 'Master Station SCADA • ASDU & IP 104'
    ws['A3'] = 'NOTE: merah = IP duplikat, oranye = ASDU duplikat'
    ws['A4'] = 'IDENTITAS'
    ws.merge_cells('A4:C4')
    ws['D4'] = 'ADDRESSING'
    ws.merge_cells('D4:F4')
    ws['G4'] = 'STATUS'
    for c, v in enumerate(['No', 'Area', 'Gardu Induk (GI)', 'ASDU (Common\nAddress)',
                           'IP Address RTU', 'Port', 'Status'], 1):
        ws.cell(row=5, column=c, value=v)
    data = [
        [32, 'Makassar', 'GI POLMAS', 2, '200.40.1.61', 4001, 'Online'],
        [33, None, 'GI BAKARU', 1, '200.40.1.61', 4002, 'Online'],
        [34, None, 'GI PLTA BAKARU', 1.0, '200.40.1.61', 4003, 'Online'],
        [None] * 7,                      # baris kosong dilewati
        [35, 'Palu', 'GI TOILI', 202, '200.40.1.71', 4001, 'Online'],
    ]
    for r, baris in enumerate(data, 6):
        for c, v in enumerate(baris, 1):
            ws.cell(row=r, column=c, value=v)
    ws.merge_cells('B6:B8')              # Area "Makassar" untuk tiga baris
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile('IP RTU Makassar.xlsx', buf.getvalue())


class ImporEksporTest(TestCase):
    def test_impor_spreadsheet_ip_rtu(self):
        isi = td.baca_berkas(_xlsx_spreadsheet_ip())
        self.assertEqual(isi['judul'], 'IP RTU Makassar')
        self.assertEqual([k['nama'] for k in isi['kolom']],
                         ['No', 'Area', 'Gardu Induk (GI)', 'ASDU (Common Address)',
                          'IP Address RTU', 'Port', 'Status'])
        self.assertEqual([k['kelompok'] for k in isi['kolom']],
                         ['IDENTITAS'] * 3 + ['ADDRESSING'] * 3 + ['STATUS'])
        self.assertEqual(len(isi['baris']), 4)
        self.assertEqual(isi['baris'][2]['sel'],
                         ['34', 'Makassar', 'GI PLTA BAKARU', '1', '200.40.1.61', '4003', 'Online'])
        self.assertEqual(isi['baris'][3]['sel'][1], 'Palu')

    def test_baris_header_manual(self):
        isi = td.baca_berkas(_xlsx_spreadsheet_ip(), baris_header=6, judul='X')
        self.assertEqual(isi['kolom'][2]['nama'], 'GI POLMAS')

    def test_csv_titik_koma(self):
        berkas = SimpleUploadedFile('data.csv', 'GI;IP\nTELLO;10.0.0.1\nBONE;10.0.0.2\n'.encode())
        isi = td.baca_berkas(berkas)
        self.assertEqual([k['nama'] for k in isi['kolom']], ['GI', 'IP'])
        self.assertEqual(isi['baris'][1]['sel'], ['BONE', '10.0.0.2'])

    def test_berkas_ditolak(self):
        for berkas in (SimpleUploadedFile('lama.xls', b'x'),
                       SimpleUploadedFile('rusak.xlsx', b'bukan zip'),
                       SimpleUploadedFile('foto.png', b'x')):
            with self.subTest(berkas=berkas.name), self.assertRaises(td.IsiTidakValid):
                td.baca_berkas(berkas)

    def test_ekspor_bisa_diimpor_ulang_dengan_warna_duplikat(self):
        isi = _isi(['GI', 'IP', 'Port', 'Kode'], [
            ['A', '1.1.1.1', '4001', '007'], ['B', '1.1.1.1', '4001', '8']],
            duplikat={1: 'gabungan', 2: 'gabungan'})
        isi['kolom'][1]['kelompok'] = isi['kolom'][2]['kelompok'] = 'Addressing'
        data = td.tulis_excel(isi, 'TB-1 · uji')

        ws = openpyxl.load_workbook(io.BytesIO(data)).active
        header = next(r for r in range(1, 8) if ws.cell(row=r, column=1).value == 'GI')
        sel_ip = ws.cell(row=header + 1, column=2)
        self.assertEqual(sel_ip.fill.fgColor.rgb[-6:], td._ISI_MERAH)
        self.assertEqual(ws.cell(row=header + 1, column=4).value, '007')   # nol di depan tetap

        ulang = td.baca_berkas(SimpleUploadedFile('x.xlsx', data), judul='Uji')
        self.assertEqual([k['nama'] for k in ulang['kolom']], ['GI', 'IP', 'Port', 'Kode'])
        self.assertEqual([k['kelompok'] for k in ulang['kolom']], ['', 'Addressing', 'Addressing', ''])
        self.assertEqual([b['sel'] for b in ulang['baris']], [b['sel'] for b in isi['baris']])


# ── View & akses ─────────────────────────────────────────────────────────────

class ViewTabelTest(TestCase):
    def setUp(self):
        self.tek = _user('tek', 'technician')
        self.t = td.buat_tabel(_isi(['GI', 'IP'], [['TELLO', '10.0.0.1'], ['<script>x</script>', '10.0.0.1']],
                                    judul='List IP', duplikat={1: 'kolom'}), self.tek)
        self.url_ubah = reverse('tabel_data_ubah', kwargs={'pk': self.t.pk})

    def _post_json(self, data):
        return self.client.post(self.url_ubah, json.dumps(data), content_type='application/json')

    def test_buat_tabel_kosong(self):
        self.client.force_login(self.tek)
        resp = self.client.post(reverse('tabel_data_baru'), {
            'mode': 'kosong', 'kosong-judul': 'Setting UFLS', 'kosong-jumlah_kolom': 4,
            'kosong-jumlah_baris': 6})
        t = TabelData.objects.get(judul='Setting UFLS')
        self.assertRedirects(resp, reverse('tabel_data_ubah', kwargs={'pk': t.pk}))
        self.assertEqual((t.kolom.count(), t.baris.count()), (4, 6))
        self.assertTrue(AuditLog.objects.filter(model_name='TabelData', action='create',
                                                object_id=t.pk).exists())

    def test_impor_lewat_halaman(self):
        self.client.force_login(self.tek)
        resp = self.client.post(reverse('tabel_data_baru'), {
            'mode': 'impor', 'impor-berkas': _xlsx_spreadsheet_ip()})
        t = TabelData.objects.get(judul='IP RTU Makassar')
        self.assertRedirects(resp, reverse('tabel_data_detail', kwargs={'pk': t.pk}))
        resp = self.client.post(reverse('tabel_data_baru'), {
            'mode': 'impor', 'impor-berkas': SimpleUploadedFile('lama.xls', b'x')})
        self.assertContains(resp, 'simpan sebagai .xlsx')

    def test_simpan_dari_editor(self):
        self.client.force_login(self.tek)
        self.assertEqual(self.client.get(self.url_ubah).status_code, 200)
        isi = td.snapshot(self.t)
        isi['baris'][0]['sel'][0] = 'TELLO 150'
        resp = self._post_json({**isi, 'versi': 1})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.json()['ok'])
        self.t.refresh_from_db()
        self.assertEqual(self.t.versi, 2)
        self.assertTrue(AuditLog.objects.filter(model_name='TabelData', action='update').exists())

        # Halaman yang dibuka sebelum simpanan di atas → 409, tidak menimpa.
        isi['baris'][0]['sel'][0] = 'BASI'
        resp = self._post_json({**isi, 'versi': 1})
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(resp.json()['bentrok'])
        self.assertEqual(td.snapshot(self.t)['baris'][0]['sel'][0], 'TELLO 150')

        self.assertEqual(self._post_json({**isi, 'versi': 2, 'kolom': []}).status_code, 400)
        resp = self.client.post(self.url_ubah, 'bukan json', content_type='application/json')
        self.assertEqual(resp.status_code, 400)

    def test_detail_escape_dan_penanda(self):
        self.client.force_login(self.tek)
        resp = self.client.get(reverse('tabel_data_detail', kwargs={'pk': self.t.pk}))
        isi = resp.content.decode()
        self.assertNotIn('<script>x</script>', isi)
        self.assertIn('&lt;script&gt;x&lt;/script&gt;', isi)
        self.assertEqual(isi.count('class="sel-oranye"'), 2)
        self.assertIn('2 baris nilai ganda', isi)

    def test_cari_isi_sel_dari_daftar(self):
        td.buat_tabel(_isi(['A'], [['lain']], judul='Tabel Lain'), self.tek)
        self.client.force_login(self.tek)
        resp = self.client.get(reverse('tabel_data_list'), {'q': '10.0.0.1'})
        self.assertContains(resp, 'List IP')
        self.assertNotContains(resp, 'Tabel Lain')

    def test_ekspor(self):
        self.client.force_login(_user('viewer', 'viewer'))
        resp = self.client.get(reverse('tabel_data_ekspor', kwargs={'pk': self.t.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('spreadsheetml', resp['Content-Type'])
        self.assertIn('List IP.xlsx', resp['Content-Disposition'])

    def test_riwayat_dan_pulihkan(self):
        isi = td.snapshot(self.t)
        isi['baris'] = []
        td.terapkan(self.t, td.bersihkan_isi(isi), self.tek)   # baris terhapus "tanpa sengaja"
        self.client.force_login(self.tek)
        self.assertContains(self.client.get(reverse('tabel_data_riwayat', kwargs={'pk': self.t.pk})),
                            '−2 baris')
        url_v1 = reverse('tabel_data_revisi', kwargs={'pk': self.t.pk, 'versi': 1})
        self.assertContains(self.client.get(url_v1), 'TELLO')
        resp = self.client.post(reverse('tabel_data_pulihkan', kwargs={'pk': self.t.pk, 'versi': 1}))
        self.assertRedirects(resp, reverse('tabel_data_detail', kwargs={'pk': self.t.pk}))
        self.t.refresh_from_db()
        self.assertEqual(self.t.versi, 3)
        self.assertEqual(len(td.snapshot(self.t)['baris']), 2)
        self.assertEqual(self.t.revisi.first().ringkasan, 'Dipulihkan ke versi 1')

    def test_hapus_soft_delete(self):
        am = _user('am', 'asisten_manager')
        self.client.force_login(am)
        url = reverse('tabel_data_hapus', kwargs={'pk': self.t.pk})
        self.assertEqual(self.client.post(url).status_code, 403)   # AM bisa ubah, bukan hapus
        self.client.force_login(self.tek)
        self.assertRedirects(self.client.post(url), reverse('tabel_data_list'))
        self.t.refresh_from_db()
        self.assertTrue(self.t.is_deleted)
        self.assertEqual(self.t.deleted_by, self.tek)
        self.assertEqual(self.client.get(reverse('tabel_data_detail', kwargs={'pk': self.t.pk})).status_code, 404)
        self.assertNotContains(self.client.get(reverse('tabel_data_list')), 'List IP')

    def test_viewer_hanya_lihat(self):
        self.client.force_login(_user('viewer', 'viewer'))
        self.assertEqual(self.client.get(reverse('tabel_data_detail', kwargs={'pk': self.t.pk})).status_code, 200)
        self.assertEqual(self.client.get(self.url_ubah).status_code, 403)
        self.assertEqual(self._post_json({**td.snapshot(self.t), 'versi': 1}).status_code, 403)
        self.assertEqual(self.client.get(reverse('tabel_data_baru')).status_code, 403)

    def test_management_tanpa_aksi_tulis(self):
        self.client.force_login(_user('mgmt', 'management'))
        dashboard = self.client.get(reverse('dashboard')).content.decode()
        self.assertIn(f'href="{reverse("tabel_data_list")}"', dashboard)
        for url in (reverse('tabel_data_list'),
                    reverse('tabel_data_detail', kwargs={'pk': self.t.pk}),
                    reverse('tabel_data_riwayat', kwargs={'pk': self.t.pk}),
                    reverse('tabel_data_revisi', kwargs={'pk': self.t.pk, 'versi': 1})):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                isi = resp.content.decode()
                for tag in re.findall(r'<form\b[^>]*>', isi, flags=re.I):
                    if re.search(r'method=["\']post["\']', tag, flags=re.I):
                        aksi = re.search(r'action=["\']([^"\']*)["\']', tag)
                        self.assertTrue(aksi and any(a in aksi.group(1) for a in AKSI_FORM_BOLEH), tag)
                self.assertFalse([t for t in POLA_TAUTAN_UBAH.findall(isi) if t not in TAUTAN_BACA])
        self.assertEqual(self._post_json({**td.snapshot(self.t), 'versi': 1}).status_code, 403)
