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
from device_mon.models import AmbangDcmon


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
        from opsis import cache
        cache._cache.pop('dcmon', None)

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

    def test_refresh_bawaan_5_detik(self):
        r = self.client.get(reverse('dm_dc_dashboard'))
        self.assertContains(r, 'const INTERVAL_MS = 5 * 1000;')
        self.assertContains(r, 'visibilitychange')

    @override_settings(DCMON_REFRESH_DETIK=1)
    def test_refresh_ada_batas_bawah(self):
        self.assertEqual(dcmon.refresh_detik(), dcmon.REFRESH_DETIK_MIN)
        r = self.client.get(reverse('dm_dc_dashboard'))
        self.assertContains(r, f'const INTERVAL_MS = {dcmon.REFRESH_DETIK_MIN} * 1000;')

    def test_api_memakai_cache_singkat(self):
        # Banyak tab yang memoll bersamaan tidak boleh masing-masing membaca MSSQL.
        palsu = {'ok': True, 'sumber': 'uji', 'baris': []}
        with patch('device_mon.dcmon.baca_dcmon', return_value=palsu) as baca:
            for _ in range(3):
                r = self.client.get(reverse('dm_api_dcmon'))
                self.assertEqual(r.json()['sumber'], 'uji')
        self.assertEqual(baca.call_count, 1)


# Bentuk isi sys_dcmon yang sebenarnya (contoh dari pengguna, Des 2026):
# <id>, <nama titik GI_RECTIFn_VDC/IDCk>, <nilai>. VDC1 = baterai, VDC2 = beban.
CONTOH = [
    (2, 'SGMSA5_RECTIF1_IDC1 ', -1.60), (5, 'SGMSA5_RECTIF1_VDC1 ', 54.44),
    (6, 'SGMSA5_RECTIF1_VDC2 ', 45.39), (7, 'SGMSA5_RECTIF1_VDC3 ', 0.00),
    (14, 'TELLO5_RECTIF2_IDC3 ', 0.00), (17, 'TELLO5_RECTIF2_VDC1 ', 0.00),
    (18, 'TELLO5_RECTIF2_VDC2 ', 0.00), (22, 'TELLO5_RECTIF1_VDC1 ', 53.77),
    (21, 'TELLO5_RECTIF1_VDC2 ', 47.27), (23, 'TELLO5_RECTIF1_IDC1 ', 0.40),
    (41, 'MLILI5_RECTIF1_VDC1 ', 56.00), (43, 'MLILI5_RECTIF1_VDC3 ', 403.10),
    (61, 'PWATU4_RECTIF1_VDC1 ', 48.50), (62, 'PWATU4_RECTIF1_VDC2 ', 47.94),
    (90, 'TITIK_LAIN', 1.0),
]


