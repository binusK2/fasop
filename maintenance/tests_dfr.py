"""Pemeliharaan DFR / PMU mengikuti formulir baku FR.01-OPS.19.

Yang dijaga: susunan form = halaman lihat = PDF, isian baru tersimpan, dan data
yang diisi di form lama tetap terbaca dengan arti yang sama (tegangan kV, ping
kedua dalam ms).
"""
import re
from unittest import skipUnless

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from devices.models import Device, DeviceType, UserProfile

from . import formulir_dfr
from .forms import MaintenanceDFRForm
from .models import Maintenance, MaintenanceDFR

# Label formulir kertas, urut dari atas ke bawah: separuh kiri lalu separuh kanan.
URUTAN_KERTAS = [
    'No. Dokumen', 'Revisi', 'Halaman',
    'Lokasi', 'Hari / Tanggal', 'Waktu', 'Suhu Ruangan &amp; Kelembaban',
    'BAY/FEEDER', 'RASIO CT', 'RASIO PT',
    'KONDISI',
    'I. Pengecekan Panel DFR', 'Mengisi Kartu Kontrol', 'Membersihkan Outdoor Panel',
    'Membersihkan Indoor Panel', 'Type DFR', 'SN DFR', 'Merk DFR', 'Tergrounding',
    'II. Pengecekan GPS dan Display DFR', 'Kondisi Koneksi GPS', 'Kondisi LCD dan Keypad',
    'Pengecekan Waktu DFR',
    'III. Disturbance Fault Recorder (DFR)', 'Pembersihan Parts',
    'Pemeriksaan Fisik &amp; Alarm', 'Pemeriksaan Fungsi Rekaman',
    'Pembacaan Analog Input DFR', 'TEGANGAN', 'BEBAN', 'FREKUENSI',
    'Pembacaan IED Meter Pembanding', 'TEGANGAN', 'BEBAN', 'FREKUENSI',
    'Pembacaan Analog Input DFR', 'TEGANGAN', 'BEBAN', 'FREKUENSI',
    'Pembacaan IED Meter Pembanding', 'TEGANGAN', 'BEBAN', 'FREKUENSI',
    'KONDISI',
    'IV. Jenis Media Komunikasi', 'Visual &amp; 5R', 'Front Port Komunikasi', 'Rear Port Komunikasi',
    'Fiber Optic (FO)/Patchcore', 'Converter FO to Ethernet', 'LAN CABLE Ethernet',
    'Test Communication Network (Ping &lt; 20% Loss)', 'To Server', 'To Device DFR',
    'V. Software/Backup Config/Supply Power DFR', 'Terdownload', 'Rekaman gangguan',
    'Tegangan Input Power Supply', 'Tegangan Backup Supply', 'Kapasitas Memory DFR',
    'Catatan Khusus DFR', 'PMU ID',
    'Mengetahui,', 'Pelaksana Pemeliharaan', 'Asisten Manager Fasilitas Operasi',
]


class RasioTests(SimpleTestCase):

    def test_pisah_gabung_tidak_mengubah_isi(self):
        for teks, kiri, kanan in (('400/5', '400', '5'), ('400', '400', ''), ('', '', ''),
                                  ('150000/√3 / 100/√3', '150000/√3', '100/√3'),
                                  ('/5', '', '5'),
                                  ('800/400/5', '800/400/5', '')):
            with self.subTest(teks=teks):
                self.assertEqual(formulir_dfr.pisah_rasio(teks), (kiri, kanan))
                self.assertEqual(formulir_dfr.gabung_rasio(kiri, kanan), teks)

    def test_kiri_kanan_kembali_ke_kotak_yang_sama(self):
        for pasangan in (('2000', '1'), ('150000/√3', '100/√3'), ('150000/√3', '100')):
            self.assertEqual(formulir_dfr.pisah_rasio(formulir_dfr.gabung_rasio(*pasangan)), pasangan)


