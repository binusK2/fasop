"""Tes role Management — lihat semua menu, tanpa approval/tambah/ubah/hapus.

Tiga janji yang dijaga di sini:

1. **Izin**: Management ada di setiap tuple LIHAT dan tidak ada di satu pun
   tuple TULIS/approval (UserProfile).
2. **Penolakan di server**: KunciTulisMiddleware menolak setiap POST dan
   halaman form yang hanya dijaga login, apa pun tombol yang tergambar —
   banyak view tulis FASOP hanya dijaga @login_required.
3. **Tampilan**: setiap menu yang digambar untuk Management terbuka (200,
   bukan dipantulkan/403), dan halaman bacanya tidak memuat form POST
   maupun tautan ke halaman ubah.
"""
import re

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import get_resolver, reverse
from django.urls.resolvers import URLPattern, URLResolver
from django.utils import timezone

from devices.middleware import KunciTulisMiddleware
from devices.models import Device, DeviceType, SiteLocation, UserProfile
from devices.permissions import (can_delete, can_edit, can_isi_asesmen, can_kelola_kwh,
                                 can_lihat_kwh, can_lihat_semua, can_manage_lokasi,
                                 can_soft_delete, can_view_opsis, can_write_opsis,
                                 can_edit_ews, is_viewer_only, tulis_dikunci)


def _user(username, role, superuser=False):
    if superuser:
        u = User.objects.create_superuser(username, f'{username}@contoh.id', 'rahasia-tes-123')
    else:
        u = User.objects.create_user(username, f'{username}@contoh.id', 'rahasia-tes-123')
    p, _ = UserProfile.objects.get_or_create(user=u)
    p.role = role
    p.force_password_change = False
    p.save()
    # Ambil ulang: signal pembuat profile bisa menyisakan u.profile lama
    # (role bawaan) di cache relasi objek ini.
    return User.objects.get(pk=u.pk)


def _semua_nama_view():
    nama = set()

    def jalan(pola, ns=''):
        for p in pola:
            if isinstance(p, URLResolver):
                sub = f'{ns}{p.namespace}:' if p.namespace else ns
                jalan(p.url_patterns, sub)
            elif isinstance(p, URLPattern) and p.name:
                nama.add(f'{ns}{p.name}')
    jalan(get_resolver().url_patterns)
    return nama


class IzinManagementTest(TestCase):
    def setUp(self):
        self.m = _user('mgmt', 'management')

    def test_tidak_ada_di_tuple_tulis(self):
        for tuple_tulis in (UserProfile.SOFT_DELETE_ROLE, UserProfile.OPSIS_ROLE_TULIS,
                            UserProfile.OPSIS_ROLE_EWS, UserProfile.ASESMEN_ROLE_ISI,
                            UserProfile.KWH_ROLE_KELOLA):
            self.assertNotIn('management', tuple_tulis)

    def test_tidak_bisa_mengubah_apa_pun(self):
        from streaming.permissions import (can_join_as_pengawas, can_manage_ezviz,
                                           can_start_stream)
        for fungsi in (can_edit, can_delete, can_soft_delete, can_manage_lokasi,
                       can_write_opsis, can_edit_ews, can_isi_asesmen, can_kelola_kwh,
                       can_start_stream, can_join_as_pengawas, can_manage_ezviz):
            with self.subTest(fungsi=fungsi.__name__):
                self.assertFalse(fungsi(self.m))
        self.assertFalse(self.m.profile.is_asisten_manager)

    def test_bisa_melihat_halaman_terbatas(self):
        from streaming.permissions import can_access_streaming
        for fungsi in (can_view_opsis, can_lihat_kwh, can_lihat_semua,
                       can_access_streaming, is_viewer_only, tulis_dikunci):
            with self.subTest(fungsi=fungsi.__name__):
                self.assertTrue(fungsi(self.m))

    def test_viewer_tidak_berubah(self):
        """Lahirnya Management tidak mengubah Viewer: tidak dikunci middleware,
        tidak mendapat halaman terbatas."""
        v = _user('lihat', 'viewer')
        self.assertTrue(is_viewer_only(v))
        self.assertFalse(tulis_dikunci(v))
        self.assertFalse(can_lihat_semua(v))
        self.assertFalse(can_lihat_kwh(v))
        self.assertFalse(can_view_opsis(v))

    def test_superuser_tidak_dikunci(self):
        su = _user('su', 'management', superuser=True)
        self.assertFalse(tulis_dikunci(su))
        self.assertTrue(can_edit(su))


