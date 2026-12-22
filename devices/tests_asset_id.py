"""Tes dua nomor aset pada satu Peralatan (Catu Daya: rectifier + baterai)."""
import io

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Device, DeviceLog, DeviceType, UserProfile


class AssetIdKeduaTest(TestCase):

    def setUp(self):
        self.jenis = DeviceType.objects.create(name='CATU DAYA')
        self.user = User.objects.create_user('teknisi', password='rahasia')
        p, _ = UserProfile.objects.get_or_create(user=self.user)
        p.role = 'technician'
        p.force_password_change = False
        p.save()
        self.client.force_login(self.user)

    def _isian(self, **ubah):
        return {
            'nama': 'RECT TELLO', 'jenis': self.jenis.pk, 'merk': 'Benning',
            'lokasi': 'GI TELLO', 'status_operasi': 'operasi', 'status_aset': 'UP2B',
            'spesifikasi_json': '{}', 'komponen_json': '[]', **ubah,
        }

    def _simpan(self, **ubah):
        return self.client.post(reverse('device_add'), self._isian(**ubah))

    DUA = {'asset_id': '111000', 'asset_id_ket': 'Rectifier',
           'asset_id_2': '222000', 'asset_id_2_ket': 'Baterai'}

    def test_detail_menampilkan_kedua_nomor_dan_keterangannya(self):
        self.assertEqual(self._simpan(**self.DUA).status_code, 302)
        d = Device.objects.get()
        r = self.client.get(reverse('device_view', args=[d.pk]), follow=True)
        for teks in ('Asset ID 1', '111000', '(Rectifier)', 'Asset ID 2', '222000', '(Baterai)'):
            self.assertContains(r, teks)

    def test_satu_nomor_tetap_tertulis_asset_id(self):
        self._simpan(asset_id='111000')
        self.assertEqual(Device.objects.get().daftar_asset_id,
                         [{'label': 'Asset ID', 'nomor': '111000', 'ket': ''}])

    def test_form_edit_memuat_isian_lama_dan_tercatat_di_log(self):
        self._simpan(**self.DUA)
        d = Device.objects.get()
        url = reverse('device_edit', args=[d.pk])
        r = self.client.get(url)
        for nilai in self.DUA.values():
            self.assertContains(r, f'value="{nilai}"')
        self.client.post(url, self._isian(**{**self.DUA, 'asset_id_2': '333000'}))
        d.refresh_from_db()
        self.assertEqual((d.asset_id_2, d.asset_id_2_ket), ('333000', 'Baterai'))
        log = DeviceLog.objects.get(device=d, aksi='edit')
        self.assertEqual([p['field'] for p in log.perubahan], ['asset_id_2'])

    def test_isian_salah_ditolak(self):
        for salah, kolom in (
            ({'asset_id_2': '22A'}, 'asset_id_2'),
            ({'asset_id': '111', 'asset_id_2': '111'}, 'asset_id_2'),
            ({'asset_id_2_ket': 'Baterai'}, 'asset_id_2'),
            ({'asset_id_ket': 'Rectifier'}, 'asset_id'),
        ):
            with self.subTest(salah):
                r = self._simpan(**salah)
                self.assertEqual(r.status_code, 200)
                self.assertIn(kolom, r.context['form'].errors)
        self.assertFalse(Device.objects.exists())

    def test_pencarian_menemukan_nomor_kedua(self):
        self._simpan(**self.DUA)
        self.assertContains(self.client.get(reverse('device_list'), {'q': '222000'}), 'RECT TELLO')
        self.assertContains(self.client.get(reverse('global_search'), {'q': '222000'}), 'RECT TELLO')
        r = self.client.get(reverse('global_search_api'), {'q': '222000'})
        self.assertEqual(r.json()['total'], 1)

    def test_ekspor_excel_kolom_sejajar(self):
        from openpyxl import load_workbook
        self._simpan(**self.DUA)
        r = self.client.get(reverse('export_devices_excel'), {'q': '222000'})
        ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
        baris = dict(zip([c.value for c in ws[4]], [c.value for c in ws[5]]))
        self.assertEqual(baris['Asset ID 1'], '111000')
        self.assertEqual(baris['Keterangan Asset ID 1'], 'Rectifier')
        self.assertEqual(baris['Asset ID 2'], '222000')
        self.assertEqual(baris['Keterangan Asset ID 2'], 'Baterai')
        self.assertEqual(baris['Status Aset'], 'UP2B')
        self.assertEqual(baris['Status Operasi'], 'Operasi')
