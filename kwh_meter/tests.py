"""
Tes kWh Meter: akses role Meter/Teknisi/lainnya, CRUD aset, foto peralatan,
pemilik aset, pembacaan stand (aktif maupun disembunyikan), dan angka dashboard.

Yang paling dijaga adalah kesepakatan menu ↔ MeterAccessMiddleware (pelajaran
role UP2D & Dispatcher): tautan sidebar role Meter yang dipantulkan middleware
gagal diam-diam — diklik, lalu kembali ke dashboard tanpa pesan apa pun.
"""
import io
import os
import re
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import ProtectedError
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from auditlog.models import AuditLog
from devices.middleware import MeterAccessMiddleware
from devices.models import SiteLocation

from .models import FotoKwhMeter, KwhMeter, PembacaanKwh, PemilikAset
from .pembacaan import dengan_selisih

BACA_AKTIF = override_settings(KWH_PEMBACAAN_AKTIF=True)
BACA_MATI = override_settings(KWH_PEMBACAAN_AKTIF=False)


def gambar(nama='foto.jpg', fmt='JPEG', ukuran=(640, 480)):
    """Berkas gambar sungguhan (Pillow), supaya validasi isi ikut teruji."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', ukuran, (200, 120, 40)).save(buf, format=fmt)
    return SimpleUploadedFile(nama, buf.getvalue(), content_type='image/jpeg')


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
        # Dua keadaan saklar pembacaan menggambar menu yang berbeda — keduanya diuji.
        for aktif in (False, True):
            with self.subTest(pembacaan_aktif=aktif), override_settings(KWH_PEMBACAAN_AKTIF=aktif):
                isi = self.client.get(reverse('kwh_meter:dashboard_aset')).content.decode()
                sidebar = isi[isi.index('<div id="sidebar">'):isi.index('<!-- MAIN CONTENT -->')]
                tautan = set(re.findall(r'href="(/[^"]*)"', sidebar))
                self.assertTrue(tautan)
                for t in sorted(tautan):
                    self.assertTrue(self._lolos(u, t), f'{t} dipantulkan middleware')
                self.assertNotIn(reverse('device_list'), sidebar,
                                 'menu Peralatan bocor ke role Meter')
                self.assertEqual('?baca=belum' in sidebar, aktif)
                self.assertIn('?foto=belum', sidebar)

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

@BACA_AKTIF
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

    @BACA_AKTIF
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

    @BACA_AKTIF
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


# ════════════════════════════════════════════════════════════════════
# PEMBACAAN DISEMBUNYIKAN (KWH_PEMBACAAN_AKTIF=False, bawaan)
# ════════════════════════════════════════════════════════════════════

@BACA_MATI
class PembacaanDisembunyikanTest(DasarKwh):

    def test_bawaan_setting_adalah_mati(self):
        from django.conf import settings as dj
        from .pembacaan import pembacaan_aktif
        with override_settings():
            del dj.KWH_PEMBACAAN_AKTIF
            self.assertFalse(pembacaan_aktif())

    def test_detail_tanpa_input_dan_riwayat(self):
        self._masuk()
        m = self._meter()
        PembacaanKwh.objects.create(meter=m, kwh_ekspor=123)
        r = self.client.get(reverse('kwh_meter:meter_detail', args=[m.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'id="input-baca"')
        self.assertNotContains(r, 'Riwayat Pembacaan')
        self.assertNotContains(r, reverse('kwh_meter:pembacaan_tambah', args=[m.pk]))
        self.assertContains(r, 'id="foto"')

    def test_url_pembacaan_404_dan_tidak_menyimpan(self):
        self._masuk(superuser=True)
        m = self._meter()
        b = PembacaanKwh.objects.create(meter=m, kwh_ekspor=1)
        r = self.client.post(reverse('kwh_meter:pembacaan_tambah', args=[m.pk]),
                             {'waktu_baca': '2026-01-05T08:00', 'kwh_ekspor': '5'})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(PembacaanKwh.objects.count(), 1)
        self.assertEqual(self.client.get(reverse('kwh_meter:pembacaan_edit', args=[b.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('kwh_meter:pembacaan_hapus', args=[b.pk])).status_code, 404)
        self.assertTrue(PembacaanKwh.objects.filter(pk=b.pk).exists(), 'data lama tidak boleh tersentuh')

    def test_dashboard_dan_daftar_tanpa_pembacaan(self):
        self._masuk()
        self._meter(nama='Satu')
        self._meter(nama='Dua')
        r = self.client.get(reverse('kwh_meter:dashboard_aset'))
        self.assertFalse(r.context['pembacaan_aktif'])
        self.assertNotContains(r, 'meter operasi sudah dibaca')
        self.assertNotContains(r, 'Belum Dibaca')
        self.assertContains(r, 'Kelengkapan Foto')
        # ?baca= dari tautan lama diabaikan, bukan diam-diam menyaring.
        r = self.client.get(reverse('kwh_meter:meter_list') + '?baca=belum')
        self.assertEqual(r.context['jumlah'], 2)
        self.assertNotContains(r, 'name="baca"')
        self.assertNotContains(r, '#input-baca')


# ════════════════════════════════════════════════════════════════════
# FOTO PERALATAN
# ════════════════════════════════════════════════════════════════════

class FotoTest(DasarKwh):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.mkdtemp(prefix='kwh-foto-tes-')
        cls._override = override_settings(MEDIA_ROOT=cls._media)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()

    def _unggah(self, meter, berkas, keterangan=''):
        return self.client.post(reverse('kwh_meter:foto_tambah', args=[meter.pk]),
                                {'foto': berkas, 'keterangan': keterangan})

    def test_unggah_beberapa_foto_dengan_thumbnail(self):
        self._masuk()
        m = self._meter()
        r = self._unggah(m, [gambar('a.jpg'), gambar('b.png', 'PNG')], 'Nameplate')
        self.assertRedirects(r, reverse('kwh_meter:meter_detail', args=[m.pk]) + '#foto',
                             fetch_redirect_response=False)
        foto = list(m.foto_set.all())
        self.assertEqual(len(foto), 2)
        for f in foto:
            self.assertEqual(f.keterangan, 'Nameplate')
            self.assertTrue(f.thumbnail, 'thumbnail tidak dibuat')
            self.assertTrue(os.path.exists(f.foto.path))
        self.assertTrue(AuditLog.objects.filter(app_label='kwh_meter',
                                                model_name='Foto kWh Meter').exists())
        isi = self.client.get(reverse('kwh_meter:meter_detail', args=[m.pk]))
        self.assertContains(isi, foto[0].thumbnail.url)

    def test_berkas_bukan_gambar_ditolak(self):
        self._masuk()
        m = self._meter()
        palsu = SimpleUploadedFile('foto.jpg', b'MZ\x90\x00 bukan gambar', content_type='image/jpeg')
        r = self._unggah(m, [gambar('ok.jpg'), palsu])
        self.assertEqual(m.foto_set.count(), 0, 'satu berkas salah = tidak ada yang disimpan')
        pesan = [str(x) for x in r.wsgi_request._messages]
        self.assertTrue(any('bukan berkas gambar' in p for p in pesan), pesan)

    def test_format_selain_foto_biasa_ditolak(self):
        # Pillow bisa membuka BMP (dan EPS, lewat Ghostscript), tapi browser tidak
        # menampilkannya — ditolak walau namanya .jpg.
        self._masuk()
        m = self._meter()
        self._unggah(m, [gambar('foto.jpg', 'BMP')])
        self.assertEqual(m.foto_set.count(), 0)

    def test_maksimal_sepuluh_foto_sekali_unggah(self):
        self._masuk()
        m = self._meter()
        self._unggah(m, [gambar(f'{i}.jpg', ukuran=(8, 8)) for i in range(11)])
        self.assertEqual(m.foto_set.count(), 0)

    def test_foto_saat_tambah_meter(self):
        self._masuk()
        data = {'lokasi': self.gi.pk, 'nama': 'kWh Baru', 'fungsi': 'trafo',
                'status_operasi': 'operasi', 'merk': 'EDMI', 'jenis_meter': 'elektronik',
                'fasa': '3', 'faktor_kali': '1', 'komunikasi': 'manual',
                'foto_baru': [gambar('depan.jpg'), gambar('segel.jpg')],
                'keterangan_foto': 'Tampak depan'}
        r = self.client.post(reverse('kwh_meter:meter_create'), data)
        m = KwhMeter.objects.get(nama='kWh Baru')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(m.foto_set.filter(keterangan='Tampak depan').count(), 2)

    def test_hapus_foto_soft_delete_dan_berkas_tetap(self):
        u = self._masuk()
        m = self._meter()
        self._unggah(m, [gambar()])
        f = m.foto_set.get()
        self.assertEqual(self.client.get(reverse('kwh_meter:foto_hapus', args=[f.pk])).status_code, 405)
        self.client.post(reverse('kwh_meter:foto_hapus', args=[f.pk]))
        f.refresh_from_db()
        self.assertTrue(f.is_deleted)
        self.assertEqual(f.deleted_by, u)
        self.assertTrue(os.path.exists(f.foto.path), 'berkas harus tetap ada supaya bisa dipulihkan')
        isi = self.client.get(reverse('kwh_meter:meter_detail', args=[m.pk]))
        self.assertNotContains(isi, f.foto.url)

    def test_hapus_permanen_membuang_berkas(self):
        self._masuk()
        m = self._meter()
        self._unggah(m, [gambar()])
        f = m.foto_set.get()
        jalur = [f.foto.path, f.thumbnail.path]
        with self.captureOnCommitCallbacks(execute=True):
            f.delete()
        for p in jalur:
            self.assertFalse(os.path.exists(p), p)

    def test_dashboard_dan_filter_foto(self):
        self._masuk()
        ada = self._meter(nama='Ada Foto')
        self._meter(nama='Tanpa Foto')
        terhapus = self._meter(nama='Fotonya Terhapus')
        self._unggah(ada, [gambar()])
        self._unggah(terhapus, [gambar()])
        terhapus.foto_set.update(is_deleted=True)

        c = self.client.get(reverse('kwh_meter:dashboard_aset')).context
        self.assertEqual((c['ada_foto'], c['tanpa_foto']), (1, 2))
        r = self.client.get(reverse('kwh_meter:meter_list') + '?foto=belum')
        self.assertEqual(sorted(m.nama for m in r.context['halaman']), ['Fotonya Terhapus', 'Tanpa Foto'])
        r = self.client.get(reverse('kwh_meter:meter_list') + '?foto=ada')
        self.assertEqual([(m.nama, m.jml_foto) for m in r.context['halaman']], [('Ada Foto', 1)])

    def test_role_lain_tidak_bisa_unggah(self):
        self._masuk(role='viewer')
        m = self._meter()
        self.assertEqual(self._unggah(m, [gambar()]).status_code, 403)
        self.assertEqual(FotoKwhMeter.objects.count(), 0)


# ════════════════════════════════════════════════════════════════════
# PEMILIK ASET
# ════════════════════════════════════════════════════════════════════

class PemilikAsetTest(DasarKwh):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.up2b = PemilikAset.objects.create(nama='PLN UP2B Sulbagsel', urutan=1)
        cls.uid = PemilikAset.objects.create(nama='PLN UID Sulselrabar', urutan=2)
        cls.lama = PemilikAset.objects.create(nama='Pemilik Lama', aktif=False)

    def test_form_hanya_menawarkan_pemilik_aktif(self):
        self._masuk()
        r = self.client.get(reverse('kwh_meter:meter_create'))
        pilihan = list(r.context['form'].fields['pemilik'].queryset)
        self.assertEqual(pilihan, [self.up2b, self.uid])

    def test_pemilik_nonaktif_tetap_terpilih_saat_edit(self):
        self._masuk()
        m = self._meter(pemilik=self.lama)
        r = self.client.get(reverse('kwh_meter:meter_edit', args=[m.pk]))
        self.assertIn(self.lama, r.context['form'].fields['pemilik'].queryset)
        data = {'lokasi': self.gi.pk, 'nama': m.nama, 'fungsi': m.fungsi, 'pemilik': self.lama.pk,
                'status_operasi': 'operasi', 'merk': 'X', 'jenis_meter': 'elektronik',
                'fasa': '3', 'faktor_kali': '1', 'komunikasi': 'manual'}
        self.client.post(reverse('kwh_meter:meter_edit', args=[m.pk]), data)
        m.refresh_from_db()
        self.assertEqual((m.merk, m.pemilik), ('X', self.lama))

    def test_simpan_dan_tampil_di_detail(self):
        self._masuk()
        data = {'lokasi': self.gi.pk, 'nama': 'kWh IBT', 'fungsi': 'ibt', 'pemilik': self.uid.pk,
                'status_operasi': 'operasi', 'merk': 'EDMI', 'jenis_meter': 'elektronik',
                'fasa': '3', 'faktor_kali': '1', 'komunikasi': 'manual'}
        self.client.post(reverse('kwh_meter:meter_create'), data)
        m = KwhMeter.objects.get(nama='kWh IBT')
        self.assertEqual(m.pemilik, self.uid)
        self.assertContains(self.client.get(reverse('kwh_meter:meter_detail', args=[m.pk])),
                            'PLN UID Sulselrabar')

    def test_dashboard_dan_filter_pemilik(self):
        self._masuk()
        self._meter(nama='A', pemilik=self.uid)
        self._meter(nama='B', pemilik=self.up2b)
        self._meter(nama='C', pemilik=self.up2b)
        self._meter(nama='D')
        rekap = self.client.get(reverse('kwh_meter:dashboard_aset')).context['per_pemilik']
        self.assertEqual([(r['nama'], r['total']) for r in rekap],
                         [('PLN UP2B Sulbagsel', 2), ('PLN UID Sulselrabar', 1), ('Belum ditentukan', 1)])
        daftar = reverse('kwh_meter:meter_list')
        r = self.client.get(daftar, {'pemilik': self.up2b.pk})
        self.assertEqual(sorted(m.nama for m in r.context['halaman']), ['B', 'C'])
        r = self.client.get(daftar, {'pemilik': 'kosong'})
        self.assertEqual([m.nama for m in r.context['halaman']], ['D'])

    def test_pemilik_yang_dipakai_tidak_bisa_dihapus(self):
        self._meter(pemilik=self.uid)
        with self.assertRaises(ProtectedError):
            self.uid.delete()

    def test_halaman_admin_terbuka(self):
        self._masuk(superuser=True)
        for nama in ('admin:kwh_meter_pemilikaset_changelist', 'admin:kwh_meter_fotokwhmeter_changelist',
                     'admin:kwh_meter_kwhmeter_changelist'):
            self.assertEqual(self.client.get(reverse(nama)).status_code, 200, nama)
        m = self._meter(pemilik=self.uid)
        self.assertEqual(self.client.get(reverse('admin:kwh_meter_kwhmeter_change', args=[m.pk])).status_code, 200)


# ════════════════════════════════════════════════════════════════════
# HALAMAN DETAIL — tata letak mengikuti Device Detail (Peralatan)
# ════════════════════════════════════════════════════════════════════

class DetailMeterTest(DasarKwh):
    def _buka(self, m):
        return self.client.get(reverse('kwh_meter:meter_detail', args=[m.pk]))

    def test_bagian_bagian_seperti_device_detail(self):
        self._masuk()
        m = self._meter(faktor_kali=Decimal('3000000.0000'), rasio_ct='2000/1 A')
        r = self._buka(m)
        for teks in ('id="modalHapusMeter"', 'Spesifikasi Meter', 'id="foto"',
                     'Status Tera &amp; Segel', 'data-kembali', 'id="lightbox"'):
            self.assertContains(r, teks)
        # Faktor kali tanpa nol di belakang koma, rasio apa adanya.
        self.assertContains(r, '>3000000<')
        self.assertContains(r, '2000/1 A')
        # Tombol hapus meter tetap POST ke meter_delete (soft delete).
        self.assertContains(r, f'action="{reverse("kwh_meter:meter_delete", args=[m.pk])}"')

    def test_status_tera_dan_sisa_hari(self):
        self._masuk()
        hari_ini = timezone.localdate()
        lewat = self._meter(nama='Lewat', tera_berikutnya=hari_ini - timedelta(days=12))
        r = self._buka(lewat)
        self.assertContains(r, 'Lewat jadwal tera')
        self.assertContains(r, 'hr lewat')
        self.assertEqual(r.context['hari_tera_abs'], 12)
        self.assertEqual(r.context['sisa_hari_tera'], -12)

        kosong = self._meter(nama='Kosong')
        r = self._buka(kosong)
        self.assertContains(r, 'Jadwal tera belum diisi')
        self.assertIsNone(r.context['sisa_hari_tera'])

    def test_umur_dari_tahun_pasang(self):
        self._masuk()
        tahun = timezone.localdate().year
        r = self._buka(self._meter(tahun_pasang=tahun - 16))
        self.assertEqual(r.context['umur'], 16)
        self.assertContains(r, '16 Tahun')
        # Tahun pasang di masa depan (salah ketik) tidak menghasilkan umur negatif.
        r = self._buka(self._meter(nama='Masa depan', tahun_pasang=tahun + 1))
        self.assertIsNone(r.context['umur'])

    def test_tanpa_foto_menawarkan_unggah(self):
        self._masuk()
        r = self._buka(self._meter())
        self.assertContains(r, 'data-buka-unggah')
        self.assertContains(r, 'Belum ada foto peralatan')
        self.assertNotContains(r, 'id="fotoCarousel"')
