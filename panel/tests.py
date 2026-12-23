"""Panel — data pelengkap: CRUD, akses per role, dan tidak bocor ke aset."""
from django.test import TestCase
from django.urls import reverse

from auditlog.models import AuditLog
from devices.models import Device, DeviceType, SiteLocation
from devices.tests_management import _user
from fasop.hashids_helper import encode

from .models import Panel


class PanelTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.gi = SiteLocation.objects.create(nama='GI TELLO')
        cls.lain = SiteLocation.objects.create(nama='GI BONTOALA')
        DeviceType.objects.create(name='ROUTER')

    def setUp(self):
        self.teknisi = _user('tek', 'technician')
        self.client.force_login(self.teknisi)

    def _data(self, **ubah):
        return {'lokasi': self.gi.pk, 'untuk_peralatan': 'RTU', 'merk': 'Rittal', 'tipe': 'TS 8',
                'asset_id': '1000123', 'posisi': 'Ruang kontrol', 'tahun_pasang': '2019',
                'keterangan': '', **ubah}

    def _panel(self, **ubah):
        return Panel.objects.create(**{'lokasi': self.gi, 'untuk_peralatan': 'RTU', 'merk': 'Rittal', **ubah})

    def test_tambah_tidak_masuk_peralatan(self):
        self.assertContains(self.client.get(reverse('panel_tambah')), '<option value="ROUTER">')
        resp = self.client.post(reverse('panel_tambah'), self._data(), follow=True)
        self.assertContains(resp, '1000123')
        p = Panel.objects.get()
        self.assertEqual((p.lokasi, p.merk, p.tipe, p.tahun_pasang, p.created_by),
                         (self.gi, 'Rittal', 'TS 8', 2019, self.teknisi))
        self.assertEqual(Device.objects.count(), 0)
        self.assertEqual(AuditLog.objects.filter(app_label='panel', action=AuditLog.CREATE).count(), 1)

    def test_hanya_lokasi_dan_peralatan_yang_wajib(self):
        self.client.post(reverse('panel_tambah'), {'lokasi': self.gi.pk, 'untuk_peralatan': 'RTU'})
        self.assertEqual(Panel.objects.count(), 1)
        for ubah in ({'lokasi': ''}, {'untuk_peralatan': ' '}, {'asset_id': 'A-12'}, {'tahun_pasang': '19'}):
            with self.subTest(ubah=ubah):
                resp = self.client.post(reverse('panel_tambah'), self._data(**ubah))
                self.assertIn(next(iter(ubah)), resp.context['form'].errors)
        self.assertEqual(Panel.objects.count(), 1)

    def test_ubah_mencatat_hanya_bila_berubah(self):
        p = self._panel()
        url = reverse('panel_ubah', kwargs={'pk': p.pk})
        self.client.post(url, self._data())
        self.client.post(url, self._data())
        p.refresh_from_db()
        self.assertEqual((p.tipe, p.updated_by), ('TS 8', self.teknisi))
        self.assertEqual(AuditLog.objects.filter(app_label='panel', action=AuditLog.UPDATE).count(), 1)

    def test_hapus_soft_delete(self):
        p = self._panel(untuk_peralatan="RTU 'A'")
        url = reverse('panel_hapus', kwargs={'pk': p.pk})
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), reverse('panel_list'))
        p.refresh_from_db()
        self.assertTrue(p.is_deleted)
        self.assertEqual(p.deleted_by, self.teknisi)
        self.assertEqual(len(self.client.get(reverse('panel_list')).context['halaman']), 0)
        self.assertEqual(self.client.get(reverse('panel_ubah', kwargs={'pk': p.pk})).status_code, 404)

    def test_cari_dan_saring_lokasi(self):
        a = self._panel()
        b = self._panel(lokasi=self.lain, untuk_peralatan='Rectifier 48 V', merk='')

        def hasil(**param):
            return list(self.client.get(reverse('panel_list'), param).context['halaman'])
        self.assertEqual(hasil(), [b, a])
        self.assertEqual(hasil(q='rittal'), [a])
        self.assertEqual(hasil(q='bontoala'), [b])
        self.assertEqual(hasil(lokasi=encode(self.gi.pk)), [a])
        self.assertEqual(hasil(lokasi='ngawur'), [b, a])

    def test_menu_di_sidebar(self):
        self.assertContains(self.client.get(reverse('dashboard')), f'href="{reverse("panel_list")}"')

    def test_viewer_dan_management_hanya_melihat(self):
        p = self._panel()
        ubah = [reverse('panel_tambah'), reverse('panel_ubah', kwargs={'pk': p.pk}),
                reverse('panel_hapus', kwargs={'pk': p.pk})]
        for role in ('viewer', 'management'):
            self.client.force_login(_user(role, role))
            resp = self.client.get(reverse('panel_list'))
            self.assertContains(resp, 'Rittal')
            for url in ubah:
                with self.subTest(role=role, url=url):
                    self.assertNotContains(resp, url)
                    self.assertEqual(self.client.post(url, self._data()).status_code, 403)
        p.refresh_from_db()
        self.assertFalse(p.is_deleted)

    def test_am_bisa_mengubah_tidak_menghapus(self):
        p = self._panel()
        self.client.force_login(_user('am', 'asisten_manager'))
        resp = self.client.get(reverse('panel_list'))
        self.assertContains(resp, reverse('panel_ubah', kwargs={'pk': p.pk}))
        self.assertNotContains(resp, reverse('panel_hapus', kwargs={'pk': p.pk}))
        self.assertEqual(self.client.post(reverse('panel_hapus', kwargs={'pk': p.pk})).status_code, 403)