class RectifierTest(TestCase):
    def setUp(self):
        AmbangDcmon._cache = None
    def _kelompok(self, baris=CONTOH):
        return dcmon.kelompokkan_rectifier(['ID', 'POINT', 'VALUE'], [list(r) for r in baris])

    def _cari(self, hasil, gi, rect):
        return next(x for x in hasil['rectifier'] if x['gi'] == gi and x['rectifier'] == rect)

    def test_kolom_titik_dan_nilai_ditemukan(self):
        h = self._kelompok()
        self.assertTrue(h['aktif'])
        self.assertEqual((h['kolom_titik'], h['kolom_nilai']), ('POINT', 'VALUE'))
        self.assertEqual(h['lain'], 1)

    def test_kolom_nilai_tanpa_nama_value_pakai_numerik_paling_kanan(self):
        h = dcmon.kelompokkan_rectifier(['NO', 'NAMA', 'X'], [list(r) for r in CONTOH])
        self.assertEqual(h['kolom_nilai'], 'X')

    def test_kelompok_per_gi_dan_rectifier(self):
        h = self._kelompok()
        kunci = [(x['gi'], x['rectifier']) for x in h['rectifier']]
        self.assertEqual(kunci, sorted(kunci))
        self.assertIn(('TELLO5', 'RECTIF1'), kunci)
        self.assertIn(('TELLO5', 'RECTIF2'), kunci)
        sgmsa = self._cari(h, 'SGMSA5', 'RECTIF1')
        self.assertAlmostEqual(sgmsa['nilai']['VDC1'], 54.44)
        self.assertAlmostEqual(sgmsa['nilai']['IDC1'], -1.60)

    def test_label_baterai_dan_beban(self):
        label = {b['kode']: b['label'] for b in self._kelompok()['besaran']}
        self.assertEqual(label['VDC1'], 'V Baterai')
        self.assertEqual(label['VDC2'], 'V Beban')
        self.assertEqual(label['IDC1'], 'IDC1')   # belum dikonfirmasi — tetap netral

    def test_status(self):
        h = self._kelompok()
        self.assertEqual(self._cari(h, 'TELLO5', 'RECTIF2')['kelas'], 'gangguan')   # semua 0
        self.assertEqual(self._cari(h, 'TELLO5', 'RECTIF1')['kelas'], 'normal')
        self.assertEqual(self._cari(h, 'PWATU4', 'RECTIF1')['kelas'], 'warning')    # 48,5 V
        # VDC3 aneh (403 V) tidak ikut menentukan status — artinya belum diketahui.
        self.assertEqual(self._cari(h, 'MLILI5', 'RECTIF1')['kelas'], 'normal')

    def test_ambang_bisa_diatur_dari_admin(self):
        a = AmbangDcmon.objects.get(besaran='VDC1')
        a.aman_min = 48
        a.save()                         # save() mengosongkan cache per proses
        self.assertEqual(self._cari(self._kelompok(), 'PWATU4', 'RECTIF1')['kelas'], 'normal')

    def test_warna_gauge_per_besaran(self):
        x = self._cari(self._kelompok(), 'PWATU4', 'RECTIF1')
        self.assertEqual(x['kelas_besaran']['VDC1'], 'warning')
        self.assertIsNone(x['kelas_besaran']['VDC2'])        # V Beban belum ber-ambang

    def test_tabel_tanpa_pola_tidak_aktif(self):
        h = dcmon.kelompokkan_rectifier(['GI', 'V'], [['GI A', 1.0]])
        self.assertFalse(h['aktif'])

    @override_settings(DCMON_SOURCE='mssql', MSSQL_HOST='x')
    def test_baca_dcmon_ringkasan_per_rectifier(self):
        with patch.object(dcmon, '_baca_mssql',
                          return_value=(['ID', 'POINT', 'VALUE'], [list(r) for r in CONTOH])):
            h = dcmon.baca_dcmon()
        self.assertTrue(h['rect']['aktif'])
        r = h['ringkasan']
        self.assertEqual(r['total'], len(h['rect']['rectifier']))
        self.assertEqual(r['jumlah_gi'], 4)
        self.assertEqual(r['gangguan'], 1)
        self.assertEqual(r['warning'], 1)


# ── Riwayat: cron collect_dcmon → SnapDcmon → grafik ───────────────────
from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from device_mon.models import SnapDcmon

KOLOM_CONTOH = ['ID', 'POINT', 'VALUE']


def _mentah(info=None):
    if info is not None:
        info.update({'sumber': 'Historian MSSQL', 'tabel': 'dbo.SYS_DCMON'})
    return KOLOM_CONTOH, [list(r) for r in CONTOH]


class RiwayatSimpanTest(TestCase):
    def test_titik_dan_nilai_dinormalkan(self):
        pasangan = dict(dcmon.titik_dan_nilai(*_mentah()))
        self.assertEqual(pasangan['TELLO5_RECTIF1_VDC1'], 53.77)
        self.assertIn('TITIK_LAIN', pasangan)            # tak berpola tetap disimpan
        self.assertEqual(dcmon.urai_titik('TELLO5_RECTIF1_VDC1'), ('TELLO5', 'RECTIF1', 'VDC1'))
        self.assertEqual(dcmon.urai_titik('TITIK_LAIN'), ('', '', ''))

    def test_tabel_tanpa_pola_melempar(self):
        with self.assertRaises(LookupError):
            dcmon.titik_dan_nilai(['A', 'B'], [['x', 1]])

    def test_satu_menit_tidak_digandakan(self):
        w = timezone.now()
        pasangan = dcmon.titik_dan_nilai(*_mentah())
        dcmon.simpan_riwayat(pasangan, w)
        dcmon.simpan_riwayat(pasangan, w.replace(second=59) if w.second < 59 else w)
        self.assertEqual(SnapDcmon.objects.count(), len(CONTOH))
        s = SnapDcmon.objects.get(titik='SGMSA5_RECTIF1_VDC2')
        self.assertEqual((s.gi, s.rectifier, s.besaran, s.nilai), ('SGMSA5', 'RECTIF1', 'VDC2', 45.39))
        self.assertEqual(s.waktu.second, 0)

    @patch('device_mon.dcmon.baca_mentah', side_effect=_mentah)
    def test_command_menyimpan(self, _):
        out = StringIO()
        call_command('collect_dcmon', stdout=out)
        self.assertEqual(SnapDcmon.objects.count(), len(CONTOH))
        self.assertIn('Historian MSSQL', out.getvalue())

    @patch('device_mon.dcmon.baca_mentah', side_effect=_mentah)
    def test_dry_run_tidak_menulis(self, _):
        call_command('collect_dcmon', '--dry-run', stdout=StringIO())
        self.assertEqual(SnapDcmon.objects.count(), 0)

    @patch('device_mon.dcmon.baca_mentah', side_effect=ConnectionError('MSSQL mati'))
    def test_sumber_mati_tidak_menulis_nol(self, _):
        err = StringIO()
        call_command('collect_dcmon', stdout=StringIO(), stderr=err)
        self.assertEqual(SnapDcmon.objects.count(), 0)
        self.assertIn('MSSQL mati', err.getvalue())

    @override_settings(DCMON_RETENSI_HARI=10)
    def test_riwayat_lama_dihapus(self):
        sekarang = timezone.now()
        dcmon.simpan_riwayat([('TELLO5_RECTIF1_VDC1', 53.0)], sekarang - datetime.timedelta(days=11))
        dcmon.simpan_riwayat([('TELLO5_RECTIF1_VDC1', 54.0)], sekarang - datetime.timedelta(days=9))
        self.assertEqual(dcmon.hapus_riwayat_lama(sekarang), 1)
        self.assertEqual(SnapDcmon.objects.get().nilai, 54.0)


