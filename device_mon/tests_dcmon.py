"""
Tes DC Monitoring (/device-mon/dc/) — device_mon/dcmon.py.

Struktur sys_dcmon tidak dipatok di kode, jadi yang dijaga di sini adalah
tebakan peran kolom, klasifikasi status, dan jalur PostgreSQL/MSSQL —
termasuk bahwa kegagalan dikembalikan sebagai `error`, bukan exception.
"""
import datetime
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from device_mon import dcmon


class TebakPeranTest(TestCase):
    def test_peran_dari_nama_dan_tipe_kolom(self):
        kolom = ['ID', 'GI', 'VOLT', 'STATUS', 'UPDATE_TIME']
        jenis = {'ID': 'angka', 'GI': 'teks', 'VOLT': 'angka',
                 'STATUS': 'teks', 'UPDATE_TIME': 'waktu'}
        peran = dcmon.tebak_peran(kolom, jenis)
        self.assertEqual(peran['nama'], 'GI')
        self.assertEqual(peran['status'], 'STATUS')
        self.assertEqual(peran['waktu'], 'UPDATE_TIME')
        self.assertEqual(peran['nilai'], ['ID', 'VOLT'])

    def test_tanpa_kolom_status(self):
        peran = dcmon.tebak_peran(['LOKASI', 'V'], {'LOKASI': 'teks', 'V': 'angka'})
        self.assertIsNone(peran['status'])
        self.assertEqual(peran['nama'], 'LOKASI')

    def test_klasifikasi_status(self):
        self.assertEqual(dcmon.klasifikasi_status(' up '), 'normal')
        self.assertEqual(dcmon.klasifikasi_status('ALARM'), 'gangguan')
        self.assertEqual(dcmon.klasifikasi_status('Warning'), 'warning')
        # Angka sengaja tidak ditebak — arti 0/1 beda per tabel.
        self.assertEqual(dcmon.klasifikasi_status(1), 'unknown')
        self.assertEqual(dcmon.klasifikasi_status(None), 'unknown')


class BacaPostgresTest(TestCase):
    def setUp(self):
        with connection.cursor() as cur:
            cur.execute('CREATE TABLE sys_dcmon (gi VARCHAR(50), volt REAL, '
                        'status VARCHAR(20), waktu TIMESTAMP)')
            cur.execute("INSERT INTO sys_dcmon VALUES ('GI TELLO', 110.5, 'NORMAL', %s)",
                        [datetime.datetime(2026, 12, 8, 10, 0)])
            cur.execute("INSERT INTO sys_dcmon VALUES ('GI BOSOWA', 98.2, 'ALARM', %s)",
                        [datetime.datetime(2026, 12, 8, 10, 5)])

    def tearDown(self):
        with connection.cursor() as cur:
            cur.execute('DROP TABLE sys_dcmon')

    def test_baca_dari_database_fasop(self):
        h = dcmon.baca_dcmon()
        self.assertTrue(h['ok'], h['error'])
        self.assertEqual(h['sumber'], 'PostgreSQL FASOP')
        self.assertEqual(h['kolom'], ['gi', 'volt', 'status', 'waktu'])
        self.assertEqual(h['peran']['status'], 'status')
        self.assertEqual(h['ringkasan']['total'], 2)
        self.assertEqual(h['ringkasan']['normal'], 1)
        self.assertEqual(h['ringkasan']['gangguan'], 1)

    @override_settings(DCMON_SOURCE='mssql', MSSQL_HOST='')
    def test_mode_mssql_tidak_menyentuh_postgres(self):
        h = dcmon.baca_dcmon()
        self.assertFalse(h['ok'])
        self.assertEqual(h['sumber'], 'Historian MSSQL')
        self.assertIn('MSSQL_HOST', h['error'])


class BacaFallbackTest(TestCase):
    @override_settings(DCMON_SOURCE='postgres')
    def test_tabel_tidak_ada_jadi_error_bukan_exception(self):
        h = dcmon.baca_dcmon()
        self.assertFalse(h['ok'])
        self.assertIn('sys_dcmon', h['error'])

    @override_settings(DCMON_SOURCE='auto')
    def test_auto_jatuh_ke_mssql(self):
        with patch.object(dcmon, '_baca_mssql',
                          return_value=(['RTU', 'STATE'], [['GI A', 'DOWN']])) as m:
            h = dcmon.baca_dcmon()
        m.assert_called_once_with('dbo.SYS_DCMON')
        self.assertTrue(h['ok'])
        self.assertEqual(h['ringkasan']['gangguan'], 1)

    @override_settings(DCMON_SOURCE='mssql', DCMON_MSSQL_TABLE='dbo.X; DROP TABLE y')
    def test_nama_tabel_mssql_divalidasi(self):
        with patch.object(dcmon, '_baca_mssql') as m:
            h = dcmon.baca_dcmon()
        m.assert_not_called()
        self.assertFalse(h['ok'])


class HalamanDcTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('admin', 'a@a.id', 'pw-uji-123')
        # Profil bawaan memaksa ganti password — matikan supaya tidak dialihkan.
        self.user.profile.force_password_change = False
        self.user.profile.save(update_fields=['force_password_change'])
        self.client.force_login(self.user)

    def test_halaman_dan_menu(self):
        r = self.client.get(reverse('dm_dc_dashboard'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'DC Monitoring')
        self.assertContains(r, reverse('dm_api_dcmon'))
        # Sub menu ada di sidebar Device Monitor halaman lain juga.
        r = self.client.get(reverse('dm_rtu_dashboard'))
        self.assertContains(r, reverse('dm_dc_dashboard'))

    @override_settings(DCMON_SOURCE='postgres')
    def test_api_selalu_json(self):
        r = self.client.get(reverse('dm_api_dcmon'))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()['ok'])

    def test_wajib_login(self):
        self.client.logout()
        r = self.client.get(reverse('dm_api_dcmon'))
        self.assertEqual(r.status_code, 302)
