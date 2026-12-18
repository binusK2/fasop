"""LM Telekomunikasi — aturan target/realisasi ketiga LM, halaman, dan isian manual."""
from datetime import date, datetime

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from auditlog.models import AuditLog
from devices.models import ULTG, Device, DeviceType, SiteLocation
from devices import tests_management
from devices.tests_management import _user
from fasop.hashids_helper import encode
from maintenance.models import Maintenance

from . import telekomunikasi as tel
from .models import MonitoringBaterai

TAHUN = 2026
HARI_INI = date(2026, 6, 15)


def _waktu(y, m, d, jam=10, menit=0):
    return timezone.make_aware(datetime(y, m, d, jam, menit), timezone.get_current_timezone())


class _Data(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catu = DeviceType.objects.create(name='Catu Daya')
        cls.radio = DeviceType.objects.create(name='Radio')
        cls.voip = DeviceType.objects.create(name='VoIP')
        cls.dcmon = DeviceType.objects.create(name='DC-MON')
        cls.tello = SiteLocation.objects.create(nama='GI TELLO 150')
        cls.maros = SiteLocation.objects.create(nama='GI MAROS')
        cls.bone = SiteLocation.objects.create(nama='GI BONE')
        cls.ultg_mks = ULTG.objects.create(nama='ULTG PANAKUKKANG')
        cls.ultg_mks.lokasi.add(cls.tello)
        cls.ultg_maros = ULTG.objects.create(nama='ULTG MAROS')
        cls.ultg_maros.lokasi.add(cls.maros)

    @classmethod
    def alat(cls, nama, jenis, lokasi, **kw):
        return Device.objects.create(nama=nama, jenis=jenis, merk='X', lokasi=lokasi, **kw)

    @staticmethod
    def pm(device, waktu, jenis='Preventive', **kw):
        return Maintenance.objects.create(device=device, maintenance_type=jenis, date=waktu, **kw)


class PopulasiTest(_Data):
    def test_adalah_gi(self):
        for nama in ('GI TELLO 150', 'GIS BONTOALA', 'gi  maros', 'GITET WOTU'):
            self.assertTrue(tel.adalah_gi(nama), nama)
        for nama in ('PLTD SUPPA', 'PB LUWUK', 'UP2B', 'GH BARUTA', 'GUDANG UP2B', 'GIANT', ''):
            self.assertFalse(tel.adalah_gi(nama), nama)

    def test_rectifier_48v(self):
        r = self.alat('R1', self.catu, 'GI TELLO 150', spesifikasi={'tegangan_output': '48V DC'})
        kosong = self.alat('R2', self.catu, 'GI TELLO 150', spesifikasi={'tegangan_output': ''})
        tanpa = self.alat('R3', self.catu, 'GI TELLO 150', spesifikasi={})
        v110 = self.alat('R4', self.catu, 'GI TELLO 150', spesifikasi={'tegangan_output': '110'})
        self.assertTrue(tel.rectifier_48v(r))
        self.assertTrue(tel.rectifier_48v(kosong))
        self.assertTrue(tel.rectifier_48v(tanpa))
        self.assertFalse(tel.rectifier_48v(v110))

    def test_populasi_rectifier(self):
        ikut = self.alat('RECT TELLO', self.catu, 'GI TELLO 150')
        self.alat('RECT PLTD', self.catu, 'PLTD SUPPA')
        self.alat('RECT MATI', self.catu, 'GI TELLO 150', status_operasi='tidak_operasi')
        self.alat('RECT IPP', self.catu, 'GI TELLO 150', status_aset='IPP')
        self.alat('RECT HAPUS', self.catu, 'GI TELLO 150', is_deleted=True)
        self.alat('RECT 110', self.catu, 'GI TELLO 150', spesifikasi={'tegangan_output': '110 VDC'})
        self.alat('RADIO', self.radio, 'GI TELLO 150')
        self.assertEqual([d.pk for d in tel.perangkat_rectifier()], [ikut.pk])

    def test_populasi_radio_voip(self):
        r = self.alat('RADIO TELLO', self.radio, 'GI TELLO 150')
        v = self.alat('VOIP MAROS', self.voip, 'GI MAROS')
        self.alat('VOIP UP2B', self.voip, 'UP2B')
        self.alat('RECT', self.catu, 'GI TELLO 150')
        self.assertEqual({d.pk for d in tel.perangkat_radio_voip()}, {r.pk, v.pk})


class PemeliharaanTest(_Data):
    def test_lm1_preventive_tahun_ini(self):
        sudah = self.alat('RECT TELLO', self.catu, 'GI TELLO 150')
        lalu = self.alat('RECT MAROS', self.catu, 'GI MAROS')
        korektif = self.alat('RECT BONE', self.catu, 'GI BONE')
        hapus = self.alat('RECT BONE 2', self.catu, 'GI BONE')
        self.pm(sudah, _waktu(2026, 3, 2), status='Done')
        self.pm(lalu, _waktu(2025, 12, 20))
        self.pm(korektif, _waktu(2026, 2, 1), jenis='Corrective')
        self.pm(hapus, _waktu(2026, 2, 1), is_deleted=True)

        lm1 = tel.hitung(TAHUN, hari_ini=HARI_INI)['lm'][0]
        self.assertEqual((lm1['target'], lm1['realisasi'], lm1['sisa'], lm1['persen']), (4, 1, 3, 25.0))
        status = {b['device'].pk: b['selesai'] for b in lm1['baris']}
        self.assertEqual(status, {sudah.pk: True, lalu.pk: False, korektif.pk: False, hapus.pk: False})

    def test_batas_tahun_waktu_lokal(self):
        """1 Jan 00.30 WITA = 31 Des UTC — tetap tahun baru, karena batasnya waktu lokal."""
        r = self.alat('RECT', self.catu, 'GI TELLO 150')
        self.pm(r, _waktu(2026, 1, 1, 0, 30))
        self.assertEqual(tel.hitung(2026, hari_ini=HARI_INI)['lm'][0]['realisasi'], 1)
        self.assertEqual(tel.hitung(2025, hari_ini=HARI_INI)['lm'][0]['realisasi'], 0)

    def test_belum_ttd_am_tetap_terhitung(self):
        r = self.alat('RECT', self.catu, 'GI TELLO 150')
        self.pm(r, _waktu(2026, 4, 1), status='Open')
        baris = tel.hitung(TAHUN, hari_ini=HARI_INI)['lm'][0]['baris'][0]
        self.assertTrue(baris['selesai'])
        self.assertTrue(baris['belum_ttd'])

    def test_lm3_per_jenis(self):
        radio = self.alat('RADIO', self.radio, 'GI TELLO 150')
        self.alat('VOIP 1', self.voip, 'GI TELLO 150')
        voip2 = self.alat('VOIP 2', self.voip, 'GI MAROS')
        self.pm(radio, _waktu(2026, 5, 1))
        self.pm(voip2, _waktu(2026, 1, 9))
        self.pm(voip2, _waktu(2026, 4, 9))
        lm3 = tel.hitung(TAHUN, hari_ini=HARI_INI)['lm'][2]
        self.assertEqual((lm3['target'], lm3['realisasi']), (3, 2))
        self.assertEqual([(j['jenis'], j['realisasi'], j['target']) for j in lm3['per_jenis']],
                         [('Radio', 1, 1), ('VoIP', 1, 2)])
        b = next(b for b in lm3['baris'] if b['device'].pk == voip2.pk)
        self.assertEqual(b['jumlah_pm'], 2)
        self.assertEqual(b['selesai_pada'], date(2026, 1, 9))  # yang PERTAMA menentukan bulan selesai
        self.assertEqual(timezone.localtime(b['terakhir'].date).date(), date(2026, 4, 9))

    def test_kumulatif_per_bulan(self):
        a = self.alat('RECT A', self.catu, 'GI TELLO 150')
        b = self.alat('RECT B', self.catu, 'GI MAROS')
        self.alat('RECT C', self.catu, 'GI BONE')
        self.alat('RECT D', self.catu, 'GI BONE')
        self.pm(a, _waktu(2026, 2, 10))
        self.pm(b, _waktu(2026, 5, 31, 23, 50))
        kum = tel.hitung(TAHUN, hari_ini=HARI_INI)['lm'][0]['kumulatif']
        self.assertEqual(kum[:6], [0.0, 25.0, 25.0, 25.0, 50.0, 50.0])
        self.assertEqual(kum[6:], [None] * 6)  # bulan yang belum datang tidak digambar

    def test_saring_ultg_dan_ringkasan(self):
        a = self.alat('RECT TELLO', self.catu, 'GI TELLO 150')
        self.alat('RECT MAROS', self.catu, 'GI MAROS')
        self.alat('RECT BONE', self.catu, 'GI BONE')
        self.pm(a, _waktu(2026, 2, 10))
        data = tel.hitung(TAHUN, ultg=self.ultg_mks, hari_ini=HARI_INI)
        self.assertEqual((data['lm'][0]['target'], data['lm'][0]['realisasi']), (1, 1))
        ringkas = {u['nama']: u['lm'][0] for u in data['per_ultg']}
        self.assertEqual(list(ringkas), ['ULTG MAROS', 'ULTG PANAKUKKANG', tel.TANPA_ULTG])
        self.assertEqual(ringkas['ULTG PANAKUKKANG']['persen'], 100.0)
        self.assertEqual(ringkas['ULTG MAROS']['persen'], 0.0)
        self.assertEqual(ringkas[tel.TANPA_ULTG]['target'], 1)

    def test_lokasi_dicocokkan_tanpa_beda_huruf(self):
        self.alat('RECT', self.catu, 'gi  tello 150')
        data = tel.hitung(TAHUN, hari_ini=HARI_INI)
        self.assertEqual(data['lm'][0]['baris'][0]['ultg_nama'], 'ULTG PANAKUKKANG')
        self.assertEqual(data['lm'][1]['baris'][0]['site'], self.tello)

    def test_query_tidak_tumbuh_per_perangkat(self):
        for i in range(3):
            self.pm(self.alat(f'R{i}', self.catu, 'GI TELLO 150'), _waktu(2026, 3, 1))
        self.pm(self.alat('V', self.voip, 'GI TELLO 150'), _waktu(2026, 3, 1))
        with CaptureQueriesContext(connection) as satu:
            tel.hitung(TAHUN, hari_ini=HARI_INI)
        for i in range(12):
            self.pm(self.alat(f'S{i}', self.voip, 'GI MAROS'), _waktu(2026, 3, 1))
            self.pm(self.alat(f'T{i}', self.catu, 'GI BONE'), _waktu(2026, 3, 1))
        with self.assertNumQueries(len(satu.captured_queries)):
            tel.hitung(TAHUN, hari_ini=HARI_INI)


class BateraiTest(_Data):
    def test_target_dan_status(self):
        self.alat('RECT TELLO 1', self.catu, 'GI TELLO 150')
        self.alat('RECT TELLO 2', self.catu, 'GI TELLO 150')
        self.alat('RECT MAROS', self.catu, 'GI MAROS')
        self.alat('RECT BONE', self.catu, 'GI BONE')
        self.alat('DCMON TELLO', self.dcmon, 'GI TELLO 150')
        self.alat('RADIO TANPA RECT', self.radio, 'GI LAIN')
        MonitoringBaterai.objects.create(lokasi=self.tello, status='terpasang', tanggal_pasang=date(2025, 8, 1))
        MonitoringBaterai.objects.create(lokasi=self.maros, status='terpasang', tanggal_pasang=date(2027, 1, 5))
        MonitoringBaterai.objects.create(lokasi=self.bone, status='tidak_target', keterangan='GI akan dibongkar')

        lm2 = tel.hitung(TAHUN, hari_ini=HARI_INI)['lm'][1]
        # BONE tidak ditargetkan; MAROS terpasang SETELAH 2026 → belum.
        self.assertEqual((lm2['target'], lm2['realisasi'], lm2['tidak_target']), (2, 1, 1))
        baris = {b['lokasi']: b for b in lm2['baris']}
        self.assertEqual(list(baris), ['GI BONE', 'GI MAROS', 'GI TELLO 150'])
        self.assertEqual(baris['GI TELLO 150']['jumlah_rectifier'], 2)
        self.assertTrue(baris['GI TELLO 150']['ada_dcmon'])
        self.assertFalse(baris['GI MAROS']['ada_dcmon'])
        # Terpasang sebelum tahun itu terhitung sejak Januari.
        self.assertEqual(lm2['kumulatif'][0], 50.0)

    def test_gi_tanpa_isian_belum(self):
        self.alat('RECT', self.catu, 'GI MAROS')
        b = tel.hitung(TAHUN, hari_ini=HARI_INI)['lm'][1]['baris'][0]
        self.assertEqual((b['status'], b['selesai'], b['catatan']), ('belum', False, None))


class HalamanTest(_Data):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.teknisi = _user('teknisi', 'technician')
        cls.viewer = _user('pengamat', 'viewer')
        cls.mgmt = _user('direksi', 'management')
        cls.rect = cls.alat('RECT TELLO', cls.catu, 'GI TELLO 150')

    def url_ubah(self, site):
        return reverse('lead_tel_baterai_ubah', args=[site.pk])

    def test_dashboard_dan_sidebar(self):
        self.client.force_login(self.viewer)
        r = self.client.get(reverse('lead_tel'), {'tahun': TAHUN})
        self.assertEqual(r.status_code, 200)
        isi = r.content.decode()
        self.assertIn('LM Telekomunikasi 2026', isi)
        self.assertIn(f'href="{reverse("lead_tel")}"', isi)
        self.assertNotIn(self.url_ubah(self.tello), isi)

    def test_tab_baterai_tombol_ubah_untuk_teknisi(self):
        self.client.force_login(self.teknisi)
        isi = self.client.get(reverse('lead_tel'), {'tab': 'tel2'}).content.decode()
        self.assertIn(self.url_ubah(self.tello), isi)
        self.assertNotIn(f'/{self.tello.pk}/ubah/', isi)  # hashid, bukan pk

    def test_management_tanpa_tautan_ubah(self):
        """Pemeriksaan yang sama dengan tes role Management, untuk ketiga tab (tes itu hanya
        membuka tab bawaan dari sidebar)."""
        self.client.force_login(self.mgmt)
        uji = tests_management.TampilanManagementTest(methodName='test_halaman_menu_tanpa_aksi_tulis')
        uji.client = self.client
        for tab in ('tel1', 'tel2', 'tel3'):
            with self.subTest(tab=tab):
                uji._tanpa_aksi_tulis(f"{reverse('lead_tel')}?tab={tab}")
        self.assertEqual(self.client.get(self.url_ubah(self.tello)).status_code, 403)

    def test_parameter_aneh_tidak_error(self):
        self.client.force_login(self.viewer)
        for q in ({'tahun': 'abc'}, {'tahun': '1800'}, {'ultg': 'zzz'}, {'tab': 'x'}):
            self.assertEqual(self.client.get(reverse('lead_tel'), q).status_code, 200, q)
        r = self.client.get(reverse('lead_tel'), {'ultg': encode(self.ultg_mks.pk)})
        self.assertEqual(r.context['ultg_pilih'], self.ultg_mks)

    def test_simpan_dan_audit(self):
        self.client.force_login(self.teknisi)
        r = self.client.post(self.url_ubah(self.tello), {
            'status': 'terpasang', 'tanggal_pasang': '2026-03-04', 'perangkat': 'BMS-48', 'keterangan': '',
            'tahun': '2026', 'ultg': encode(self.ultg_mks.pk)})
        self.assertRedirects(r, f"{reverse('lead_tel')}?tahun=2026&ultg={encode(self.ultg_mks.pk)}&tab=tel2",
                             fetch_redirect_response=False)
        m = MonitoringBaterai.objects.get(lokasi=self.tello)
        self.assertEqual((m.status, m.tanggal_pasang, m.created_by, m.updated_by),
                         ('terpasang', date(2026, 3, 4), self.teknisi, self.teknisi))
        log = AuditLog.objects.get(app_label='lead_measure')
        self.assertEqual(log.action, AuditLog.CREATE)
        self.assertIn('Status: - → Terpasang', log.detail)

        # Simpan tanpa perubahan tidak menulis audit log.
        self.client.post(self.url_ubah(self.tello), {
            'status': 'terpasang', 'tanggal_pasang': '2026-03-04', 'perangkat': 'BMS-48', 'keterangan': ''})
        self.assertEqual(AuditLog.objects.filter(app_label='lead_measure').count(), 1)
        self.assertEqual(tel.hitung(TAHUN, hari_ini=HARI_INI)['lm'][1]['realisasi'], 1)

    def test_validasi(self):
        self.client.force_login(self.teknisi)
        r = self.client.post(self.url_ubah(self.tello), {'status': 'terpasang', 'tanggal_pasang': ''})
        self.assertEqual(r.status_code, 200)
        self.assertIn('Isi tanggal terpasang', r.content.decode())
        r = self.client.post(self.url_ubah(self.tello), {'status': 'tidak_target', 'keterangan': '  '})
        self.assertIn('Tulis alasan', r.content.decode())
        self.assertFalse(MonitoringBaterai.objects.exists())

    def test_gi_bukan_target_ditolak(self):
        self.client.force_login(self.teknisi)
        r = self.client.post(self.url_ubah(self.bone), {'status': 'terpasang', 'tanggal_pasang': '2026-03-04'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(MonitoringBaterai.objects.exists())

    def test_viewer_ditolak(self):
        self.client.force_login(self.viewer)
        r = self.client.post(self.url_ubah(self.tello), {'status': 'proses'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(MonitoringBaterai.objects.exists())