class RiwayatGrafikTest(TestCase):
    def setUp(self):
        self.sekarang = timezone.now().replace(second=0, microsecond=0)
        for m in range(1, 61):
            if 20 <= m < 30:       # 10 menit tanpa rekaman
                continue
            w = self.sekarang - datetime.timedelta(minutes=m)
            dcmon.simpan_riwayat([('TELLO5_RECTIF1_VDC1', 50.0 + m / 100),
                                  ('TELLO5_RECTIF1_IDC1', 1.0),
                                  ('TELLO5_RECTIF2_VDC1', 99.0)], w)

    def test_deret_per_besaran_dan_celah_putus(self):
        d = dcmon.riwayat_rectifier('tello5', 'rectif1', 1, self.sekarang)
        self.assertEqual([b['kode'] for b in d['besaran']], ['VDC1', 'IDC1'])
        self.assertEqual(d['besaran'][0]['label'], 'V Baterai')
        self.assertEqual(d['ember_menit'], 1)
        vdc1 = d['seri']['VDC1']
        nilai = [t[1] for t in vdc1]
        self.assertEqual(nilai.count(None), 1)          # celah 10 menit → satu pemutus
        self.assertEqual(len([v for v in nilai if v is not None]), 50)
        self.assertNotIn(99.0, nilai)                    # rectifier lain tidak tercampur
        self.assertEqual(vdc1, sorted(vdc1, key=lambda t: t[0]))

    def test_rentang_panjang_dirata_rata(self):
        d = dcmon.riwayat_rectifier('TELLO5', 'RECTIF1', 168, self.sekarang)
        self.assertEqual(d['ember_menit'], 14)
        self.assertLessEqual(len(d['seri']['VDC1']), 720)

    def test_api(self):
        u = User.objects.create_superuser('admin', 'a@a.id', 'pw-uji-123')
        u.profile.force_password_change = False
        u.profile.save(update_fields=['force_password_change'])
        self.client.force_login(u)
        url = reverse('dm_api_dcmon_riwayat')
        r = self.client.get(url, {'gi': 'TELLO5', 'rectifier': 'RECTIF1', 'jam': 6})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['ok'])
        self.assertIn('VDC1', r.json()['seri'])
        self.assertEqual(self.client.get(url, {'gi': "x';--", 'rectifier': 'RECTIF1'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'gi': 'TELLO5', 'rectifier': 'RECTIF1', 'jam': 999}).status_code, 400)
        self.assertEqual(self.client.get(url, {'gi': 'TELLO5', 'rectifier': 'RECTIF1', 'jam': 'x'}).status_code, 400)
        page = self.client.get(reverse('dm_dc_dashboard'))
        self.assertContains(page, url)
        self.client.logout()
        self.assertEqual(self.client.get(url, {'gi': 'TELLO5', 'rectifier': 'RECTIF1'}).status_code, 302)



# ── Ambang batas dari site admin (AmbangDcmon) ─────────────────────────
from django.core.exceptions import ValidationError