class _Dasar(TestCase):

    def setUp(self):
        self.user = User.objects.create_superuser(username='uji_dfr', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.display_name = 'Nama Asisten Manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)
        self.profil = profil
        self.device = self._device('DFR')

    def _device(self, jenis):
        jenis, _ = DeviceType.objects.get_or_create(name=jenis)
        return Device.objects.create(nama=f'{jenis.name} BAY 1', jenis=jenis, merk='Qualitrol',
                                     lokasi='GI TELLO')

    def _isian(self, **ubah):
        """POST sebagaimana dikirim browser: radio kosong tidak ikut terkirim."""
        data = {
            'date': '2026-12-22T08:30', 'maintenance_type': 'Preventive', 'status': 'Open',
            'description': 'uji', 'pelaksana_names': '["Andi", "Budi"]',
        }
        form = MaintenanceDFRForm()
        for nama in form.fields:
            nilai = form[nama].value()
            if nama.startswith('rasio_'):
                data[f'{nama}_0'] = data[f'{nama}_1'] = ''
            elif nilai:
                data[nama] = nilai
        data.update(ubah)
        return {k: v for k, v in data.items() if v is not None}

    def _lama(self, **ubah):
        """Baris yang diisi di form sebelum FR.01-OPS.19 (keadaan setelah migrasi)."""
        m = Maintenance.objects.create(
            device=self.device, maintenance_type='Preventive', description='lama',
            date=timezone.make_aware(timezone.datetime(2026, 6, 1, 9, 0)),
            pelaksana_names=['Citra'])
        nilai = dict(satuan_tegangan='kV', pembersihan_parts='', dfr_aktif='Ya',
                     indoor_panel='Kotor', fisik_alarm='Ada Alarm', rasio_ct_1='400/5',
                     bay_feeder_1='LINE MAROS 1', ping_server_1='4', ping_server_2='6',
                     bay1_dfr_v_r='150.3', kapasitas_memory='512 GB', software_config='Tidak')
        MaintenanceDFR.objects.create(maintenance=m, **{**nilai, **ubah})
        return m

    def _html_pdf(self, maintenance=None, device=None):
        """HTML yang dikirim ke WeasyPrint."""
        from unittest.mock import patch
        rekam = {}

        def _build(data, output):
            from .pdf_weasy import _CTX_BUILDERS, _TEMPLATE_MAP, _base_context
            ctx = _base_context(data)
            _CTX_BUILDERS[data['device_kind']](data, ctx)
            rekam['html'] = render_to_string(_TEMPLATE_MAP[data['device_kind']], ctx)
            output.write(b'%PDF-1.4')

        url = (reverse('export_maintenance_pdf', args=[maintenance.pk]) if maintenance
               else reverse('blank_maintenance_pdf', args=[device.pk]))
        with patch('maintenance.pdf_weasy.build_pdf_weasy', _build):
            self.assertEqual(self.client.get(url).status_code, 200)
        return rekam['html']

    def _lembar(self, html):
        """Potongan lembarnya saja, tanpa <script>/<style>."""
        html = re.sub(r'<(script|style)\b.*?</\1>', '', html, flags=re.S)
        return html[html.index('class="dfr-kertas'):]

    def _teks(self, html):
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', self._lembar(html)))


class SusunanTests(_Dasar):

    def _periksa_urutan(self, html):
        lembar, posisi = self._lembar(html), 0
        for label in URUTAN_KERTAS:
            ketemu = lembar.find(label, posisi)
            self.assertGreaterEqual(ketemu, 0, f'"{label}" tidak ada / salah urutan')
            posisi = ketemu + len(label)

    def test_form_lihat_dan_pdf_seurutan_kertas(self):
        m = self._lama()
        halaman = {
            'form baru': self.client.get(reverse('maintenance_add_device', args=[self.device.pk])),
            'form edit': self.client.get(reverse('maintenance_edit', args=[m.pk])),
            'lihat':     self.client.get(reverse('maintenance_view', args=[m.pk])),
        }
        for nama, resp in halaman.items():
            with self.subTest(halaman=nama):
                self.assertEqual(resp.status_code, 200)
                self._periksa_urutan(resp.content.decode())
        with self.subTest(halaman='pdf'):
            self._periksa_urutan(self._html_pdf(m))
        with self.subTest(halaman='pdf kosong'):
            self._periksa_urutan(self._html_pdf(device=self.device))

    def test_tidak_ada_sintaks_template_yang_bocor(self):
        m = self._lama()
        for html in (self.client.get(reverse('maintenance_add_device', args=[self.device.pk])).content.decode(),
                     self.client.get(reverse('maintenance_view', args=[m.pk])).content.decode(),
                     self._html_pdf(m)):
            for sisa in ('{#', '#}', '{%', '{{', 'None'):
                self.assertNotIn(sisa, self._lembar(html))

    def test_semua_field_form_digambar(self):
        """Field yang tidak digambar akan tersimpan kosong tanpa ada yang sadar."""
        html = self.client.get(reverse('maintenance_add_device', args=[self.device.pk])).content.decode()
        for nama in MaintenanceDFRForm().fields:
            self.assertRegex(html, rf'name="{nama}(_0)?"', nama)

    def test_identitas_dokumen(self):
        html = self._html_pdf(self._lama())
        for teks in ('FORMULIR PEMELIHARAAN DFR DAN PMU', 'FR.01-OPS.19', '01-07-2023'):
            self.assertIn(teks, html)

    def test_formulir_kosong_tidak_mencentang_apa_pun(self):
        self.assertNotIn('dipilih', self._lembar(self._html_pdf(device=self.device)))

    def test_pdf_tidak_merujuk_url(self):
        """WeasyPrint merender tanpa base_url: gambar wajib data URI."""
        for src in re.findall(r'src="([^"]*)"', self._html_pdf(self._lama())):
            self.assertTrue(src.startswith('data:'), src[:80])

    def test_pmu_memakai_lembar_yang_sama(self):
        pmu = self._device('PMU')
        self._periksa_urutan(self.client.get(reverse('maintenance_add_device', args=[pmu.pk])).content.decode())


class SimpanTests(_Dasar):

    def _simpan(self, **ubah):
        resp = self.client.post(reverse('maintenance_add_device', args=[self.device.pk]), self._isian(**ubah))
        self.assertEqual(resp.status_code, 302, getattr(resp, 'context', None) and
                         resp.context['detail_form'].errors)
        return Maintenance.objects.latest('pk')

    def test_simpan_lalu_lihat_dan_cetak(self):
        m = self._simpan(
            bay_feeder_1='LINE MAROS 1', rasio_ct_1_0='2000', rasio_ct_1_1='1',
            rasio_pt_1_0='150000/√3', rasio_pt_1_1='100/√3',
            suhu_ruangan='23', kelembaban='55', fo_tx_nilai='-14 dBm',
            ping_server_1='4', ping_server_loss='0', pmu_status='Include', pmu_via='WAMS',
            pmu_id='PMU-TELLO-01', bay1_dfr_v_r='86700',
            visual_5r='Sangat Baik', kapasitas_memory='512', catatan_khusus='baris 1\nbaris 2')
        d = m.maintenancedfr
        self.assertEqual((d.rasio_ct_1, d.rasio_pt_1), ('2000/1', '150000/√3 / 100/√3'))
        self.assertEqual((d.satuan_tegangan, d.dfr_aktif, d.pembersihan_parts), ('V', '', 'Ya'))

        lihat = self.client.get(reverse('maintenance_view', args=[m.pk])).content.decode()
        for nama, html in (('lihat', lihat), ('pdf', self._html_pdf(m))):
            with self.subTest(halaman=nama):
                teks = self._teks(html)
                for isi in ('Selasa, 22 Desember 2026', '08:30 WITA', '23 °C / 55 %',
                            '2000 / 1', '150000/√3 / 100/√3', '-14 dBm', '4 ms 0 %',
                            'PMU-TELLO-01', '1. Andi', '2. Budi', '86700 V',
                            '512 : MB/GB', 'BAY LINE/FEEDER : LINE MAROS 1'):
                    self.assertIn(isi, teks)
                self.assertNotIn('form lama', teks)
                self.assertRegex(html, r'dipilih" title="Sangat Baik">SB<')
                self.assertRegex(html, r'dipilih" title="Include PMU">')

    def test_kotak_yang_dikosongkan_tersimpan_kosong(self):
        """Radio kosong tidak terkirim — jangan jatuh ke bawaan atau nilai lama."""
        m = self._simpan(fo_tx=None, kartu_kontrol=None, visual_5r=None)
        d = m.maintenancedfr
        self.assertEqual((d.fo_tx, d.kartu_kontrol, d.visual_5r), ('', '', ''))
        self.client.post(reverse('maintenance_edit', args=[m.pk]), self._isian(kondisi_gps=None))
        d.refresh_from_db()
        self.assertEqual((d.fo_tx, d.kondisi_gps), ('Normal', ''))

    def test_titik_titik_berarti_kotak_kedua(self):
        m = self._simpan(indoor_panel_ket='Berdebu tebal', waktu_dfr='Tidak Sesuai')
        d = m.maintenancedfr
        self.assertEqual((d.indoor_panel, d.indoor_panel_ket), ('Kotor', 'Berdebu tebal'))
        teks = self._teks(self._html_pdf(m))
        self.assertIn('Berdebu tebal', teks)
        self.assertIn('Tidak Sesuai', teks)     # tanpa keterangan: labelnya

    def test_isian_salah_ditampilkan_dan_tidak_hilang(self):
        resp = self.client.post(reverse('maintenance_add_device', args=[self.device.pk]),
                                self._isian(pelaksana_names='[]', sn_dfr='SN-77',
                                            rasio_ct_1_0='2000', rasio_ct_1_1='1',
                                            kondisi_lcd='Abnormal'))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Maintenance.objects.exists())
        html = resp.content.decode()
        self.assertIn('Belum tersimpan', html)
        self.assertRegex(html, r'name="sn_dfr" value="SN-77"')
        self.assertRegex(html, r'name="rasio_ct_1_0" value="2000"')
        self.assertRegex(html, r'name="kondisi_lcd" value="Abnormal" checked')

    def test_teks_kepanjangan_ditolak_bukan_error_500(self):
        resp = self.client.post(reverse('maintenance_add_device', args=[self.device.pk]),
                                self._isian(rasio_ct_1_0='9' * 40, rasio_ct_1_1='9' * 40))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('rasio_ct_1', resp.context['detail_form'].errors)

    def test_isian_di_escape(self):
        m = self._simpan(catatan_khusus='<script>alert(1)</script>', sn_dfr='<b>x</b>',
                         indoor_panel_ket='uji"><i>')
        for html in (self.client.get(reverse('maintenance_view', args=[m.pk])).content.decode(),
                     self.client.get(reverse('maintenance_edit', args=[m.pk])).content.decode(),
                     self._html_pdf(m)):
            self.assertNotIn('<script>alert(1)', html)
            self.assertNotIn('<b>x</b>', html)
            self.assertNotIn('uji"><i>', html)

    def test_pelaksana_lebih_dari_tiga_tercetak_semua(self):
        m = self._simpan(pelaksana_names='["A1", "B2", "C3", "D4, S.T."]')
        self.assertIn('4. D4, S.T.', self._teks(self._html_pdf(m)))


