"""
Tes kWh Meter: akses role Meter/Teknisi/lainnya, CRUD aset, pembacaan stand,
dan angka dashboard.

Yang paling dijaga adalah kesepakatan menu ↔ MeterAccessMiddleware (pelajaran
role UP2D & Dispatcher): tautan sidebar role Meter yang dipantulkan middleware
gagal diam-diam — diklik, lalu kembali ke dashboard tanpa pesan apa pun.
"""
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from auditlog.models import AuditLog
from devices.middleware import MeterAccessMiddleware
from devices.models import SiteLocation

from .models import KwhMeter, PembacaanKwh
from .pembacaan import dengan_selisih


def buat_user(role='meter', superuser=False, nama=None):
    nama = nama or f'tes-{role}{"-su" if superuser else ""}'
    if superuser:
        u = User.objects.create_superuser(nama, f'{nama}@contoh.id', 'rahasia-tes-123')
    else:
        u = User.objects.create_user(nama, f'{nama}@contoh.id', 'rahasia-tes-123')
    p = u.profile
    p.role = role
    p.force_password_change = False
    p.save()
    return u


class DasarKwh(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.gi = SiteLocation.objects.create(nama='GI TELLO')
        cls.gi2 = SiteLocation.objects.create(nama='GI SUNGGUMINASA')

    def _meter(self, **kw):
        data = dict(lokasi=self.gi, nama='kWh Penghantar Tello 1', merk='Landis+Gyr',
                    fungsi='penghantar', status_operasi='operasi')
        data.update(kw)
        return KwhMeter.objects.create(**data)

    def _masuk(self, role='meter', superuser=False):
        u = buat_user(role, superuser)
        self.client.force_login(u)
        return u


# ════════════════════════════════════════════════════════════════════
# AKSES
# ════════════════════════════════════════════════════════════════════

class MeterAksesTest(DasarKwh):

    def _lolos(self, user, path):
        req = RequestFactory().get(path)
        req.user = user
        return MeterAccessMiddleware(lambda r: HttpResponse('ok'))(req).status_code == 200

    def test_setelah_login_dialihkan_ke_dashboard_kwh(self):
        self._masuk()
        r = self.client.get('/')
        self.assertRedirects(r, reverse('kwh_meter:dashboard_aset'))

    def test_peralatan_dan_opsis_dipantulkan(self):
        u = buat_user()
        for path in ('/device/', '/maintenance/', '/opsis/', '/gudang/alat/', '/inspection/'):
            self.assertFalse(self._lolos(u, path), f'{path} lolos untuk role Meter')

    def test_halaman_kwh_terbuka(self):
        self._masuk()
        for nama in ('kwh_meter:dashboard_aset', 'kwh_meter:meter_list', 'kwh_meter:meter_create'):
            self.assertEqual(self.client.get(reverse(nama)).status_code, 200, nama)

    def test_semua_tautan_sidebar_meter_lolos_middleware(self):
        u = self._masuk()
        isi = self.client.get(reverse('kwh_meter:dashboard_aset')).content.decode()
        sidebar = isi[isi.index('<div id="sidebar">'):isi.index('<!-- MAIN CONTENT -->')]
        tautan = set(re.findall(r'href="(/[^"]*)"', sidebar))
        self.assertTrue(tautan)
        for t in sorted(tautan):
            self.assertTrue(self._lolos(u, t), f'{t} dipantulkan middleware')
        self.assertNotIn(reverse('device_list'), sidebar, 'menu Peralatan bocor ke role Meter')

    def test_pencarian_global_peralatan_disembunyikan(self):
        self._masuk()
        isi = self.client.get(reverse('kwh_meter:dashboard_aset')).content.decode()
        self.assertNotIn('id="topbar-search-input"', isi)
        self.assertIn('>METER<', isi)

    def test_teknisi_mendapat_menu_kwh_di_peralatan(self):
        self._masuk('technician')
        isi = self.client.get(reverse('kwh_meter:dashboard_aset')).content.decode()
        self.assertIn(f'href="{reverse("kwh_meter:meter_list")}"', isi)
        # Teknisi tetap melihat menu FASOP lainnya.
        self.assertIn(f'href="{reverse("maintenance_list")}"', isi)

    def test_superuser_boleh(self):
        self._masuk('viewer', superuser=True)
        self.assertEqual(self.client.get(reverse('kwh_meter:dashboard_aset')).status_code, 200)

    def test_role_lain_ditolak_dan_tanpa_menu(self):
        for role in ('viewer', 'asisten_manager', 'operator', 'dispatcher'):
            with self.subTest(role=role):
                self.client.force_login(buat_user(role))
                r = self.client.get(reverse('kwh_meter:dashboard_aset'))
                # Operator & Dispatcher dipantulkan middleware-nya sendiri (302);
                # yang lain sampai di view lalu ditolak (403).
                self.assertIn(r.status_code, (302, 403), role)
                self.client.logout()

    def test_viewer_tidak_melihat_menu_kwh(self):
        self._masuk('viewer')
        isi = self.client.get('/').content.decode()
        self.assertNotIn(reverse('kwh_meter:meter_list'), isi)


# ════════════════════════════════════════════════════════════════════
# CRUD METER
# ════════════════════════════════════════════════════════════════════

class MeterCrudTest(DasarKwh):

    def _data(self, **kw):
        data = {
            'lokasi': self.gi.pk, 'nama': 'kWh Trafo 1', 'fungsi': 'trafo',
            'status_operasi': 'operasi', 'merk': 'EDMI', 'tipe': 'Mk10E',
            'serial_number': 'SN-001', 'jenis_meter': 'elektronik', 'fasa': '3',
            'kelas_akurasi': '0.2S', 'faktor_kali': '1500', 'komunikasi': 'manual',
        }
        data.update(kw)
        return data

    def test_tambah_memakai_lokasi_master(self):
        u = self._masuk()
        r = self.client.post(reverse('kwh_meter:meter_create'), self._data())
        m = KwhMeter.objects.get(nama='kWh Trafo 1')
        self.assertRedirects(r, reverse('kwh_meter:meter_detail', args=[m.pk]))
        self.assertEqual(m.lokasi, self.gi)
        self.assertEqual(m.created_by, u)
        self.assertEqual(m.faktor_kali, Decimal('1500'))
        self.assertTrue(AuditLog.objects.filter(app_label='kwh_meter', action='create', object_id=m.pk).exists())

    def test_serial_kembar_ditolak(self):
        self._masuk()
        self._meter(serial_number='SN-001')
        r = self.client.post(reverse('kwh_meter:meter_create'), self._data(serial_number='sn-001'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(KwhMeter.objects.count(), 1)
        self.assertContains(r, 'sudah dipakai')

    def test_serial_meter_terhapus_boleh_dipakai_lagi(self):
        self._masuk()
        self._meter(serial_number='SN-001', is_deleted=True)
        self.client.post(reverse('kwh_meter:meter_create'), self._data())
        self.assertEqual(KwhMeter.objects.filter(is_deleted=False).count(), 1)

    def test_tera_berikutnya_harus_sesudah_tera(self):
        self._masuk()
        r = self.client.post(reverse('kwh_meter:meter_create'),
                             self._data(tanggal_tera='2026-05-01', tera_berikutnya='2026-01-01'))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(KwhMeter.objects.exists())

    def test_edit(self):
        self._masuk('technician')
        m = self._meter()
        self.client.post(reverse('kwh_meter:meter_edit', args=[m.pk]),
                         self._data(nama='kWh Baru', lokasi=self.gi2.pk))
        m.refresh_from_db()
        self.assertEqual((m.nama, m.lokasi), ('kWh Baru', self.gi2))

    def test_hapus_adalah_soft_delete(self):
        u = self._masuk()
        m = self._meter()
        r = self.client.post(reverse('kwh_meter:meter_delete', args=[m.pk]))
        self.assertRedirects(r, reverse('kwh_meter:meter_list'))
        m.refresh_from_db()
        self.assertTrue(m.is_deleted)
        self.assertEqual(m.deleted_by, u)
        self.assertEqual(self.client.get(reverse('kwh_meter:meter_detail', args=[m.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse('kwh_meter:meter_list')), m.nama)

    def test_hapus_hanya_post(self):
        self._masuk()
        m = self._meter()
        self.assertEqual(self.client.get(reverse('kwh_meter:meter_delete', args=[m.pk])).status_code, 405)

    def test_lokasi_dengan_kwh_meter_tidak_bisa_dihapus(self):
        from django.db.models import ProtectedError
        self._meter()
        with self.assertRaises(ProtectedError):
            self.gi.delete()


# ════════════════════════════════════════════════════════════════════
# PEMBACAAN
# ════════════════════════════════════════════════════════════════════

class PembacaanTest(DasarKwh):

    def _baca(self, meter, jam_lalu, **stand):
        return PembacaanKwh.objects.create(
            meter=meter, waktu_baca=timezone.now() - timedelta(hours=jam_lalu), **stand)

    def test_input_pembacaan(self):
        u = self._masuk()
        m = self._meter()
        waktu = timezone.localtime().strftime('%Y-%m-%dT%H:%M')
        r = self.client.post(reverse('kwh_meter:pembacaan_tambah', args=[m.pk]),
                             {'waktu_baca': waktu, 'kwh_ekspor': '12345.678', 'kwh_impor': ''})
        self.assertRedirects(r, reverse('kwh_meter:meter_detail', args=[m.pk]))
        b = m.pembacaan_set.get()
        self.assertEqual(b.kwh_ekspor, Decimal('12345.678'))
        self.assertIsNone(b.kwh_impor)
        self.assertEqual(b.dibaca_oleh, u)

    def test_tanpa_stand_ditolak(self):
        self._masuk()
        m = self._meter()
        waktu = timezone.localtime().strftime('%Y-%m-%dT%H:%M')
        r = self.client.post(reverse('kwh_meter:pembacaan_tambah', args=[m.pk]), {'waktu_baca': waktu})
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, 'minimal satu stand', status_code=400)
        self.assertFalse(PembacaanKwh.objects.exists())

    def test_waktu_masa_depan_ditolak(self):
        self._masuk()
        m = self._meter()
        besok = (timezone.localtime() + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
        r = self.client.post(reverse('kwh_meter:pembacaan_tambah', args=[m.pk]),
                             {'waktu_baca': besok, 'kwh_ekspor': '1'})
        self.assertEqual(r.status_code, 400)

    def test_selisih_dikali_faktor_dan_stand_turun_ditandai(self):
        m = self._meter(faktor_kali=Decimal('2'))
        b1 = self._baca(m, 48, kwh_ekspor=Decimal('100'))
        b2 = self._baca(m, 24, kwh_ekspor=Decimal('150'))
        b3 = self._baca(m, 1, kwh_ekspor=Decimal('140'))
        baris = dengan_selisih(m, [b3, b2, b1], ['kwh_ekspor'])
        self.assertEqual(baris[1].kolom_isi[0]['selisih'], Decimal('50'))
        self.assertEqual(baris[1].kolom_isi[0]['primer'], Decimal('100'))
        self.assertTrue(baris[0].stand_turun)
        self.assertEqual(baris[0].kolom_isi[0]['primer'], Decimal('-20'))
        self.assertIsNone(baris[2].kolom_isi[0]['selisih'])   # pembacaan pertama

    def test_halaman_kedua_tetap_punya_selisih_baris_terakhir(self):
        self._masuk()
        m = self._meter()
        for i in range(25):   # PER_HALAMAN_BACA = 20
            self._baca(m, 100 - i, kwh_ekspor=Decimal(i * 10))
        r = self.client.get(reverse('kwh_meter:meter_detail', args=[m.pk]))
        baris = r.context['baris']
        self.assertEqual(len(baris), 20)
        self.assertEqual(baris[-1].kolom_isi[0]['selisih'], Decimal('10'))

    def test_kolom_kvarh_disembunyikan_bila_tak_pernah_diisi(self):
        self._masuk()
        m = self._meter()
        self._baca(m, 1, kwh_ekspor=Decimal('1'))
        r = self.client.get(reverse('kwh_meter:meter_detail', args=[m.pk]))
        self.assertEqual([k['field'] for k in r.context['kolom']], ['kwh_ekspor'])

    def test_koreksi_pembacaan(self):
        self._masuk()
        m = self._meter()
        b = self._baca(m, 1, kwh_ekspor=Decimal('1'))
        waktu = timezone.localtime(b.waktu_baca).strftime('%Y-%m-%dT%H:%M')
        self.client.post(reverse('kwh_meter:pembacaan_edit', args=[b.pk]),
                         {'waktu_baca': waktu, 'kwh_ekspor': '2'})
        b.refresh_from_db()
        self.assertEqual(b.kwh_ekspor, Decimal('2'))

    def test_hapus_pembacaan_hanya_superuser(self):
        self._masuk()
        m = self._meter()
        b = self._baca(m, 1, kwh_ekspor=Decimal('1'))
        self.assertEqual(self.client.post(reverse('kwh_meter:pembacaan_hapus', args=[b.pk])).status_code, 403)
        self.assertTrue(PembacaanKwh.objects.filter(pk=b.pk).exists())

        self.client.force_login(buat_user('viewer', superuser=True))
        self.client.post(reverse('kwh_meter:pembacaan_hapus', args=[b.pk]))
        self.assertFalse(PembacaanKwh.objects.filter(pk=b.pk).exists())


# ════════════════════════════════════════════════════════════════════
# DASHBOARD & DAFTAR
# ════════════════════════════════════════════════════════════════════

class DashboardTest(DasarKwh):

    def test_angka_dashboard(self):
        self._masuk()
        hari_ini = timezone.localdate()
        sudah = self._meter(nama='A', tera_berikutnya=hari_ini - timedelta(days=3))
        self._meter(nama='B', lokasi=self.gi2, tera_berikutnya=hari_ini + timedelta(days=10))
        self._meter(nama='C', status_operasi='gangguan')
        self._meter(nama='D', is_deleted=True)
        PembacaanKwh.objects.create(meter=sudah, kwh_ekspor=1)

        c = self.client.get(reverse('kwh_meter:dashboard_aset')).context
        self.assertEqual(c['total'], 3)
        self.assertEqual((c['jml_operasi'], c['jml_gangguan']), (2, 1))
        self.assertEqual((c['sudah_baca'], c['belum_baca'], c['pct_baca']), (1, 1, 50))
        self.assertEqual((c['tera_lewat'], c['tera_segera'], c['tera_kosong']), (1, 1, 1))
        rekap = {r['lokasi__nama']: r for r in c['per_lokasi']}
        self.assertEqual(rekap['GI TELLO']['total'], 2)
        self.assertEqual(rekap['GI TELLO']['belum_baca'], 0)
        self.assertEqual(rekap['GI SUNGGUMINASA']['belum_baca'], 1)

    def test_dashboard_kosong(self):
        self._masuk()
        r = self.client.get(reverse('kwh_meter:dashboard_aset'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Belum ada kWh Meter')

    def test_filter_belum_dibaca(self):
        self._masuk()
        sudah = self._meter(nama='Sudah Dibaca')
        self._meter(nama='Belum Dibaca')
        self._meter(nama='Tidak Operasi', status_operasi='tidak_operasi')
        PembacaanKwh.objects.create(meter=sudah, kwh_ekspor=1)
        r = self.client.get(reverse('kwh_meter:meter_list') + '?baca=belum')
        nama = [m.nama for m in r.context['halaman']]
        self.assertEqual(nama, ['Belum Dibaca'])

    def test_filter_lokasi_dan_tera(self):
        self._masuk()
        self._meter(nama='Lewat', tera_berikutnya=timezone.localdate() - timedelta(days=1))
        self._meter(nama='Lain', lokasi=self.gi2)
        r = self.client.get(reverse('kwh_meter:meter_list'), {'lokasi': self.gi.pk, 'tera': 'lewat'})
        self.assertEqual([m.nama for m in r.context['halaman']], ['Lewat'])