class AmbangDcmonTest(TestCase):
    def setUp(self):
        AmbangDcmon._cache = None

    def test_isi_awal_dari_migrasi(self):
        a = AmbangDcmon.objects.get(besaran='VDC1')
        self.assertEqual((a.label, a.batas_min, a.aman_min, a.aman_maks, a.batas_maks),
                         ('V Baterai', 46.0, 50.0, 58.0, 60.0))
        b = AmbangDcmon.objects.get(besaran='VDC2')
        self.assertFalse(b.punya_ambang)
        self.assertTrue(b.tampil_gauge)

    def test_zona_status(self):
        a = AmbangDcmon(besaran='VDC1', batas_min=46, aman_min=50, aman_maks=58, batas_maks=60)
        self.assertEqual(a.status_nilai(53)[0], 'normal')
        self.assertEqual(a.status_nilai(49)[0], 'warning')
        self.assertEqual(a.status_nilai(59)[0], 'warning')
        self.assertEqual(a.status_nilai(60)[0], 'gangguan')      # mencapai batas maks = merah
        self.assertEqual(a.status_nilai(45)[0], 'gangguan')
        self.assertEqual(a.status_nilai(None)[0], 'unknown')
        self.assertIsNone(AmbangDcmon(besaran='IDC1').status_nilai(5)[0])

    def test_sisi_kosong_tidak_dibatasi(self):
        a = AmbangDcmon(besaran='IDC1', batas_maks=10)
        self.assertEqual(a.status_nilai(-50)[0], 'normal')
        self.assertEqual(a.status_nilai(10)[0], 'gangguan')

    def test_gauge_arus_hijau_polos(self):
        a = AmbangDcmon.objects.create(besaran='idc2', batas_maks=10)
        self.assertTrue(a.gauge_polos)                 # arus baru langsung polos
        self.assertTrue(a.sebagai_dict()['polos'])
        self.assertFalse(AmbangDcmon.objects.get(besaran='VDC1').sebagai_dict()['polos'])
        a.gauge_polos = False                          # tetap bisa dilepas dari admin
        a.save()
        a.refresh_from_db()
        self.assertFalse(a.gauge_polos)
        self.assertTrue(dcmon.info_besaran('IDC3', {})['polos'])
        # Status tetap dari ambang walau gaugenya polos.
        self.assertEqual(a.status_nilai(12)[0], 'gangguan')

    def test_validasi_urutan(self):
        with self.assertRaises(ValidationError):
            AmbangDcmon(besaran='X', aman_min=55, aman_maks=50).clean()
        with self.assertRaises(ValidationError):
            AmbangDcmon(besaran='X', skala_min=10, skala_maks=5).clean()
        AmbangDcmon(besaran='X', batas_min=1, aman_maks=5).clean()     # celah boleh

    def test_besaran_dinormalkan_dan_dipakai(self):
        AmbangDcmon.objects.create(besaran=' idc1 ', label='Arus Beban', batas_maks=0.3)
        h = dcmon.kelompokkan_rectifier(KOLOM_CONTOH, [list(r) for r in CONTOH])
        info = {b['kode']: b for b in h['besaran']}
        self.assertEqual(info['IDC1']['label'], 'Arus Beban')
        self.assertEqual(info['IDC1']['satuan'], 'A')
        # IDC1 TELLO5 RECTIF1 = 0,40 A ≥ 0,3 → rectifier jadi gangguan.
        x = next(r for r in h['rectifier'] if (r['gi'], r['rectifier']) == ('TELLO5', 'RECTIF1'))
        self.assertEqual(x['kelas'], 'gangguan')
        self.assertIn('Arus Beban', x['alasan'])

    def test_riwayat_membawa_ambang(self):
        dcmon.simpan_riwayat([('TELLO5_RECTIF1_VDC1', 53.0)],
                             timezone.now() - datetime.timedelta(minutes=5))
        d = dcmon.riwayat_rectifier('TELLO5', 'RECTIF1', 1, timezone.now())
        self.assertEqual(d['besaran'][0]['batas_maks'], 60.0)

    def test_halaman_admin(self):
        u = User.objects.create_superuser('admin', 'a@a.id', 'pw-uji-123')
        u.profile.force_password_change = False
        u.profile.save(update_fields=['force_password_change'])
        self.client.force_login(u)
        r = self.client.get(reverse('admin:device_mon_ambangdcmon_changelist'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'VDC1')
        r = self.client.get(reverse('dm_dc_dashboard'))
        self.assertContains(r, 'modal-grafik')
        self.assertNotContains(r, 'id="sec-grafik"')
