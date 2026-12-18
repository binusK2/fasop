"""Lead Measure — populasi, realisasi (pemeliharaan + form offline), target, dan halaman."""
from datetime import date, datetime

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from auditlog.models import AuditLog
from devices import tests_management
from devices.models import ULTG, Device, DeviceType, SiteLocation
from devices.tests_management import _user
from fasop.hashids_helper import encode
from maintenance.models import FormOffline, Maintenance
from notifikasi.models import Notifikasi

from . import progress, prosis, umum
from . import telekomunikasi as tel
from .models import MonitoringBaterai, ScanKit, TargetLeadMeasure

TAHUN = 2026
HARI_INI = date(2026, 6, 15)


def _waktu(y, m, d, jam=10, menit=0):
    return timezone.make_aware(datetime(y, m, d, jam, menit), timezone.get_current_timezone())


def hitung(modul, tahun=TAHUN, ultg=None):
    return progress.hitung_bidang(modul, tahun, ultg, hari_ini=HARI_INI)


def lm(modul, kode, **kw):
    return next(x for x in hitung(modul, **kw)['lm'] if x['kode'] == kode)


class _Data(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catu = DeviceType.objects.create(name='Catu Daya')
        cls.radio = DeviceType.objects.create(name='Radio')
        cls.voip = DeviceType.objects.create(name='VoIP')
        cls.dcmon = DeviceType.objects.create(name='DC-MON')
        cls.rele = DeviceType.objects.create(name='RELE DEFENSE SCHEME')
        cls.ufls = DeviceType.objects.create(name='UFLS')
        cls.mt = DeviceType.objects.create(name='MASTER TRIP')
        cls.dfr = DeviceType.objects.create(name='DFR')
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

    @staticmethod
    def scan(lokasi, tanggal, jumlah=1, **kw):
        kw.setdefault('pelaksana', 'Tim Prosis')
        return ScanKit.objects.create(lokasi=lokasi, tanggal=tanggal, jumlah=jumlah, **kw)

    @staticmethod
    def fo(device, waktu, status=FormOffline.STATUS_MENUNGGU, **kw):
        # Nama berkas saja — tidak ada berkas yang ditulis ke media.
        return FormOffline.objects.create(device=device, tanggal=waktu, status=status,
                                          berkas='form_offline/uji.pdf', **kw)


class PopulasiTest(_Data):
    def test_adalah_gi(self):
        for nama in ('GI TELLO 150', 'GIS BONTOALA', 'gi  maros', 'GITET WOTU'):
            self.assertTrue(umum.adalah_gi(nama), nama)
        for nama in ('PLTD SUPPA', 'PB LUWUK', 'UP2B', 'GH BARUTA', 'GUDANG UP2B', 'GIANT', ''):
            self.assertFalse(umum.adalah_gi(nama), nama)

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

    def test_populasi_rele_tanpa_ads_dan_tidak_dibatasi_gi(self):
        ols = self.alat('OLS GI TELLO', self.rele, 'GI TELLO 150')
        pltu = self.alat('UFR ISLAND PLTU', self.rele, 'PLTU PUNAGAYA')
        ufls = self.alat('UFLS TELLO', self.ufls, 'GI TELLO 150')
        mt = self.alat('MT TELLO', self.mt, 'GI TELLO 150')
        self.alat('ADS #1 GI TELLO', self.rele, 'GI TELLO 150')   # dicatat terpisah di monitoring LM
        self.alat('ads #2 gi maros', self.rele, 'GI MAROS')
        self.alat('UFLS MATI', self.ufls, 'GI TELLO 150', status_operasi='tidak_operasi')
        self.alat('DFR TELLO', self.dfr, 'GI TELLO 150')
        self.assertEqual({d.pk for d in prosis.perangkat_rele()}, {ols.pk, pltu.pk, ufls.pk, mt.pk})

    def test_populasi_dfr_pmu(self):
        dfr = self.alat('DFR TELLO', self.dfr, 'GI TELLO 150')
        self.assertEqual([d.pk for d in prosis.perangkat_dfr_pmu()], [dfr.pk])
        # PMU belum punya jenis di Peralatan; begitu didaftarkan, langsung ikut.
        pmu = self.alat('PMU MAROS', DeviceType.objects.create(name='PMU'), 'GI MAROS')
        self.assertEqual({d.pk for d in prosis.perangkat_dfr_pmu()}, {dfr.pk, pmu.pk})


class RealisasiTest(_Data):
    def test_realisasi_jumlah_pekerjaan_dan_cakupan(self):
        dua = self.alat('RECT TELLO', self.catu, 'GI TELLO 150')
        lalu = self.alat('RECT MAROS', self.catu, 'GI MAROS')
        korektif = self.alat('RECT BONE', self.catu, 'GI BONE')
        hapus = self.alat('RECT BONE 2', self.catu, 'GI BONE')
        self.pm(dua, _waktu(2026, 3, 2), status='Done')
        self.pm(dua, _waktu(2026, 9, 2), status='Done')
        self.pm(lalu, _waktu(2025, 12, 20))
        self.pm(korektif, _waktu(2026, 2, 1), jenis='Corrective')
        self.pm(hapus, _waktu(2026, 2, 1), is_deleted=True)

        x = lm(tel, 'tel1')
        # Dua pekerjaan pada satu rectifier terhitung dua (cara hitung monitoring LM).
        self.assertEqual((x['target'], x['realisasi'], x['sisa'], x['persen']), (4, 2, 2, 50.0))
        self.assertEqual((x['cakupan'], x['populasi'], x['cakupan_persen']), (1, 4, 25.0))
        status = {b['device'].pk: b['jumlah'] for b in x['baris']}
        self.assertEqual(status, {dua.pk: 2, lalu.pk: 0, korektif.pk: 0, hapus.pk: 0})

    def test_batas_tahun_waktu_lokal(self):
        """1 Jan 00.30 WITA = 31 Des UTC — tetap tahun baru, karena batasnya waktu lokal."""
        r = self.alat('RECT', self.catu, 'GI TELLO 150')
        self.pm(r, _waktu(2026, 1, 1, 0, 30))
        self.assertEqual(lm(tel, 'tel1', tahun=2026)['realisasi'], 1)
        self.assertEqual(lm(tel, 'tel1', tahun=2025)['realisasi'], 0)

    def test_status_ttd(self):
        r = self.alat('RECT', self.catu, 'GI TELLO 150')
        self.pm(r, _waktu(2026, 2, 1), status='Done')
        self.pm(r, _waktu(2026, 4, 1), status='Open')
        x = lm(tel, 'tel1')
        self.assertEqual((x['realisasi'], x['sudah_ttd'], x['belum_ttd']), (2, 1, 1))
        b = x['baris'][0]
        self.assertEqual((b['jumlah_ttd'], b['jumlah_belum_ttd']), (1, 1))
        self.assertEqual([c['ttd'] for c in b['catatan']], [True, False])

    def test_lm3_per_jenis(self):
        radio = self.alat('RADIO', self.radio, 'GI TELLO 150')
        self.alat('VOIP 1', self.voip, 'GI TELLO 150')
        voip2 = self.alat('VOIP 2', self.voip, 'GI MAROS')
        self.pm(radio, _waktu(2026, 5, 1))
        self.pm(voip2, _waktu(2026, 1, 9))
        self.pm(voip2, _waktu(2026, 4, 9))
        x = lm(tel, 'tel3')
        self.assertEqual((x['target'], x['realisasi'], x['cakupan']), (3, 3, 2))
        self.assertEqual([(j['label'], j['realisasi'], j['cakupan'], j['populasi']) for j in x['rincian_jenis']],
                         [('Radio', 1, 1, 1), ('VoIP', 2, 1, 2)])
        b = next(b for b in x['baris'] if b['device'].pk == voip2.pk)
        self.assertEqual(timezone.localtime(b['terakhir']['tanggal']).date(), date(2026, 4, 9))

    def test_kumulatif_per_bulan(self):
        a = self.alat('RECT A', self.catu, 'GI TELLO 150')
        b = self.alat('RECT B', self.catu, 'GI MAROS')
        self.alat('RECT C', self.catu, 'GI BONE')
        self.alat('RECT D', self.catu, 'GI BONE')
        self.pm(a, _waktu(2026, 2, 10))
        self.pm(a, _waktu(2026, 4, 10))
        self.pm(b, _waktu(2026, 5, 31, 23, 50))
        kum = lm(tel, 'tel1')['kumulatif']
        self.assertEqual(kum[:6], [0.0, 25.0, 25.0, 50.0, 75.0, 75.0])
        self.assertEqual(kum[6:], [None] * 6)  # bulan yang belum datang tidak digambar

    def test_saring_ultg_dan_ringkasan(self):
        a = self.alat('RECT TELLO', self.catu, 'GI TELLO 150')
        self.alat('RECT MAROS', self.catu, 'GI MAROS')
        self.alat('RECT BONE', self.catu, 'GI BONE')
        self.pm(a, _waktu(2026, 2, 10))
        data = hitung(tel, ultg=self.ultg_mks)
        self.assertEqual((data['lm'][0]['target'], data['lm'][0]['realisasi']), (1, 1))
        ringkas = {u['nama']: u['lm'][0] for u in data['per_ultg']}
        self.assertEqual(list(ringkas), ['ULTG MAROS', 'ULTG PANAKUKKANG', umum.TANPA_ULTG])
        self.assertEqual(ringkas['ULTG PANAKUKKANG']['cakupan_persen'], 100.0)
        self.assertEqual(ringkas['ULTG MAROS']['cakupan_persen'], 0.0)
        self.assertEqual(ringkas[umum.TANPA_ULTG]['populasi'], 1)

    def test_lokasi_dicocokkan_tanpa_beda_huruf(self):
        self.alat('RECT', self.catu, 'gi  tello 150')
        data = hitung(tel)
        self.assertEqual(data['lm'][0]['baris'][0]['ultg_nama'], 'ULTG PANAKUKKANG')
        self.assertEqual(data['lm'][1]['baris'][0]['site'], self.tello)

    def test_prosis_dihitung_dari_pemeliharaan(self):
        ols = self.alat('OLS GI TELLO', self.rele, 'GI TELLO 150')
        mt = self.alat('MT TELLO', self.mt, 'GI TELLO 150')
        ads = self.alat('ADS #1 GI TELLO', self.rele, 'GI TELLO 150')
        dfr = self.alat('DFR TELLO', self.dfr, 'GI TELLO 150')
        self.pm(ols, _waktu(2026, 1, 9), status='Done')
        self.pm(mt, _waktu(2026, 3, 9))
        self.pm(ads, _waktu(2026, 3, 9))  # tidak ikut LM 1
        self.pm(dfr, _waktu(2026, 4, 9))
        data = {x['kode']: x for x in hitung(prosis)['lm']}
        self.assertEqual((data['pro1']['realisasi'], data['pro1']['populasi']), (2, 2))
        self.assertEqual([(j['label'], j['realisasi']) for j in data['pro1']['rincian_jenis']],
                         [('Rele DS', 1), ('UFLS', 0), ('Master Trip', 1)])
        self.assertEqual(data['pro3']['realisasi'], 1)
        self.assertEqual((data['pro2']['realisasi'], data['pro2']['persen']), (0, None))

    def test_query_tidak_tumbuh_per_perangkat(self):
        for i in range(3):
            self.pm(self.alat(f'R{i}', self.catu, 'GI TELLO 150'), _waktu(2026, 3, 1))
        self.pm(self.alat('V', self.voip, 'GI TELLO 150'), _waktu(2026, 3, 1))
        self.fo(self.alat('D', self.dfr, 'GI TELLO 150'), _waktu(2026, 3, 1))
        # Setiap populasi harus sudah berisi: query `__in=[]` dilewati Django dan akan
        # membuat hitungan dasar terlalu kecil.
        self.pm(self.alat('F', self.ufls, 'GI TELLO 150'), _waktu(2026, 3, 1))
        with CaptureQueriesContext(connection) as satu:
            progress.hitung(TAHUN, hari_ini=HARI_INI)
        for i in range(12):
            self.pm(self.alat(f'S{i}', self.voip, 'GI MAROS'), _waktu(2026, 3, 1))
            self.pm(self.alat(f'T{i}', self.catu, 'GI BONE'), _waktu(2026, 3, 1))
            self.fo(self.alat(f'U{i}', self.ufls, 'GI BONE'), _waktu(2026, 3, 1))
        with self.assertNumQueries(len(satu.captured_queries)):
            progress.hitung(TAHUN, hari_ini=HARI_INI)


class FormOfflineTest(_Data):
    def setUp(self):
        self.alat_ = self.alat('UFLS TELLO', self.ufls, 'GI TELLO 150')

    def test_menunggu_validasi_terhitung_belum_ttd(self):
        self.fo(self.alat_, _waktu(2026, 2, 3))
        x = lm(prosis, 'pro1')
        self.assertEqual((x['realisasi'], x['belum_ttd'], x['sudah_ttd'], x['dari_offline']), (1, 1, 0, 1))
        c = x['baris'][0]['catatan'][0]
        self.assertEqual((c['sumber'], c['ttd'], c['maintenance']), ('offline', False, None))

    def test_divalidasi_terhitung_sekali_sudah_ttd(self):
        """Validasi AM membuat Maintenance Done; form-nya tidak boleh terhitung lagi."""
        m = self.pm(self.alat_, _waktu(2026, 2, 3), status='Done')
        self.fo(self.alat_, _waktu(2026, 2, 3), status=FormOffline.STATUS_DIVALIDASI, maintenance=m)
        x = lm(prosis, 'pro1')
        self.assertEqual((x['realisasi'], x['sudah_ttd'], x['dari_offline']), (1, 1, 1))
        c = x['baris'][0]['catatan'][0]
        self.assertEqual((c['sumber'], c['ttd'], c['maintenance']), ('offline', True, m))

    def test_ditolak_dan_tahun_lain_tidak_dihitung(self):
        self.fo(self.alat_, _waktu(2026, 2, 3), status=FormOffline.STATUS_DITOLAK)
        self.fo(self.alat_, _waktu(2025, 11, 3))
        self.assertEqual(lm(prosis, 'pro1')['realisasi'], 0)

    def test_urut_tanggal_gabungan(self):
        self.fo(self.alat_, _waktu(2026, 5, 3))
        self.pm(self.alat_, _waktu(2026, 1, 3), status='Done')
        b = lm(prosis, 'pro1')['baris'][0]
        self.assertEqual([c['sumber'] for c in b['catatan']], ['fasop', 'offline'])
        self.assertEqual(b['terakhir']['sumber'], 'offline')


class TargetTest(_Data):
    def test_target_manual_dan_lebih_dari_100(self):
        r = self.alat('RECT', self.catu, 'GI TELLO 150')
        self.alat('RECT 2', self.catu, 'GI MAROS')
        for bulan in (1, 2, 3):
            self.pm(r, _waktu(2026, bulan, 5))
        TargetLeadMeasure.objects.create(kode='tel1', tahun=2026, target=2)
        x = lm(tel, 'tel1')
        self.assertEqual((x['target'], x['target_manual'], x['realisasi'], x['sisa']), (2, True, 3, 0))
        self.assertEqual((x['persen'], x['persen_bar']), (150.0, 100.0))
        self.assertEqual(x['populasi'], 2)
        # Target tahun lain tidak terpakai.
        self.assertEqual(lm(tel, 'tel1', tahun=2025)['target'], 2)  # populasi
        self.assertFalse(lm(tel, 'tel1', tahun=2025)['target_manual'])

    def test_target_manual_diabaikan_saat_saring_ultg(self):
        self.alat('RECT', self.catu, 'GI TELLO 150')
        TargetLeadMeasure.objects.create(kode='tel1', tahun=2026, target=50)
        x = lm(tel, 'tel1', ultg=self.ultg_mks)
        self.assertEqual((x['target'], x['target_manual']), (1, False))

    def test_scan_kit_tanpa_target_tidak_ikut_rata(self):
        ufls = self.alat('UFLS', self.ufls, 'GI TELLO 150')
        self.alat('DFR', self.dfr, 'GI TELLO 150')
        self.pm(ufls, _waktu(2026, 1, 5))
        self.pm(ufls, _waktu(2026, 2, 5))
        self.scan(self.tello, date(2026, 3, 1), jumlah=4)
        data = hitung(prosis)
        x = {l['kode']: l for l in data['lm']}
        # SCAN KIT tanpa populasi: tanpa target manual persennya kosong, BUKAN 4/4 = 100 %.
        self.assertEqual((x['pro2']['target'], x['pro2']['persen'], x['pro2']['realisasi']), (None, None, 4))
        # pro1 200 % dibatasi 100 untuk rata-rata, pro3 0 % → 50.
        self.assertEqual((x['pro1']['persen'], x['pro3']['persen']), (200.0, 0.0))
        self.assertEqual(data['rata'], 50.0)
        self.assertEqual(x['pro2']['kumulatif'], [None] * 12)

        TargetLeadMeasure.objects.create(kode='pro2', tahun=2026, target=16)
        data = hitung(prosis)
        x = {l['kode']: l for l in data['lm']}
        self.assertEqual((x['pro2']['target'], x['pro2']['persen'], x['pro2']['sisa']), (16, 25.0, 12))
        self.assertEqual(data['rata'], 41.7)  # (100 + 25 + 0) / 3

    def test_lm_tanpa_sumber_data(self):
        """LM yang barisnya None (belum punya sumber) tampil tanpa realisasi dan tidak ikut rata."""
        class Palsu:
            KODE, NAMA = 'tel', 'Palsu'
            LM = ({'kode': 'x1', 'nomor': 1, 'singkat': 'X', 'warna': '#000', 'jenis_data': 'tanpa_data'},)

            @staticmethod
            def baris_semua(tahun, ultg_peta):
                return {'x1': None}

        data = progress.hitung_bidang(Palsu, TAHUN, hari_ini=HARI_INI, targets={'x1': 7})
        x = data['lm'][0]
        self.assertTrue(x['tanpa_data'])
        self.assertEqual((x['target'], x['realisasi'], x['persen']), (7, None, None))
        self.assertIsNone(data['rata'])


class RekapBulanTest(_Data):
    def test_bulan_semester_dan_capai(self):
        r = self.alat('RECT', self.catu, 'GI TELLO 150')
        for bulan, n in ((1, 2), (3, 1), (5, 1)):
            for i in range(n):
                self.pm(r, _waktu(2026, bulan, 5 + i))
        TargetLeadMeasure.objects.create(kode='tel1', tahun=2026, target=12)
        rekap = lm(tel, 'tel1')['rekap']
        self.assertEqual([c['n'] for c in rekap['bulan']], [2, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0, 0])
        self.assertEqual([c['capai'] for c in rekap['bulan'][:6]], [True, False, True, False, True, False])
        self.assertTrue(all(c['masa_depan'] for c in rekap['bulan'][6:]))
        self.assertEqual((rekap['target_bulan'], rekap['target_smt']), (1.0, 6.0))
        self.assertEqual((rekap['smt1']['n'], rekap['smt1']['capai']), (4, False))
        self.assertTrue(rekap['smt2']['masa_depan'])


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

        x = lm(tel, 'tel2')
        # BONE tidak ditargetkan; MAROS terpasang SETELAH 2026 → belum.
        self.assertEqual((x['target'], x['realisasi'], x['cakupan'], x['tidak_target']), (2, 1, 1, 1))
        baris = {b['lokasi']: b for b in x['baris']}
        self.assertEqual(list(baris), ['GI BONE', 'GI MAROS', 'GI TELLO 150'])
        self.assertEqual(baris['GI TELLO 150']['jumlah_rectifier'], 2)
        self.assertTrue(baris['GI TELLO 150']['ada_dcmon'])
        self.assertFalse(baris['GI MAROS']['ada_dcmon'])
        # Terpasang sebelum tahun itu terhitung sejak Januari, dan tercatat di kolom "sebelum".
        self.assertEqual(x['kumulatif'][0], 50.0)
        self.assertEqual(x['rekap']['sebelum'], 1)

    def test_gi_tanpa_isian_belum(self):
        self.alat('RECT', self.catu, 'GI MAROS')
        b = lm(tel, 'tel2')['baris'][0]
        self.assertEqual((b['status'], b['selesai'], b['catatan']), ('belum', False, None))


class HalamanTest(_Data):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.teknisi = _user('teknisi', 'technician')
        cls.viewer = _user('pengamat', 'viewer')
        cls.mgmt = _user('direksi', 'management')
        cls.rect = cls.alat('RECT TELLO', cls.catu, 'GI TELLO 150')
        cls.ufls_ = cls.alat('UFLS TELLO', cls.ufls, 'GI TELLO 150')
        cls.scan_ = cls.scan(cls.tello, date(2026, 2, 3), jumlah=2, ketidaksesuaian='Setting UFR beda')

    def url_ubah(self, site):
        return reverse('lead_tel_baterai_ubah', args=[site.pk])

    def test_dashboard_dan_sidebar(self):
        self.pm(self.ufls_, _waktu(2026, 2, 3), status='Done')
        self.client.force_login(self.viewer)
        r = self.client.get(reverse('lead_dashboard'), {'tahun': TAHUN})
        self.assertEqual(r.status_code, 200)
        isi = r.content.decode()
        self.assertIn('Dashboard Lead Measure 2026', isi)
        self.assertIn('LM Telekomunikasi', isi)
        self.assertIn('SO DSMT', isi)
        self.assertIn('target belum diisi', isi)  # LM Prosis 2 tanpa target manual
        self.assertIn('1 dengan ketidaksesuaian', isi)
        for nama in ('lead_dashboard', 'lead_tel', 'lead_pro'):
            self.assertIn(f'href="{reverse(nama)}"', isi)
        self.assertIn('id="grafik-tel"', isi)
        self.assertIn('id="grafik-pro"', isi)
        self.assertNotIn(reverse('lead_target_ubah'), isi)  # viewer tidak mengatur target

    def test_halaman_data_hanya_rincian(self):
        self.client.force_login(self.viewer)
        for nama, tab, teks in (('lead_tel', 'tel1', 'RECT TELLO'), ('lead_pro', 'pro1', 'UFLS TELLO'),
                                ('lead_pro', 'pro2', 'Setting UFR beda')):
            with self.subTest(nama=nama, tab=tab):
                r = self.client.get(reverse(nama), {'tahun': TAHUN, 'tab': tab})
                self.assertEqual(r.status_code, 200)
                isi = r.content.decode()
                self.assertIn(teks, isi)
                self.assertNotIn('<canvas', isi)  # grafik hanya di dashboard

    def test_lencana_ttd_dan_form_offline(self):
        m = self.pm(self.ufls_, _waktu(2026, 2, 3), status='Done')
        self.fo(self.ufls_, _waktu(2026, 4, 3))
        self.client.force_login(self.viewer)
        isi = self.client.get(reverse('lead_pro'), {'tahun': TAHUN}).content.decode()
        self.assertIn(reverse('maintenance_view', args=[m.pk]), isi)
        self.assertIn('menunggu validasi AM', isi)
        self.assertIn('1 belum TTD', isi)

    def test_tab_baterai_tombol_ubah_untuk_teknisi(self):
        self.client.force_login(self.teknisi)
        isi = self.client.get(reverse('lead_tel'), {'tab': 'tel2'}).content.decode()
        self.assertIn(self.url_ubah(self.tello), isi)
        self.assertNotIn(f'/{self.tello.pk}/ubah/', isi)  # hashid, bukan pk
        isi = self.client.get(reverse('lead_dashboard')).content.decode()
        self.assertIn(reverse('lead_target_ubah'), isi)

    def test_management_tanpa_tautan_ubah(self):
        """Pemeriksaan yang sama dengan tes role Management, untuk semua tab (tes itu hanya
        membuka tab bawaan dari sidebar)."""
        self.client.force_login(self.mgmt)
        uji = tests_management.TampilanManagementTest(methodName='test_halaman_menu_tanpa_aksi_tulis')
        uji.client = self.client
        halaman = [reverse('lead_dashboard')]
        halaman += [f"{reverse('lead_tel')}?tab={t}" for t in ('tel1', 'tel2', 'tel3')]
        halaman += [f"{reverse('lead_pro')}?tab={t}" for t in ('pro1', 'pro2', 'pro3')]
        for url in halaman:
            with self.subTest(url=url):
                uji._tanpa_aksi_tulis(url)
        self.assertEqual(self.client.get(self.url_ubah(self.tello)).status_code, 403)
        self.assertEqual(self.client.get(reverse('lead_target_ubah')).status_code, 403)

    def test_parameter_aneh_tidak_error(self):
        self.client.force_login(self.viewer)
        for nama in ('lead_dashboard', 'lead_tel', 'lead_pro'):
            for q in ({'tahun': 'abc'}, {'tahun': '1800'}, {'ultg': 'zzz'}, {'tab': 'x'}):
                self.assertEqual(self.client.get(reverse(nama), q).status_code, 200, (nama, q))
        r = self.client.get(reverse('lead_pro'), {'ultg': encode(self.ultg_mks.pk)})
        self.assertEqual(r.context['ultg_pilih'], self.ultg_mks)

    def test_simpan_baterai_dan_audit(self):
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
        self.assertEqual(lm(tel, 'tel2')['realisasi'], 1)

    def test_validasi_baterai(self):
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
        r = self.client.post(reverse('lead_target_ubah'), {'tahun': '2026', 'target_tel1': '5'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(MonitoringBaterai.objects.exists())
        self.assertFalse(TargetLeadMeasure.objects.exists())


class HalamanTargetTest(_Data):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.teknisi = _user('teknisi', 'technician')
        cls.alat('UFLS TELLO', cls.ufls, 'GI TELLO 150')

    def setUp(self):
        self.client.force_login(self.teknisi)
        self.url = reverse('lead_target_ubah')

    def test_form_memuat_semua_lm(self):
        r = self.client.get(self.url, {'tahun': 2026})
        self.assertEqual(r.status_code, 200)
        isi = r.content.decode()
        for modul, x in progress.semua_lm():
            self.assertIn(f'name="target_{x["kode"]}"', isi)

    def test_simpan_ubah_kosongkan_dan_audit(self):
        r = self.client.post(self.url, {'tahun': '2026', 'target_pro1': '180', 'ket_pro1': '90/semester',
                                        'target_pro2': '1.200'})
        self.assertRedirects(r, f"{reverse('lead_dashboard')}?tahun=2026", fetch_redirect_response=False)
        t = {x.kode: x for x in TargetLeadMeasure.objects.all()}
        self.assertEqual((t['pro1'].target, t['pro1'].keterangan, t['pro1'].updated_by), (180, '90/semester', self.teknisi))
        self.assertEqual(t['pro2'].target, 1200)
        self.assertEqual(set(t), {'pro1', 'pro2'})
        log = AuditLog.objects.get(app_label='lead_measure', model_name='TargetLeadMeasure')
        self.assertIn('Prosis LM 1 (SO DSMT): populasi → 180', log.detail)
        self.assertEqual(lm(prosis, 'pro1')['target'], 180)

        # Simpan ulang tanpa perubahan: tidak ada audit baru.
        self.client.post(self.url, {'tahun': '2026', 'target_pro1': '180', 'ket_pro1': '90/semester',
                                    'target_pro2': '1200'})
        self.assertEqual(AuditLog.objects.filter(model_name='TargetLeadMeasure').count(), 1)

        # Kosongkan → kembali ke populasi, barisnya dihapus.
        self.client.post(self.url, {'tahun': '2026', 'target_pro1': '', 'ket_pro1': '', 'target_pro2': '1200'})
        self.assertFalse(TargetLeadMeasure.objects.filter(kode='pro1').exists())
        self.assertFalse(lm(prosis, 'pro1')['target_manual'])

    def test_isian_salah_tidak_menyimpan_apa_pun(self):
        for nilai in ('0', '-3', 'abc', '2,5'):
            with self.subTest(nilai=nilai):
                r = self.client.post(self.url, {'tahun': '2026', 'target_tel1': '60', 'target_pro1': nilai})
                self.assertEqual(r.status_code, 200)
                self.assertIn('bilangan bulat minimal 1', r.content.decode())
                self.assertFalse(TargetLeadMeasure.objects.exists())


class ScanKitTest(_Data):
    """LM Prosis 2 — isian kegiatan SCAN KIT: hitungan, form, TTD AM, hapus."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.pltu = SiteLocation.objects.create(nama='PLTU PUNAGAYA')
        cls.teknisi = _user('teknisi', 'technician')
        cls.am = _user('asmen', 'asisten_manager')
        cls.am2 = _user('asmen2', 'asisten_manager')
        cls.viewer = _user('pengamat', 'viewer')

    def data(self):
        return {'tanggal': '2026-03-04', 'lokasi': self.pltu.pk, 'jumlah': '2', 'pelaksana': 'Tim  Prosis',
                'ketidaksesuaian': '', 'tindak_lanjut': '', 'tahun': '2026'}

    def test_hitungan(self):
        self.scan(self.pltu, date(2026, 1, 10), jumlah=2, ttd_am=self.am, ttd_am_nama='Asmen',
                  ttd_am_at=_waktu(2026, 1, 11))
        self.scan(self.pltu, date(2026, 3, 10), jumlah=3, ketidaksesuaian='Setting OF tidak sesuai')
        self.scan(self.tello, date(2026, 3, 20), jumlah=1)
        self.scan(self.tello, date(2026, 4, 1), jumlah=5, is_deleted=True)
        self.scan(self.tello, date(2025, 12, 31), jumlah=5)
        x = lm(prosis, 'pro2')
        self.assertEqual((x['realisasi'], x['kegiatan'], x['cakupan'], x['temuan']), (6, 3, 2, 1))
        self.assertEqual((x['sudah_ttd'], x['belum_ttd']), (2, 4))
        # Per bulan menjumlah UNIT, bukan kegiatan.
        self.assertEqual([c['n'] for c in x['rekap']['bulan'][:4]], [2, 0, 4, 0])
        TargetLeadMeasure.objects.create(kode='pro2', tahun=2026, target=12)
        x = lm(prosis, 'pro2')
        self.assertEqual((x['persen'], x['kumulatif'][:3]), (50.0, [16.7, 16.7, 50.0]))

    def test_saring_ultg(self):
        self.scan(self.pltu, date(2026, 1, 10), jumlah=2)
        self.scan(self.tello, date(2026, 1, 12), jumlah=1)
        x = lm(prosis, 'pro2', ultg=self.ultg_mks)
        self.assertEqual((x['realisasi'], [b['lokasi'] for b in x['baris']]), (1, ['GI TELLO 150']))
        per_ultg = {u['nama']: u['lm'][1] for u in hitung(prosis)['per_ultg']}
        self.assertEqual(per_ultg[umum.TANPA_ULTG]['realisasi'], 2)  # pembangkit belum masuk ULTG

    def test_pilihan_lokasi_pembangkit_di_atas(self):
        self.client.force_login(self.teknisi)
        r = self.client.get(reverse('lead_scan_baru'))
        self.assertEqual(r.status_code, 200)
        pilihan = r.context['form'].fields['lokasi'].choices
        self.assertEqual(pilihan[1][0], 'Pembangkit')
        self.assertEqual([n for _, n in pilihan[1][1]], ['PLTU PUNAGAYA'])
        self.assertIn('GI TELLO 150', [n for _, n in pilihan[2][1]])

    def test_tambah_audit_dan_notifikasi_am(self):
        self.client.force_login(self.teknisi)
        r = self.client.post(reverse('lead_scan_baru'), self.data())
        self.assertRedirects(r, f"{reverse('lead_pro')}?tahun=2026&tab=pro2", fetch_redirect_response=False)
        s = ScanKit.objects.get()
        self.assertEqual((s.jumlah, s.pelaksana, s.created_by, s.sudah_ttd), (2, 'Tim Prosis', self.teknisi, False))
        log = AuditLog.objects.get(app_label='lead_measure', model_name='ScanKit')
        self.assertEqual(log.action, AuditLog.CREATE)
        notif = Notifikasi.objects.filter(tipe='lead_ttd_am')
        self.assertEqual({n.user for n in notif}, {self.am, self.am2})
        self.assertIn('PLTU PUNAGAYA 04-03-2026', notif[0].judul)

    def test_validasi(self):
        self.client.force_login(self.teknisi)
        besok = timezone.localdate().replace(year=timezone.localdate().year + 1)
        for ubah, pesan in (({'tanggal': besok.isoformat()}, 'masa depan'), ({'jumlah': '0'}, ''),
                            ({'pelaksana': '  '}, 'Isi nama pelaksana'), ({'lokasi': ''}, 'Pilih lokasi')):
            with self.subTest(ubah=ubah):
                r = self.client.post(reverse('lead_scan_baru'), {**self.data(), **ubah})
                self.assertEqual(r.status_code, 200)
                self.assertIn(pesan, r.content.decode())
        self.assertFalse(ScanKit.objects.exists())

    def test_viewer_ditolak(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(reverse('lead_scan_baru'), self.data()).status_code, 403)
        s = self.scan(self.pltu, date(2026, 1, 10))
        self.assertEqual(self.client.post(reverse('lead_scan_hapus', args=[s.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('lead_scan_ttd', args=[s.pk])).status_code, 403)
        self.assertFalse(ScanKit.objects.get().is_deleted)

    def test_ubah(self):
        s = self.scan(self.pltu, date(2026, 1, 10), jumlah=1)
        self.client.force_login(self.teknisi)
        r = self.client.post(reverse('lead_scan_ubah', args=[s.pk]), {**self.data(), 'jumlah': '3'})
        self.assertEqual(r.status_code, 302)
        s.refresh_from_db()
        self.assertEqual((s.jumlah, s.tanggal, s.updated_by), (3, date(2026, 3, 4), self.teknisi))
        log = AuditLog.objects.get(model_name='ScanKit')
        self.assertIn('Jumlah unit di-scan: 1 → 3', log.detail)
        self.assertIn('Tanggal scanning: 10-01-2026 → 04-03-2026', log.detail)

    def test_ttd_mengunci_dan_batal(self):
        s = self.scan(self.pltu, date(2026, 1, 10), jumlah=2)
        url_ttd = reverse('lead_scan_ttd', args=[s.pk])
        self.client.force_login(self.teknisi)
        self.assertEqual(self.client.post(url_ttd).status_code, 403)

        self.client.force_login(self.am)
        self.client.post(url_ttd)
        s.refresh_from_db()
        self.assertEqual((s.ttd_am, s.sudah_ttd), (self.am, True))
        self.assertEqual(lm(prosis, 'pro2')['sudah_ttd'], 2)

        # Terkunci: ubah & hapus ditolak.
        self.client.force_login(self.teknisi)
        r = self.client.post(reverse('lead_scan_ubah', args=[s.pk]), {**self.data(), 'jumlah': '9'})
        self.assertEqual(r.status_code, 302)
        self.client.post(reverse('lead_scan_hapus', args=[s.pk]))
        s.refresh_from_db()
        self.assertEqual((s.jumlah, s.is_deleted), (2, False))

        # Hanya penanda tangan (atau superuser) yang bisa membatalkan.
        self.client.force_login(self.am2)
        self.assertEqual(self.client.post(reverse('lead_scan_batal_ttd', args=[s.pk])).status_code, 403)
        self.client.force_login(self.am)
        self.client.post(reverse('lead_scan_batal_ttd', args=[s.pk]))
        s.refresh_from_db()
        self.assertFalse(s.sudah_ttd)
        self.assertEqual(AuditLog.objects.filter(model_name='ScanKit').count(), 2)

    def test_hapus_soft(self):
        s = self.scan(self.pltu, date(2026, 1, 10), jumlah=2)
        self.client.force_login(self.teknisi)
        self.assertEqual(self.client.get(reverse('lead_scan_hapus', args=[s.pk])).status_code, 405)
        self.client.post(reverse('lead_scan_hapus', args=[s.pk]), {'tahun': '2026'})
        s.refresh_from_db()
        self.assertEqual((s.is_deleted, s.deleted_by), (True, self.teknisi))
        self.assertEqual(lm(prosis, 'pro2')['realisasi'], 0)
        self.assertEqual(self.client.get(reverse('lead_scan_ubah', args=[s.pk])).status_code, 404)

    def test_tombol_per_peran(self):
        s = self.scan(self.pltu, date(2026, 1, 10))
        url = f"{reverse('lead_pro')}?tahun=2026&tab=pro2"
        self.client.force_login(self.teknisi)
        isi = self.client.get(url).content.decode()
        self.assertIn(reverse('lead_scan_ubah', args=[s.pk]), isi)
        self.assertIn(reverse('lead_scan_baru'), isi)
        self.assertNotIn(reverse('lead_scan_ttd', args=[s.pk]), isi)
        self.client.force_login(self.am)
        self.assertIn(reverse('lead_scan_ttd', args=[s.pk]), self.client.get(url).content.decode())
