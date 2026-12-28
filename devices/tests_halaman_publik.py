"""Halaman publik perangkat (hasil scan QR label), dibuka tanpa login."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import resolve, reverse

from .models import Device, DeviceType, UserProfile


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


class TombolHalamanPublikTests(TestCase):
    """Tombol mengikuti status login, dan hanya digambar kalau tujuannya terbuka."""

    def setUp(self):
        self.device = self._perangkat('Catu Daya')

    def _perangkat(self, jenis, **isi):
        return Device.objects.create(
            nama=f'ALAT {jenis}', lokasi='GI TELLO',
            jenis=DeviceType.objects.get_or_create(name=jenis)[0], **isi)

    def _login(self, role, superuser=False):
        user = User.objects.create_user(f'u_{role}', password='x', is_superuser=superuser)
        profil, _ = UserProfile.objects.get_or_create(user=user)
        profil.role = role
        profil.force_password_change = False
        profil.save()
        self.client.force_login(user)
        return user

    def _tombol(self, device=None):
        """(login, detail, inspeksi) yang tergambar di halaman."""
        resp = self.client.get(reverse('device_public', args=[(device or self.device).public_token]))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        return ('Login FASOP' in html, 'Detail Perangkat</div>' in html,
                'Inservice Inspection' in html)

    def test_belum_login(self):
        self.assertEqual(self._tombol(), (True, False, True))

    def test_setiap_role(self):
        """Tombol tergambar jika dan hanya jika halaman tujuannya benar terbuka."""
        for role, _ in UserProfile.ROLE_CHOICES:
            with self.subTest(role=role):
                self._login(role)
                login, detail, inspeksi = self._tombol()
                self.assertFalse(login)
                r = self.client.get(reverse('device_view', args=[self.device.pk]))
                self.assertEqual(detail, r.status_code == 200)
                r = self.client.get(reverse('inspection_form', args=[self.device.pk]))
                self.assertEqual(inspeksi, r.status_code == 200)

    def test_teknisi_dan_operator(self):
        self._login('technician')
        self.assertEqual(self._tombol(), (False, True, True))
        self._login('operator')
        self.assertEqual(self._tombol(), (False, False, True))

    def test_jenis_yang_bisa_diinspeksi(self):
        for jenis in ('DFR', 'SERVER PROSIS', 'UFLS'):
            self.assertTrue(self._tombol(self._perangkat(jenis))[2], jenis)
        for jenis in ('Router', 'Radio'):
            self.assertFalse(self._tombol(self._perangkat(jenis))[2], jenis)
        rusak = self._perangkat('Catu Daya', status_operasi='tidak_operasi')
        self.assertFalse(self._tombol(rusak)[2])

    def test_sesi_tidak_berlaku_tetap_melihat_halaman(self):
        """Login di perangkat lain mematikan sesi ini: halaman tetap tampil."""
        user = self._login('technician')
        UserProfile.objects.filter(user=user).update(active_session_key='sesi-lain')
        self.assertEqual(self._tombol(), (True, False, True))
        self.assertNotIn('_auth_user_id', self.client.session)