class DataLamaTests(_Dasar):

    def test_lihat_dan_pdf_tidak_mengubah_arti(self):
        m = self._lama()
        lihat = self.client.get(reverse('maintenance_view', args=[m.pk])).content.decode()
        for nama, html in (('lihat', lihat), ('pdf', self._html_pdf(m))):
            with self.subTest(halaman=nama):
                teks = self._teks(html)
                self.assertIn('150.3 kV', teks)
                self.assertIn('4 ms …… %', teks)          # ping ke-2 (ms) bukan % loss
                self.assertIn('DFR Aktif: Iya', teks)
                self.assertIn('Ping Server #2 (ms): 6', teks)
                self.assertIn('Ada Alarm', teks)
                self.assertIn('Kotor', teks)
                self.assertIn('512 GB', teks)
                self.assertNotIn('512 GB : MB/GB', teks)
                self.assertIn('400 / 5', teks)

    def test_pertanyaan_baru_tidak_terjawab_sendiri(self):
        data = formulir_dfr.susun(formulir_dfr.nilai_tersimpan(self._lama().maintenancedfr))
        parts = next(b for b in data['kiri'] if b['label'] == 'Pembersihan Parts')
        self.assertFalse(any(o['dipilih'] for o in parts['sel'].opsi))

    def test_buka_lalu_simpan_tanpa_mengubah_apa_pun(self):
        m = self._lama()
        sebelum = MaintenanceDFR.objects.filter(maintenance=m).values().get()
        form = self.client.get(reverse('maintenance_edit', args=[m.pk])).context['detail_form']
        data = {'date': '2026-06-01T09:00', 'maintenance_type': 'Preventive', 'status': 'Open',
                'description': 'lama', 'pelaksana_names': '["Citra"]'}
        for nama in form.fields:
            nilai = form[nama].value()
            if nama.startswith('rasio_'):
                data[f'{nama}_0'], data[f'{nama}_1'] = formulir_dfr.pisah_rasio(nilai)
            elif nilai:
                data[nama] = nilai
        self.assertEqual(self.client.post(reverse('maintenance_edit', args=[m.pk]), data).status_code, 302)
        self.assertEqual(MaintenanceDFR.objects.filter(maintenance=m).values().get(), sebelum)

    def test_form_edit_memberi_tahu_satuan_kv(self):
        html = self.client.get(reverse('maintenance_edit', args=[self._lama().pk])).content.decode()
        self.assertIn('Tegangan data ini dalam kV', html)
        baru = self.client.get(reverse('maintenance_add_device', args=[self.device.pk])).content.decode()
        self.assertNotIn('Tegangan data ini dalam kV', baru)

    def test_ttd_am_masuk_kotak_mengetahui(self):
        import base64
        png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk'
                               '+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')
        import tempfile
        with tempfile.TemporaryDirectory() as folder, self.settings(MEDIA_ROOT=folder):
            self.profil.signature.save('ttd.png', SimpleUploadedFile('ttd.png', png))
            m = self._lama()
            m.signed_by, m.status = self.user, 'Done'
            m.save()
            for html in (self.client.get(reverse('maintenance_view', args=[m.pk])).content.decode(),
                         self._html_pdf(m)):
                kotak = self._lembar(html)
                kotak = kotak[kotak.index('Mengetahui,'):]
                self.assertIn('Nama Asisten Manager', kotak)
                self.assertRegex(kotak, r'<img src="[^"]+" alt="Tanda tangan">')

    def test_dfr_tanpa_detail_tetap_terbuka(self):
        m = Maintenance.objects.create(device=self.device, maintenance_type='Preventive',
                                       date=timezone.now(), description='x')
        resp = self.client.get(reverse('maintenance_view', args=[m.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'class="dfr-kertas')


@skipUnless(connection.vendor == 'postgresql', 'menjalankan migrasi mundur-maju')
class MigrasiDfrTests(TestCase):

    def test_baris_lama_ditandai_kv_dan_tidak_terjawab_sendiri(self):
        # Constraint IMMEDIATE supaya ALTER TABLE tidak ditolak karena "pending trigger
        # events"; DDL-nya dibatalkan PostgreSQL bersama transaksi tes ini.
        with connection.cursor() as c:
            c.execute('SET CONSTRAINTS ALL IMMEDIATE')
        awal = [('maintenance', '0061_form_offline')]
        ex = MigrationExecutor(connection)
        ex.migrate(awal)
        devices = [n for n in ex.loader.graph.leaf_nodes() if n[0] == 'devices']
        apps = ex.loader.project_state(awal + devices).apps
        jenis = apps.get_model('devices', 'DeviceType').objects.create(name='DFR LAMA')
        dev = apps.get_model('devices', 'Device').objects.create(
            nama='DFR LAMA', jenis=jenis, lokasi='GI TELLO')
        m = apps.get_model('maintenance', 'Maintenance').objects.create(
            device=dev, maintenance_type='Preventive', date=timezone.now(), description='x')
        pk = apps.get_model('maintenance', 'MaintenanceDFR').objects.create(
            maintenance=m, bay1_dfr_v_r='150', ping_server_2='6').pk
        ex = MigrationExecutor(connection)
        ex.migrate(ex.loader.graph.leaf_nodes())
        d = MaintenanceDFR.objects.get(pk=pk)
        self.assertEqual((d.satuan_tegangan, d.pembersihan_parts, d.dfr_aktif, d.ping_server_2),
                         ('kV', '', 'Ya', '6'))
        self.assertEqual(MaintenanceDFR(maintenance_id=1).satuan_tegangan, 'V')
