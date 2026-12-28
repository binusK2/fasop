"""Halaman publik perangkat (hasil scan QR label), dibuka tanpa login."""
from django.test import TestCase
from django.urls import resolve, reverse

from .models import Device, DeviceType


class HalamanPublikTests(TestCase):

    def _buka(self, **isi):
        self.device = Device.objects.create(
            nama='RECTIFIER GI TELLO', lokasi='GI TELLO',
            jenis=DeviceType.objects.create(name='JENIS PUBLIK'), **isi)
        resp = self.client.get(reverse('device_public', args=[self.device.public_token]))
        self.assertEqual(resp.status_code, 200)
        return resp

    def test_asset_id_tampil_tanpa_login(self):
        resp = self._buka(asset_id='111000')
        self.assertContains(resp, '<div class="aset-nomor">111000</div>', html=True)
        self.assertNotContains(resp, 'Asset ID 2')

    def test_dua_asset_id_beserta_keterangannya(self):
        resp = self._buka(asset_id='111000', asset_id_ket='Rectifier',
                          asset_id_2='222000', asset_id_2_ket='Baterai')
        for teks in ('Asset ID 1', '111000', 'Rectifier', 'Asset ID 2', '222000', 'Baterai'):
            self.assertContains(resp, teks)

    def test_asset_id_kosong_disebutkan(self):
        self.assertContains(self._buka(), 'Asset ID belum diisi.')

    def test_tautan_login_menuju_perangkat_ini(self):
        """Dulu memakai pk mentah, padahal rutenya hashid: selalu 404 setelah login."""
        resp = self._buka()
        tujuan = reverse('device_view', args=[self.device.pk])
        self.assertContains(resp, f'{reverse("login")}?next={tujuan}"')
        self.assertEqual(resolve(tujuan).kwargs['pk'], self.device.pk)