class DasarManagement(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.gi = SiteLocation.objects.create(nama='GI TELLO')
        cls.jenis = DeviceType.objects.create(name='ROUTER')
        cls.device = Device.objects.create(nama='ROUTER GI TELLO', merk='X',
                                           lokasi='GI TELLO', jenis=cls.jenis)

    def setUp(self):
        self.m = _user('mgmt', 'management')
        self.client.force_login(self.m)

    def _maintenance(self, status='Open'):
        from maintenance.models import Maintenance
        return Maintenance.objects.create(device=self.device, maintenance_type='Preventive',
                                          date=timezone.now(), description='uji', status=status)


class KunciTulisMiddlewareTest(DasarManagement):
    def test_nama_view_di_daftar_middleware_ada(self):
        """Salah ketik di daftar berarti aturan diam-diam tidak berlaku."""
        semua = _semua_nama_view()
        for nama in KunciTulisMiddleware.BOLEH_TULIS | KunciTulisMiddleware.HALAMAN_FORM:
            self.assertIn(nama, semua)

    def test_post_tambah_dan_edit_peralatan_ditolak(self):
        resp = self.client.post(reverse('device_add'), {'nama': 'BARU', 'jenis': self.jenis.pk})
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(reverse('device_edit', kwargs={'pk': self.device.pk}),
                                {'nama': 'DIUBAH'})
        self.assertEqual(resp.status_code, 403)
        self.device.refresh_from_db()
        self.assertEqual(self.device.nama, 'ROUTER GI TELLO')
        self.assertEqual(Device.objects.count(), 1)

    def test_hapus_peralatan_lewat_get_ditolak(self):
        resp = self.client.get(reverse('device_delete', kwargs={'pk': self.device.pk}))
        self.assertEqual(resp.status_code, 403)
        self.device.refresh_from_db()
        self.assertFalse(self.device.is_deleted)

    def test_status_pemeliharaan_tidak_bisa_diubah(self):
        """maintenance_update_status hanya dijaga @login_required."""
        m = self._maintenance('Open')
        resp = self.client.post(reverse('maintenance_update_status', kwargs={'pk': m.pk}),
                                {'status': 'Done'})
        self.assertEqual(resp.status_code, 403)
        m.refresh_from_db()
        self.assertEqual(m.status, 'Open')

    def test_approval_ditolak(self):
        m = self._maintenance('Done')
        for url in (reverse('maintenance_sign', kwargs={'pk': m.pk}),
                    reverse('maintenance_bulk_sign')):
            with self.subTest(url=url):
                resp = self.client.post(url, {'ids': [m.pk]})
                self.assertEqual(resp.status_code, 403)
        m.refresh_from_db()
        self.assertIsNone(m.signed_by)

    def test_halaman_form_tanpa_penjaga_role_ditolak_sejak_get(self):
        m = self._maintenance('Open')
        for url in (reverse('maintenance_edit', kwargs={'pk': m.pk}),
                    reverse('maintenance_add_device', kwargs={'device_id': self.device.pk}),
                    reverse('ba_create'), reverse('ba_upload')):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_permintaan_json_dijawab_json(self):
        resp = self.client.post(reverse('opsis_peta_simpan'), data='{}',
                                content_type='application/json')
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(resp.json()['ok'])

    def test_urusan_akun_sendiri_tetap_boleh(self):
        from notifikasi.models import Notifikasi
        n = Notifikasi.objects.create(user=self.m, judul='Uji', pesan='uji')
        resp = self.client.post(reverse('notifikasi_read', kwargs={'pk': n.pk}))
        self.assertNotEqual(resp.status_code, 403)
        n.refresh_from_db()
        self.assertTrue(n.is_read)

        resp = self.client.post(reverse('profile_view'),
                                {'save_display_name': '1', 'display_name': 'Pak Manajer'})
        self.assertNotEqual(resp.status_code, 403)
        self.m.profile.refresh_from_db()
        self.assertEqual(self.m.profile.display_name, 'Pak Manajer')

        self.assertNotEqual(self.client.post(reverse('pengumuman_tutup')).status_code, 403)
        self.assertEqual(self.client.post(reverse('logout')).status_code, 302)

    def test_hapus_notifikasi_tidak_termasuk(self):
        """Notifikasi siaran (user=None) dipakai bersama — menghapusnya bukan
        urusan akun sendiri."""
        from notifikasi.models import Notifikasi
        n = Notifikasi.objects.create(user=None, judul='Siaran', pesan='uji')
        resp = self.client.post(reverse('notifikasi_delete', kwargs={'pk': n.pk}))
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(Notifikasi.objects.filter(pk=n.pk).exists())

    def test_role_lain_tidak_terkena(self):
        teknisi = _user('tek', 'technician')
        self.client.force_login(teknisi)
        m = self._maintenance('Open')
        resp = self.client.post(reverse('maintenance_update_status', kwargs={'pk': m.pk}),
                                {'status': 'Done'})
        self.assertEqual(resp.status_code, 302)
        m.refresh_from_db()
        self.assertEqual(m.status, 'Done')


# Form POST yang boleh ada di halaman Management: aksi akun sendiri.
AKSI_FORM_BOLEH = ('/logout/', '/pengumuman/', '/notifikasi/', '/maintenance/profile/')

# Tautan ke halaman ubah yang tidak boleh tergambar untuk Management.
POLA_TAUTAN_UBAH = re.compile(
    r'href="[^"]*/(?:add|edit|delete|hapus|tambah|ubah|baru|upload|deklarasi|'
    r'buat|mutasi|corrective/(?:add|device|gangguan))/')

# Cocok dengan pola di atas, tapi halaman baca: Form Offline adalah daftar
# unggahan + validasinya (formnya sendiri dijaga bisa_upload).
TAUTAN_BACA = {'href="/maintenance/offline/upload/'}


class TampilanManagementTest(DasarManagement):

    def _isi(self, url):
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, url)
        return resp.content.decode()

    def _tanpa_aksi_tulis(self, url):
        isi = self._isi(url)
        for tag in re.findall(r'<form\b[^>]*>', isi, flags=re.I):
            if not re.search(r'method=["\']post["\']', tag, flags=re.I):
                continue
            aksi = re.search(r'action=["\']([^"\']*)["\']', tag)
            # action kosong = dikirim ke halaman itu sendiri (mis. profil).
            aksi = (aksi.group(1) if aksi else '') or url
            self.assertTrue(any(a in aksi for a in AKSI_FORM_BOLEH),
                            f'{url}: form POST tertinggal -> {tag}')
        bocor = [t for t in POLA_TAUTAN_UBAH.findall(isi) if t not in TAUTAN_BACA]
        self.assertFalse(bocor, f'{url}: tautan ke halaman ubah -> {bocor}')
        return isi

    def _sidebar(self, isi):
        return isi[isi.index('<div id="sidebar">'):isi.index('<!-- MAIN CONTENT -->')]

    def test_lencana_dan_label_role(self):
        isi = self._isi(reverse('dashboard'))
        self.assertIn('>MANAGEMENT<', isi)
        self.assertIn('VIEW ONLY', isi)

    def test_menu_terbatas_terlihat_menu_tulis_tidak(self):
        sidebar = self._sidebar(self._isi(reverse('dashboard')))
        for nama in ('maintenance_approval', 'kwh_meter:dashboard_aset', 'streaming:list',
                     'foto_lapangan_galeri', 'inspection_harian', 'offline_form_upload',
                     'opsis_dashboard'):
            self.assertIn(f'href="{reverse(nama)}"', sidebar, nama)
        for nama in ('gangguan_create', 'ba_create', 'lokasi_admin', 'hi_settings',
                     'auditlog:list'):
            self.assertNotIn(f'href="{reverse(nama)}"', sidebar, nama)

    def test_semua_tautan_sidebar_terbuka(self):
        """'Bisa melihat semua menu': tidak ada menu yang memantul atau 403."""
        sidebar = self._sidebar(self._isi(reverse('dashboard')))
        tautan = sorted(set(re.findall(r'href="(/[^"#]*)"', sidebar)))
        self.assertTrue(tautan)
        for t in tautan:
            with self.subTest(tautan=t):
                self.assertEqual(self.client.get(t).status_code, 200, t)

    def test_halaman_menu_tanpa_aksi_tulis(self):
        """Setiap halaman yang dibuka dari sidebar tidak memuat form POST
        maupun tautan ke halaman ubah — tombol yang tergambar tapi berujung
        403 sama membingungkannya dengan tombol yang bekerja."""
        sidebar = self._sidebar(self._isi(reverse('dashboard')))
        tautan = sorted(set(re.findall(r'href="(/[^"#?]*)', sidebar)))
        for t in tautan:
            if t.startswith(('/opsis/', '/device-mon/', '/streaming/')):
                continue  # base sendiri; diuji terpisah
            with self.subTest(tautan=t):
                self._tanpa_aksi_tulis(t)

    def test_menu_opsis_lihat_terbuka_tulis_tersembunyi(self):
        isi = self._isi(reverse('opsis_dashboard'))
        self.assertIn(reverse('opsis_respon'), isi)
        self.assertIn('/opsis/logsheet/', isi)
        self.assertNotIn(f'href="{reverse("opsis_hop_input")}"', isi)
        self.assertNotIn(f'href="{reverse("opsis_inersia_config")}"', isi)
        self.assertEqual(self.client.get('/opsis/logsheet/').status_code, 200)

    def test_halaman_baca_tanpa_tombol_tulis(self):
        m_open = self._maintenance('Open')
        m_done = self._maintenance('Done')
        for url in (reverse('dashboard'),
                    reverse('device_list'),
                    reverse('device_view', kwargs={'pk': self.device.pk}),
                    reverse('maintenance_list'),
                    reverse('maintenance_view', kwargs={'pk': m_open.pk}),
                    reverse('maintenance_view', kwargs={'pk': m_done.pk}),
                    reverse('maintenance_approval'),
                    reverse('maintenance_coverage'),
                    reverse('offline_form_upload'),
                    reverse('foto_lapangan_galeri')):
            with self.subTest(url=url):
                self._tanpa_aksi_tulis(url)

    def test_approval_tanpa_tombol_ttd(self):
        self._maintenance('Done')
        isi = self._isi(reverse('maintenance_approval'))
        self.assertNotIn('Tanda Tangani', isi)
        self.assertNotIn(reverse('maintenance_bulk_sign'), isi)

    def test_kwh_meter_lihat_saja(self):
        from kwh_meter.models import KwhMeter
        meter = KwhMeter.objects.create(lokasi=self.gi, nama='kWh Penghantar Tello 1',
                                        merk='Landis+Gyr', fungsi='penghantar',
                                        status_operasi='operasi')
        for url in (reverse('kwh_meter:dashboard_aset'), reverse('kwh_meter:meter_list'),
                    reverse('kwh_meter:meter_detail', kwargs={'hid': meter.pk})):
            with self.subTest(url=url):
                isi = self._tanpa_aksi_tulis(url)
                self.assertNotIn(reverse('kwh_meter:meter_create'), isi)
        resp = self.client.post(reverse('kwh_meter:meter_delete', kwargs={'hid': meter.pk}))
        self.assertEqual(resp.status_code, 403)
        meter.refresh_from_db()
        self.assertFalse(meter.is_deleted)

    def test_inspeksi_lihat_saja(self):
        isi = self._tanpa_aksi_tulis(
            reverse('inspection_device_list', kwargs={'lokasi': 'GI TELLO'}))
        self.assertNotIn('/inspection/form/', isi)
        self._tanpa_aksi_tulis(reverse('inspection_harian'))
        self._tanpa_aksi_tulis(reverse('inspection_riwayat_device',
                                       kwargs={'device_pk': self.device.pk}))

    def test_streaming_hanya_menonton(self):
        isi = self._isi(reverse('streaming:list'))
        self.assertNotIn(reverse('streaming:start'), isi)

    def test_halaman_detail_tanpa_aksi_tulis(self):
        """Tombol per-baris baru tergambar kalau ada datanya — sidebar saja
        tidak cukup."""
        from gangguan.models import Gangguan
        from jadwal.models import JadwalKunjungan
        teknisi = _user('tek', 'technician')
        g = Gangguan.objects.create(
            peralatan=self.device, site='GI TELLO', created_by=teknisi,
            tanggal_gangguan=timezone.make_aware(timezone.datetime(2026, 3, 9, 7, 0)))
        j = JadwalKunjungan.objects.create(lokasi='GI TELLO', bulan_rencana=9,
                                           tahun_rencana=2026)
        self._maintenance('Open')
        for url in (reverse('gangguan_detail', args=[g.pk]),
                    reverse('gangguan_list'),
                    reverse('jadwal_detail', args=[j.pk]),
                    reverse('jadwal_list'),
                    reverse('maintenance_coverage'),
                    reverse('ba_list')):
            with self.subTest(url=url):
                self._tanpa_aksi_tulis(url)
