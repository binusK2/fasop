"""Setting Rele: persetujuan checker hanya berlaku untuk isi yang ia periksa.

Dulu Teknisi mana pun bisa mengganti berkas dokumen yang sudah "Up to Date"
dan statusnya tidak berubah — setting yang tidak pernah diperiksa terbaca
sebagai setting resmi.
"""
import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from auditlog.models import AuditLog
from devices.models import Device, DeviceType, UserProfile

from .models import SettingRele


def _user(username, role, superuser=False):
    buat = User.objects.create_superuser if superuser else User.objects.create_user
    u = buat(username=username, password='rahasia')
    profil, _ = UserProfile.objects.get_or_create(user=u)
    profil.role = role
    profil.force_password_change = False
    profil.save()
    return User.objects.get(pk=u.pk)


class UbahSettingReleTests(TestCase):

    def setUp(self):
        self.uploader = _user('uploader', 'technician')
        self.checker = _user('checker', 'technician')
        self.lain = _user('teknisi_lain', 'technician')
        self.device = Device.objects.create(
            nama='UFLS-01', lokasi='GI TELLO',
            jenis=DeviceType.objects.create(name='UFLS'))

    def _setting(self, status='draft', **kw):
        return SettingRele.objects.create(
            device=self.device, judul='Setting asli', tanggal=datetime.date(2026, 12, 1),
            created_by=self.uploader, checker=self.checker, status=status, **kw)

    def _ubah(self, obj, user, **isian):
        self.client.force_login(user)
        return self.client.post(reverse('setting_rele_update', args=[obj.pk]), {
            'device': self.device.pk, 'judul': obj.judul, 'tanggal': '2026-12-01',
            'checker': self.checker.pk, **isian})

    def _tombol_edit(self, obj, user):
        self.client.force_login(user)
        resp = self.client.get(reverse('setting_rele_detail', args=[obj.pk]))
        return reverse('setting_rele_update', args=[obj.pk]) in resp.content.decode()

    def test_teknisi_lain_dan_checker_tidak_bisa_mengubah(self):
        obj = self._setting('uptodate', tanggal_cek=datetime.date(2026, 12, 2))
        url = reverse('setting_rele_update', args=[obj.pk])
        for user in (self.lain, self.checker):
            with self.subTest(user=user.username):
                self.assertFalse(self._tombol_edit(obj, user))
                self.assertEqual(self.client.get(url).status_code, 302)
                self._ubah(obj, user, judul='DIGANTI')
                obj.refresh_from_db()
                self.assertEqual((obj.judul, obj.status), ('Setting asli', 'uptodate'))

    def test_dokumen_disetujui_kembali_draft_saat_diubah(self):
        obj = self._setting('uptodate', tanggal_cek=datetime.date(2026, 12, 2))
        self.assertTrue(self._tombol_edit(obj, self.uploader))
        self.assertContains(self.client.get(reverse('setting_rele_update', args=[obj.pk])),
                            'harus dikirim ke checker lagi')
        self._ubah(obj, self.uploader, judul='Setting baru')
        obj.refresh_from_db()
        self.assertEqual((obj.judul, obj.status, obj.tanggal_cek, obj.versi),
                         ('Setting baru', 'draft', None, '0002'))
        self.assertTrue(AuditLog.objects.filter(
            model_name='SettingRele', object_id=obj.pk, detail__contains='Draft').exists())

    def test_simpan_tanpa_perubahan_tidak_membatalkan_persetujuan(self):
        obj = self._setting('uptodate', tanggal_cek=datetime.date(2026, 12, 2))
        self._ubah(obj, self.uploader)
        obj.refresh_from_db()
        self.assertEqual((obj.status, obj.versi), ('uptodate', '0001'))
        self.assertFalse(AuditLog.objects.filter(model_name='SettingRele').exists())

    def test_terkunci_selama_diperiksa(self):
        obj = self._setting('on_check')
        superuser = _user('su_setting', 'viewer', superuser=True)
        for user in (self.uploader, superuser):
            with self.subTest(user=user.username):
                self.assertFalse(self._tombol_edit(obj, user))
                self._ubah(obj, user, judul='DIGANTI')
                obj.refresh_from_db()
                self.assertEqual((obj.judul, obj.status), ('Setting asli', 'on_check'))

    def test_draft_dan_perlu_perbaikan_tetap_bisa_diubah(self):
        for status in ('draft', 'perlu_perbaikan'):
            with self.subTest(status=status):
                obj = self._setting(status)
                self._ubah(obj, self.uploader, judul=f'Baru {status}')
                obj.refresh_from_db()
                self.assertEqual((obj.judul, obj.status, obj.versi),
                                 (f'Baru {status}', status, '0001'))

    def test_tanggal_cek_tidak_bisa_diketik(self):
        obj = self._setting()
        self._ubah(obj, self.uploader, judul='Baru', tanggal_cek='2020-01-01')
        obj.refresh_from_db()
        self.assertIsNone(obj.tanggal_cek)

    def test_buat_baru_tetap_jalan(self):
        self.client.force_login(self.uploader)
        self.assertEqual(self.client.get(reverse('setting_rele_create')).status_code, 200)
        self.client.post(reverse('setting_rele_create'), {
            'device': self.device.pk, 'judul': 'Baru', 'tanggal': '2026-12-01'})
        obj = SettingRele.objects.get()
        self.assertEqual((obj.created_by, obj.status), (self.uploader, 'draft'))
