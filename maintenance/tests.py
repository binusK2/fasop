"""Tes halaman detail pemeliharaan.

Keluarga Master Station (Master Station, Workstation SCADA, Server Telkom,
Server Prosis, Workstation PC) memakai satu partial bersama; kalau partial itu
me-`include` berkas yang tidak ada, halaman detailnya balas HTTP 500 begitu
detail pemeliharaannya sudah terisi — dan itu baru ketahuan di produksi.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from devices.models import Device, DeviceType, UserProfile

from .views import BARIS_PER_HALAMAN
from .models import (Maintenance, MaintenanceDFR, MaintenanceFrequencyRelay,
                     MaintenanceMasterStation, MaintenanceMasterTrip)


class MasterStationDetailTests(TestCase):
    """Halaman detail untuk perangkat keluarga Master Station harus terbuka."""

    JENIS = ('MASTER STATION', 'WORKSTATION SCADA', 'SERVER TELKOM',
             'SERVER PROSIS', 'WORKSTATION PC', 'VM SCADA')

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.force_password_change = False
        profil.save()

    def _buat(self, nama_jenis, dengan_detail=True):
        jenis = DeviceType.objects.create(name=nama_jenis)
        device = Device.objects.create(nama=f'{nama_jenis}-01', jenis=jenis,
                                       merk='HP', lokasi='UP2B MAKASSAR')
        m = Maintenance.objects.create(device=device, maintenance_type='Preventive',
                                       date=timezone.now(), description='uji')
        if dengan_detail:
            MaintenanceMasterStation.objects.create(
                maintenance=m, spek_merk='HP', spek_type='DL380', spek_ip='10.10.10.5',
                kondisi_server='BERSIH', kondisi_panel='BERSIH',
                temp_ruangan=22.5, temp_peralatan=35.0,
                power_supply='ADA, BERFUNGSI', fan_processor='ADA, BERFUNGSI',
                indikasi_alarm='TIDAK ADA', time_sync='OK',
                copper_jumlah=2, copper_kondisi='OK', fo_jumlah=2, fo_kondisi='OK')
        return m

    def test_detail_terbuka_untuk_semua_jenis(self):
        self.client.force_login(self.user)
        for nama_jenis in self.JENIS:
            with self.subTest(jenis=nama_jenis):
                m = self._buat(nama_jenis)
                resp = self.client.get(reverse('maintenance_view', args=[m.pk]))
                self.assertEqual(resp.status_code, 200)

    def test_seksi_master_station_ikut_dirender(self):
        self.client.force_login(self.user)
        m = self._buat('SERVER TELKOM')
        resp = self.client.get(reverse('maintenance_view', args=[m.pk]))
        self.assertContains(resp, 'Spesifikasi')
        self.assertContains(resp, 'Kondisi Peralatan')
        self.assertContains(resp, 'Performa Peralatan')
        self.assertContains(resp, 'Komunikasi')
        self.assertContains(resp, '10.10.10.5')

    def test_detail_terbuka_meski_belum_ada_detail_pemeliharaan(self):
        self.client.force_login(self.user)
        m = self._buat('SERVER TELKOM', dengan_detail=False)
        resp = self.client.get(reverse('maintenance_view', args=[m.pk]))
        self.assertEqual(resp.status_code, 200)


class KeluargaMasterStationKonsistenTests(TestCase):
    """Setiap jenis di JENIS_MASTER_STATION harus terdaftar di SEMUA jalur.

    Daftarnya dulu disalin di tujuh tempat; jenis yang terlewat di satu tempat
    tidak memunculkan error — form-nya jatuh ke form generik, atau PDF-nya
    keluar dengan judul umum / tanpa hasil pemeliharaan.
    """

    def test_semua_jalur_memakai_daftar_yang_sama(self):
        from maintenance.forms import MaintenanceMasterStationForm
        from maintenance.models import JENIS_MASTER_STATION
        from maintenance.pdf_weasy import (_CTX_BUILDERS, _DOC_CODES,
                                           _TEMPLATE_MAP, _TITLES,
                                           _ctx_master_station)
        from maintenance.views import DEVICE_FORM_MAP

        for jenis in JENIS_MASTER_STATION:
            with self.subTest(jenis=jenis):
                self.assertEqual(jenis, jenis.upper())   # dicocokkan setelah .upper()
                self.assertEqual(DEVICE_FORM_MAP.get(jenis),
                                 (MaintenanceMasterStationForm,
                                  'maintenance/master_station_form.html'))
                self.assertEqual(_TEMPLATE_MAP.get(jenis),
                                 'maintenance/pdf/master_station.html')
                self.assertIs(_CTX_BUILDERS.get(jenis), _ctx_master_station)
                self.assertEqual(_DOC_CODES.get(jenis), 'UP2B_FML_04_1002')
                self.assertIn(jenis, _TITLES)              # bukan judul umum


class VmScadaFormTests(TestCase):
    """VM SCADA memakai form pemeliharaan Master Station.

    Sebelumnya VM SCADA tidak terdaftar di DEVICE_FORM_MAP, sehingga tombol
    "Tambah Preventive" membuka form generik yang hanya berisi tanggal,
    deskripsi, dan foto — tidak ada satu pun isian hasil pemeliharaan.
    """

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin_vm', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)

        host_jenis = DeviceType.objects.create(name='Master Station')
        self.host = Device.objects.create(nama='SERVER SCADA 01', jenis=host_jenis,
                                          merk='HP', lokasi='UP2B MAKASSAR')
        # Nama jenis ditulis seperti di produksi ("VM SCADA"), bukan uppercase
        # hasil olahan — yang mencocokkannya adalah .upper() di view.
        vm_jenis = DeviceType.objects.create(name='VM SCADA')
        self.vm = Device.objects.create(nama='VM SCADA HIS-01', jenis=vm_jenis,
                                        host=self.host, lokasi='UP2B MAKASSAR')

    def _data_post(self, **ubah):
        data = {
            'maintenance_type': 'Preventive',
            'date': timezone.localtime().strftime('%Y-%m-%dT%H:%M'),
            'description': 'HAR VM historian',
            'status': 'Open',
            'pelaksana_names': '["Budi"]',
            'spek_os': 'Windows Server 2019',
            'spek_ip': '10.20.30.40',
            'kondisi_sebelum': 'PC/SB/TR/ON',
            'kondisi_sesudah': 'PC/SB/TR/ON',
            'cpu_merk': 'vCPU / 8',
            'ram_kapasitas': '32 GB / 20 GB',
            'storage_kapasitas': '500 GB / 310 GB',
            'indikasi_alarm': 'TIDAK ADA',
            'time_sync': 'OK',
        }
        data.update(ubah)
        return data

    def test_form_tambah_memakai_form_master_station(self):
        resp = self.client.get(reverse('maintenance_add_device', args=[self.vm.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'maintenance/master_station_form.html')
        self.assertTemplateNotUsed(resp, 'maintenance/maintenance_form.html')
        self.assertEqual(resp.context['detail_form'].__class__.__name__,
                         'MaintenanceMasterStationForm')
        self.assertContains(resp, 'Operating System')
        self.assertContains(resp, 'Performa Peralatan')

    def test_simpan_membuat_detail_master_station(self):
        resp = self.client.post(reverse('maintenance_add_device', args=[self.vm.pk]),
                                self._data_post())
        self.assertEqual(resp.status_code, 302)

        m = Maintenance.objects.get(device=self.vm)
        detail = MaintenanceMasterStation.objects.get(maintenance=m)
        self.assertEqual(detail.spek_os, 'Windows Server 2019')
        self.assertEqual(detail.spek_ip, '10.20.30.40')
        self.assertEqual(detail.storage_kapasitas, '500 GB / 310 GB')

        # Halaman detail menampilkan seksi Master Station dengan nilainya
        resp = self.client.get(reverse('maintenance_view', args=[m.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Performa Peralatan')
        self.assertContains(resp, '10.20.30.40')

    def test_edit_memuat_nilai_lama_dan_tidak_menduplikasi(self):
        self.client.post(reverse('maintenance_add_device', args=[self.vm.pk]),
                         self._data_post())
        m = Maintenance.objects.get(device=self.vm)

        resp = self.client.get(reverse('maintenance_edit', args=[m.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'maintenance/master_station_form.html')
        self.assertContains(resp, 'Windows Server 2019')

        resp = self.client.post(reverse('maintenance_edit', args=[m.pk]),
                                self._data_post(spek_os='Ubuntu 22.04'))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(MaintenanceMasterStation.objects.filter(maintenance=m).count(), 1)
        self.assertEqual(MaintenanceMasterStation.objects.get(maintenance=m).spek_os,
                         'Ubuntu 22.04')

    def test_pemeliharaan_lama_tanpa_detail_bisa_diedit(self):
        """HAR VM SCADA yang dicatat dengan form generik belum punya baris
        detail; membuka & menyimpannya kini melengkapinya, bukan error."""
        m = Maintenance.objects.create(device=self.vm, maintenance_type='Preventive',
                                       date=timezone.now(), description='HAR lama')
        self.assertEqual(self.client.get(reverse('maintenance_view', args=[m.pk])).status_code, 200)
        resp = self.client.post(reverse('maintenance_edit', args=[m.pk]), self._data_post())
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(MaintenanceMasterStation.objects.filter(maintenance=m).exists())

    def _data_ekspor(self, maintenance):
        from unittest.mock import patch

        rekam = {}

        def _rekam(data, output):
            rekam.update(data)
            output.write(b'%PDF-1.4 dummy')

        with patch('maintenance.pdf_weasy.build_pdf_weasy', _rekam):
            resp = self.client.get(reverse('export_maintenance_pdf', args=[maintenance.pk]))
        self.assertEqual(resp.status_code, 200)
        return rekam

    def test_pdf_memuat_hasil_pemeliharaan(self):
        from django.template.loader import render_to_string

        from maintenance.pdf_weasy import _CTX_BUILDERS, _TEMPLATE_MAP, _base_context

        self.client.post(reverse('maintenance_add_device', args=[self.vm.pk]),
                         self._data_post())
        m = Maintenance.objects.get(device=self.vm)
        data = self._data_ekspor(m)
        self.assertEqual(data['device_kind'], 'VM SCADA')
        self.assertEqual(data['ms'].get('spek_os'), 'Windows Server 2019')

        ctx = _base_context(data)
        _CTX_BUILDERS['VM SCADA'](data, ctx)
        self.assertEqual(ctx['title'], 'Formulir Pemeliharaan VM SCADA')
        html = render_to_string(_TEMPLATE_MAP['VM SCADA'], ctx)
        for nilai in ('Windows Server 2019', '10.20.30.40', 'vCPU / 8', '500 GB / 310 GB'):
            self.assertIn(nilai, html)

    def test_pdf_tetap_jalan_tanpa_detail(self):
        m = Maintenance.objects.create(device=self.vm, maintenance_type='Preventive',
                                       date=timezone.now(), description='HAR lama')
        data = self._data_ekspor(m)
        self.assertEqual(data.get('ms'), {})


class DetailInstanceLookupTests(TestCase):
    """Form edit harus memuat kembali baris detail yang sudah tersimpan.

    Kalau tidak, dua hal terjadi sekaligus: form edit terbuka kosong (data
    terlihat hilang), dan simpan berikutnya membuat baris detail kedua untuk
    pemeliharaan yang sama sehingga menabrak unique constraint OneToOne —
    Internal Server Error. Itu yang terjadi pada UFLS.
    """

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin2', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)

    def _maintenance(self, nama_jenis):
        jenis, _ = DeviceType.objects.get_or_create(name=nama_jenis)
        device = Device.objects.create(nama=f'{nama_jenis}-01', jenis=jenis,
                                       merk='SEL', lokasi='GI TELLO')
        return Maintenance.objects.create(device=device, maintenance_type='Preventive',
                                          date=timezone.now(), description='uji')

    def test_semua_form_detail_terjangkau_lewat_relasi(self):
        """Model tiap form detail harus punya relasi OneToOne ke Maintenance.

        Itu satu-satunya syarat supaya _detail_instance() bisa menemukannya —
        jadi jenis perangkat baru tidak bisa lagi diam-diam terlewat seperti
        UFLS dulu.
        """
        from maintenance.forms import MaintenanceRTUGenericForm
        from maintenance.views import DEVICE_FORM_MAP, _detail_instance

        form_classes = {f for f, _t in DEVICE_FORM_MAP.values() if f is not None}
        form_classes.add(MaintenanceRTUGenericForm)   # dipakai RTU non-AK3

        m = self._maintenance('UFLS')
        for form_class in sorted(form_classes, key=lambda f: f.__name__):
            with self.subTest(form=form_class.__name__):
                model = form_class._meta.model
                relasi = [f for f in Maintenance._meta.get_fields()
                          if f.one_to_one and f.auto_created and f.related_model is model]
                self.assertEqual(len(relasi), 1,
                                 f'{model.__name__} tidak punya OneToOne ke Maintenance')
                # belum ada barisnya → None, bukan exception
                self.assertIsNone(_detail_instance(m, form_class))

    def test_form_edit_ufls_memuat_nilai_lama(self):
        m = self._maintenance('UFLS')
        MaintenanceFrequencyRelay.objects.create(
            maintenance=m, fungsi='UFLS', target_proteksi='TRAFO',
            rasio_vt='150/100', v_an='58.1', frekuensi='50.01', healthy='Normal')

        resp = self.client.get(reverse('maintenance_edit', args=[m.pk]))
        self.assertEqual(resp.status_code, 200)
        lembar, = resp.context['detail_form'].forms
        self.assertIsNotNone(lembar.instance.pk)
        self.assertEqual(lembar.initial.get('rasio_vt'), '150/100')
        self.assertContains(resp, '150/100')

    def test_simpan_ulang_ufls_memperbarui_bukan_menduplikasi(self):
        m = self._maintenance('UFLS')
        MaintenanceFrequencyRelay.objects.create(
            maintenance=m, fungsi='UFLS', rasio_vt='150/100', v_an='58.1')

        data = {
            'maintenance_type': 'Preventive',
            'date': timezone.localtime(m.date).strftime('%Y-%m-%dT%H:%M'),
            'description': 'Diedit',
            'status': 'Open',
            'pelaksana_names': '["Budi"]',
            'lembar_relay': 'frekuensi',
            'frekuensi-fungsi': 'UFLS', 'frekuensi-target_proteksi': 'TRAFO',
            'frekuensi-rasio_vt': '150/100', 'frekuensi-v_an': '59.9', 'frekuensi-healthy': 'Normal',
        }
        resp = self.client.post(reverse('maintenance_edit', args=[m.pk]), data)
        self.assertEqual(resp.status_code, 302)   # sebelum diperbaiki: IntegrityError

        self.assertEqual(MaintenanceFrequencyRelay.objects.filter(maintenance=m).count(), 1)
        detail = MaintenanceFrequencyRelay.objects.get(maintenance=m)
        self.assertEqual(detail.v_an, '59.9')     # diperbarui, bukan baris baru
        m.refresh_from_db()
        self.assertEqual(m.description, 'Diedit')



class PdfReleDefenseSchemeTests(TestCase):
    """Ekspor & preview PDF untuk Rele Defense Scheme / Master Trip.

    Jenis perangkat ini punya form sendiri (`MaintenanceMasterTripForm`) tapi
    pernah tidak punya template PDF-nya, sehingga `_TEMPLATE_MAP` jatuh ke
    `generic.html`: PDF-nya keluar berisi kop + informasi pemeliharaan saja,
    seluruh hasil pemeliharaan hilang tanpa satu pun pesan error.
    """

    JENIS = ('MASTER TRIP', 'RELE DEFENSE SCHEME')

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin3', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)

    def _maintenance(self, nama_jenis, dengan_detail=True):
        jenis, _ = DeviceType.objects.get_or_create(name=nama_jenis)
        device = Device.objects.create(nama=f'{nama_jenis}-01', jenis=jenis,
                                       merk='SEL', lokasi='GI TELLO')
        m = Maintenance.objects.create(device=device, maintenance_type='Preventive',
                                       date=timezone.now(), description='uji')
        if dengan_detail:
            MaintenanceMasterTrip.objects.create(
                maintenance=m, healthy='normal', trip_led='abnormal', alarm='normal',
                merek='SEL', no_seri='SN-99', target='TRAFO #1', fungsi='OLS',
                rasio_ct='400/5', i_a='120.5', v_a='150.2', frekuensi='50.01',
                setting_i='1.2', waktu_i='0.5',
                p1_rl='RL1', p1_vdc='101', p1_pin='A1',
                n1_rl='RL1', n1_vdc='102', n1_pin='B1',
                aux1_rl='RL1', aux1_tf='TF1', aux1_led='LED1',
                dev1_nama='MT-BUSBAR', dev1_gi='GI TELLO', dev1_ready='READY', dev1_comm='OK',
                supply_dc='110 VDC', selektor='ON', catatan='Terminal RL3 longgar.')
        return m

    def _data_ekspor(self, maintenance):
        """Jalankan view ekspor dengan generator PDF diganti perekam data."""
        from unittest.mock import patch

        rekam = {}

        def _rekam(data, output):
            rekam.update(data)
            output.write(b'%PDF-1.4 dummy')

        with patch('maintenance.pdf_weasy.build_pdf_weasy', _rekam):
            resp = self.client.get(reverse('export_maintenance_pdf', args=[maintenance.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        return rekam, resp

    def test_template_pdf_bukan_generic(self):
        from maintenance.pdf_weasy import _CTX_BUILDERS, _TEMPLATE_MAP

        for kind in self.JENIS:
            with self.subTest(jenis=kind):
                self.assertEqual(_TEMPLATE_MAP.get(kind), 'maintenance/pdf/master_trip.html')
                self.assertIn(kind, _CTX_BUILDERS)

    def test_data_master_trip_ikut_dikirim_ke_pdf(self):
        for kind in self.JENIS:
            with self.subTest(jenis=kind):
                m = self._maintenance(kind)
                data, _resp = self._data_ekspor(m)
                mt = data.get('master_trip') or {}
                self.assertEqual(data['device_kind'], kind)
                self.assertEqual(mt.get('no_seri'), 'SN-99')
                self.assertEqual(mt.get('i_a'), '120.5')
                self.assertEqual(mt.get('p1_vdc'), '101')
                self.assertEqual(mt.get('n1_vdc'), '102')
                self.assertEqual(mt.get('aux1_led'), 'LED1')
                self.assertEqual(mt.get('dev1_nama'), 'MT-BUSBAR')
                self.assertEqual(mt.get('catatan'), 'Terminal RL3 longgar.')
                # nilai pilihan dikirim sebagai label, bukan nilai mentah —
                # template mencocokkannya dengan 'Normal' / 'Abnormal'
                self.assertEqual(mt.get('healthy'), 'Normal')
                self.assertEqual(mt.get('trip_led'), 'Abnormal')
                self.assertEqual(mt.get('dev1_ready'), 'READY')

    def test_ekspor_tetap_jalan_tanpa_detail(self):
        m = self._maintenance('RELE DEFENSE SCHEME', dengan_detail=False)
        data, _resp = self._data_ekspor(m)
        self.assertEqual(data.get('master_trip'), {})

    def test_html_pdf_memuat_nilai_hasil_pemeliharaan(self):
        """Nilai yang tersimpan harus benar-benar tercetak di halaman PDF."""
        from django.template.loader import render_to_string

        from maintenance.pdf_weasy import (_CTX_BUILDERS, _TEMPLATE_MAP,
                                           _base_context)

        m = self._maintenance('RELE DEFENSE SCHEME')
        data, _resp = self._data_ekspor(m)
        ctx = _base_context(data)
        _CTX_BUILDERS['RELE DEFENSE SCHEME'](data, ctx)
        html = render_to_string(_TEMPLATE_MAP['RELE DEFENSE SCHEME'], ctx)

        for nilai in ('SN-99', 'TRAFO #1', '400/5', '120.5', '150.2', '50.01',
                      'LED1', 'MT-BUSBAR', 'GI TELLO', '110 VDC',
                      'Terminal RL3 longgar.'):
            self.assertIn(nilai, html)

    def test_formulir_kosong_tetap_bisa_dicetak(self):
        from unittest.mock import patch

        m = self._maintenance('RELE DEFENSE SCHEME', dengan_detail=False)
        with patch('maintenance.pdf_weasy.build_pdf_weasy',
                   lambda data, output: output.write(b'%PDF-1.4 dummy')):
            resp = self.client.get(reverse('blank_maintenance_pdf', args=[m.device.pk]))
        self.assertEqual(resp.status_code, 200)


class PdfDfrTests(TestCase):
    """Ekspor & preview PDF untuk DFR / PMU.

    Persoalannya sama persis dengan Rele Defense Scheme: jenis ini punya
    `MaintenanceDFRForm` sendiri tapi tidak punya template PDF, jadi hasil
    pemeliharaannya tidak pernah ikut tercetak.
    """

    JENIS = ('DFR', 'PMU')

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin4', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)

    def _maintenance(self, nama_jenis, dengan_detail=True):
        jenis, _ = DeviceType.objects.get_or_create(name=nama_jenis)
        device = Device.objects.create(nama=f'{nama_jenis}-01', jenis=jenis,
                                       merk='Qualitrol', lokasi='GI TELLO')
        m = Maintenance.objects.create(device=device, maintenance_type='Preventive',
                                       date=timezone.now(), description='uji')
        if dengan_detail:
            MaintenanceDFR.objects.create(
                maintenance=m,
                bay_feeder_1='PENYULANG TELLO 1', bay_feeder_2='PENYULANG TELLO 2',
                rasio_ct_1='400/5', rasio_pt_1='150000/100',
                suhu_ruangan='24.5', kelembaban='55',
                kartu_kontrol='Terisi', outdoor_panel='Bersih', indoor_panel='Kotor',
                tergrounding='Ya', type_dfr='SIM-Q', merk_dfr='Qualitrol', sn_dfr='QT-2024-771',
                kondisi_gps='Terhubung', kondisi_lcd='Normal', waktu_dfr='Sesuai',
                dfr_aktif='Ya', fisik_alarm='Ada Alarm', fungsi_rekaman='Normal',
                visual_5r='Sangat Baik', front_port_ip='10.10.20.5', rear_port_ip='10.10.20.6',
                conv_rx='Abnormal', ping_server_1='4', ping_dfr_1='2',
                software_config='Terdownload', v_input_power='110.4', v_backup='48.2',
                kapasitas_memory='512 GB', pmu_id='PMU-TELLO-01',
                catatan_khusus='Converter Rx abnormal.',
                bay1_dfr_v_r='150.0', bay1_dfr_i_r='121.0', bay1_dfr_hz='50.01',
                bay1_ied_v_r='149.0', bay2_dfr_v_r='150.5')
        return m

    def _data_ekspor(self, maintenance):
        from unittest.mock import patch

        rekam = {}

        def _rekam(data, output):
            rekam.update(data)
            output.write(b'%PDF-1.4 dummy')

        with patch('maintenance.pdf_weasy.build_pdf_weasy', _rekam):
            resp = self.client.get(reverse('export_maintenance_pdf', args=[maintenance.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        return rekam, resp

    def test_template_pdf_bukan_generic(self):
        from maintenance.pdf_weasy import _CTX_BUILDERS, _TEMPLATE_MAP

        for kind in self.JENIS:
            with self.subTest(jenis=kind):
                self.assertEqual(_TEMPLATE_MAP.get(kind), 'maintenance/pdf/dfr.html')
                self.assertIn(kind, _CTX_BUILDERS)

    def test_data_dfr_ikut_dikirim_ke_pdf(self):
        for kind in self.JENIS:
            with self.subTest(jenis=kind):
                m = self._maintenance(kind)
                data, _resp = self._data_ekspor(m)
                d = data.get('dfr') or {}
                self.assertEqual(data['device_kind'], kind)
                self.assertEqual(d.get('bay_feeder_1'), 'PENYULANG TELLO 1')
                self.assertEqual(d.get('sn_dfr'), 'QT-2024-771')
                self.assertEqual(d.get('pmu_id'), 'PMU-TELLO-01')
                self.assertEqual(d.get('bay1_dfr_v_r'), '150.0')
                self.assertEqual(d.get('bay1_dfr_hz'), '50.01')
                self.assertEqual(d.get('bay2_dfr_v_r'), '150.5')
                self.assertEqual(d.get('catatan_khusus'), 'Converter Rx abnormal.')
                self.assertEqual(d.get('fisik_alarm'), 'Ada Alarm')
                self.assertEqual(d.get('conv_rx'), 'Abnormal')

    def test_ekspor_tetap_jalan_tanpa_detail(self):
        m = self._maintenance('DFR', dengan_detail=False)
        data, _resp = self._data_ekspor(m)
        self.assertEqual(data.get('dfr'), {})

    def test_html_pdf_memuat_nilai_hasil_pemeliharaan(self):
        from django.template.loader import render_to_string

        from maintenance.pdf_weasy import (_CTX_BUILDERS, _TEMPLATE_MAP,
                                           _base_context)

        m = self._maintenance('DFR')
        data, _resp = self._data_ekspor(m)
        ctx = _base_context(data)
        _CTX_BUILDERS['DFR'](data, ctx)
        html = render_to_string(_TEMPLATE_MAP['DFR'], ctx)

        for nilai in ('PENYULANG TELLO 1', 'QT-2024-771', '10.10.20.5', 'PMU-TELLO-01',
                      '512 GB', '150.0', '50.01', 'Ada Alarm', 'Converter Rx abnormal.'):
            self.assertIn(nilai, html)

    def test_formulir_kosong_tetap_bisa_dicetak(self):
        from unittest.mock import patch

        m = self._maintenance('DFR', dengan_detail=False)
        with patch('maintenance.pdf_weasy.build_pdf_weasy',
                   lambda data, output: output.write(b'%PDF-1.4 dummy')):
            resp = self.client.get(reverse('blank_maintenance_pdf', args=[m.device.pk]))
        self.assertEqual(resp.status_code, 200)


class PdfTemplateCoverageTests(TestCase):
    """Setiap jenis perangkat yang punya form isian sendiri harus punya
    template PDF sendiri juga.

    Kalau tidak, `_TEMPLATE_MAP` diam-diam jatuh ke `generic.html` dan PDF-nya
    keluar berisi kop + Informasi Pemeliharaan saja — persis yang terjadi pada
    Rele Defense Scheme dan DFR. Tidak ada error, tidak ada log; satu-satunya
    yang menyadari adalah orang yang membuka hasil cetaknya.
    """

    def test_semua_jenis_berform_punya_template_pdf(self):
        from maintenance.pdf_weasy import _TEMPLATE_MAP
        from maintenance.views import DEVICE_FORM_MAP

        # kunci dicari dengan nama jenis yang sudah di-uppercase
        # (lihat _get_detail_form_config / export_maintenance_pdf)
        tanpa_template = sorted(
            jenis for jenis, (form, _tpl) in DEVICE_FORM_MAP.items()
            if form is not None and jenis.upper() not in _TEMPLATE_MAP
        )
        self.assertEqual(tanpa_template, [],
                         'jenis ini akan tercetak memakai generic.html: '
                         f'{tanpa_template}')

    def test_setiap_template_khusus_punya_pembangun_konteks(self):
        """Template khusus tanpa builder = tabelnya dirender kosong."""
        from maintenance.pdf_weasy import _CTX_BUILDERS, _TEMPLATE_MAP

        tanpa_builder = sorted(
            jenis for jenis, tpl in _TEMPLATE_MAP.items()
            if tpl != 'maintenance/pdf/generic.html' and jenis not in _CTX_BUILDERS
        )
        self.assertEqual(tanpa_builder, [])


class LaporanPemeliharaanPaginasiTests(TestCase):
    """Tabel detail Laporan Pemeliharaan harus dipotong per halaman.

    Sebelumnya seluruh baris satu periode dirender sekaligus — mode "bulan
    berjalan" menarik satu tahun penuh — sehingga halamannya lama sekali
    terbuka begitu data pemeliharaan menumpuk.
    """

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin_laporan', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)

        jenis = DeviceType.objects.create(name='RTU')
        device = Device.objects.create(nama='RTU-01', jenis=jenis,
                                       merk='SEL', lokasi='GI TELLO')
        # Jam sengaja dibuat BERBEDA tiap baris: kalau ordering queryset ikut
        # masuk GROUP BY, tiap datetime jadi kelompok sendiri dan ringkasannya
        # salah. Dengan timestamp kembar, bug itu tidak akan ketahuan.
        self.jumlah = 60
        for i in range(self.jumlah):
            Maintenance.objects.create(
                device=device, maintenance_type='Preventive',
                date=timezone.make_aware(
                    timezone.datetime(2026, 3, 1 + i % 28, 8, i % 60)),
                description=f'uji {i}',
                status='Done' if i % 2 == 0 else 'Open')

        # Bulan lain, untuk menguji ringkasan per bulan di mode YTD
        self.jumlah_februari = 7
        for i in range(self.jumlah_februari):
            Maintenance.objects.create(
                device=device, maintenance_type='Preventive',
                date=timezone.make_aware(timezone.datetime(2026, 2, 1 + i, 9, i)),
                description=f'feb {i}', status='Done')

    def _laporan(self, **params):
        params.setdefault('year', 2026)
        params.setdefault('month', 3)
        return self.client.get(reverse('maintenance_report'), params)

    def test_halaman_pertama_dipotong_50_baris(self):
        resp = self._laporan()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['maintenances']), BARIS_PER_HALAMAN)
        self.assertEqual(resp.context['paginator'].count, self.jumlah)
        self.assertContains(resp, 'page=2')          # navigasi halaman ikut dirender
        self.assertContains(resp, f'{self.jumlah} data')

    def test_halaman_kedua_berisi_sisanya(self):
        resp = self._laporan(page=2)
        self.assertEqual(len(resp.context['maintenances']),
                         self.jumlah - BARIS_PER_HALAMAN)
        self.assertEqual(resp.context['page_obj'].start_index(),
                         BARIS_PER_HALAMAN + 1)

    def test_ringkasan_tetap_menghitung_seluruh_periode(self):
        """Angka ringkasan bukan hanya baris yang tampil di halaman ini."""
        resp = self._laporan()
        self.assertEqual(resp.context['summary']['total'], self.jumlah)
        self.assertEqual(resp.context['summary']['done'], self.jumlah // 2)
        self.assertEqual(resp.context['summary']['open'], self.jumlah // 2)
        self.assertEqual(len(resp.context['by_type']), 1)   # satu jenis, satu baris
        self.assertEqual(resp.context['by_type'][0]['total'], self.jumlah)
        self.assertEqual(resp.context['by_type'][0]['done'], self.jumlah // 2)

    def test_tautan_halaman_mempertahankan_periode(self):
        """Querystring tanpa 'page' — kalau hilang, halaman 2 pindah periode."""
        resp = self._laporan(page=2)
        self.assertNotIn('page=', resp.context['querystring'])
        self.assertIn('month=3', resp.context['querystring'])
        self.assertIn('year=2026', resp.context['querystring'])

    def test_mode_ytd_juga_dipotong(self):
        resp = self._laporan(mode='ytd')
        self.assertEqual(len(resp.context['maintenances']), BARIS_PER_HALAMAN)
        self.assertEqual(resp.context['paginator'].count,
                         self.jumlah + self.jumlah_februari)

    def test_ringkasan_per_bulan_menghitung_seluruh_bulan(self):
        """Grafik tren YTD — angka per bulan, bukan per timestamp.

        Ordering queryset yang ikut masuk GROUP BY pernah membuat setiap
        datetime jadi kelompok sendiri, sehingga semua bulan terbaca 1.
        """
        resp = self._laporan(mode='ytd')
        per_bulan = {r['month_name']: r for r in resp.context['monthly_summary']}

        self.assertEqual(per_bulan['Februari']['total'], self.jumlah_februari)
        self.assertEqual(per_bulan['Februari']['done'], self.jumlah_februari)
        self.assertEqual(per_bulan['Maret']['total'], self.jumlah)
        self.assertEqual(per_bulan['Maret']['done'], self.jumlah // 2)
        self.assertEqual(per_bulan['Maret']['open'], self.jumlah // 2)
        self.assertEqual(per_bulan['Januari']['total'], 0)   # bulan tanpa data

        # Jumlah seluruh bulan harus sama dengan angka kartu ringkasan
        self.assertEqual(sum(r['total'] for r in resp.context['monthly_summary']),
                         resp.context['summary']['total'])


class TombolKembaliSemuaFormTests(TestCase):
    """Tombol Kembali harus benar di SETIAP template form per jenis perangkat.

    Ada 20 template form, dan dulu masing-masing menuliskan sendiri tujuan
    tombolnya. Sekarang semuanya meng-include partial yang sama; tes ini yang
    memastikan tidak ada satu pun template yang tertinggal — termasuk jenis
    yang jatuh ke maintenance_form.html generik.
    """

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin_kembali', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)

    def _device(self, nama_jenis):
        jenis, _ = DeviceType.objects.get_or_create(name=nama_jenis)
        return Device.objects.create(nama=f'{nama_jenis}-01', jenis=jenis,
                                     merk='SEL', lokasi='GI TELLO')

    def test_setiap_template_form_memakai_tombol_bersama(self):
        from maintenance.views import DEVICE_FORM_MAP

        jenis_diuji = ['JENIS TIDAK DIKENAL']          # → maintenance_form.html generik
        terlihat = set()
        for nama_jenis, (_form, template) in DEVICE_FORM_MAP.items():
            if template not in terlihat:               # satu jenis per template
                terlihat.add(template)
                jenis_diuji.append(nama_jenis)

        for nama_jenis in jenis_diuji:
            with self.subTest(jenis=nama_jenis):
                device = self._device(nama_jenis)
                url = reverse('maintenance_add_device', args=[device.pk])

                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, 'Kembali ke Perangkat')

                # Dibuka dari halaman lain → tombolnya ikut ke sana
                resp = self.client.get(url, {'dari': '/jadwal/'})
                self.assertContains(resp, 'Kembali ke Jadwal')
                self.assertContains(resp, 'name="dari" value="/jadwal/"')


class DaftarPemeliharaanPaginasiTests(TestCase):
    """Halaman "Semua Pemeliharaan" harus dipotong per halaman.

    Halaman ini memuat seluruh form HAR yang pernah dicatat; tanpa dipotong,
    ia makin lama makin berat seiring data menumpuk.
    """

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin_daftar', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)

        jenis = DeviceType.objects.create(name='RTU')
        self.device = Device.objects.create(nama='RTU-01', jenis=jenis,
                                            merk='SEL', lokasi='GI TELLO')
        self.lain = Device.objects.create(nama='RTU-02', jenis=jenis,
                                          merk='SEL', lokasi='GI LAIN')
        self.jumlah = 60
        for i in range(self.jumlah):
            Maintenance.objects.create(
                device=self.device if i % 2 else self.lain,
                maintenance_type='Preventive',
                date=timezone.make_aware(timezone.datetime(2026, 3, 1 + i % 28, 8, i % 60)),
                description=f'uji {i}', status='Open')
        self.url = reverse('maintenance_list')

    def test_halaman_pertama_dipotong_50_baris(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['maintenances']), BARIS_PER_HALAMAN)
        self.assertEqual(resp.context['paginator'].count, self.jumlah)

    def test_halaman_kedua_berisi_sisanya(self):
        resp = self.client.get(self.url, {'page': 2})
        self.assertEqual(len(resp.context['maintenances']),
                         self.jumlah - BARIS_PER_HALAMAN)

    def test_jumlah_record_menghitung_seluruh_hasil(self):
        """Angka "N Record Ditemukan" bukan panjang halaman ini."""
        resp = self.client.get(self.url)
        self.assertContains(resp, f'{self.jumlah} Record Ditemukan')

    def test_filter_ikut_terbawa_ke_halaman_berikutnya(self):
        resp = self.client.get(self.url, {'lokasi': 'GI TELLO', 'page': 2})
        self.assertNotIn('page=', resp.context['querystring'])
        self.assertIn('lokasi=GI+TELLO', resp.context['querystring'])

    def test_paginasi_menghormati_filter(self):
        resp = self.client.get(self.url, {'lokasi': 'GI TELLO'})
        self.assertEqual(resp.context['paginator'].count, self.jumlah // 2)


class AksiDaftarPemeliharaanTests(TestCase):
    """Kolom AKSI: Open → Tandai Selesai, Done → Preview PDF.

    Selama masih Open, PDF-nya belum final — yang dibutuhkan adalah
    menutupnya.
    """

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin_aksi', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)

        jenis = DeviceType.objects.create(name='RTU')
        self.device = Device.objects.create(nama='RTU-01', jenis=jenis,
                                            merk='SEL', lokasi='GI TELLO')
        self.url = reverse('maintenance_list')

    def _maintenance(self, status):
        return Maintenance.objects.create(
            device=self.device, maintenance_type='Preventive',
            date=timezone.make_aware(timezone.datetime(2026, 3, 10, 8, 0)),
            status=status, description='uji')

    def test_open_menampilkan_tandai_selesai_bukan_pdf(self):
        m = self._maintenance('Open')
        resp = self.client.get(self.url)
        self.assertContains(resp, reverse('maintenance_update_status', args=[m.pk]))
        self.assertNotContains(
            resp, reverse('export_maintenance_pdf', args=[m.pk]) + '?preview=1')

    def test_done_menampilkan_pdf_bukan_tandai_selesai(self):
        m = self._maintenance('Done')
        resp = self.client.get(self.url)
        self.assertContains(
            resp, reverse('export_maintenance_pdf', args=[m.pk]) + '?preview=1')
        self.assertNotContains(resp, reverse('maintenance_update_status', args=[m.pk]))

    def test_tandai_selesai_mengubah_status(self):
        m = self._maintenance('Open')
        resp = self.client.post(reverse('maintenance_update_status', args=[m.pk]),
                                {'status': 'Done', 'dari': self.url + '?page=1'})
        self.assertRedirects(resp, self.url + '?page=1')   # tetap di halaman asal
        m.refresh_from_db()
        self.assertEqual(m.status, 'Done')

    def test_tanpa_asal_tetap_ke_daftar(self):
        """Tombol lama di halaman detail tidak mengirim 'dari'."""
        m = self._maintenance('Open')
        resp = self.client.post(reverse('maintenance_update_status', args=[m.pk]),
                                {'status': 'Done'})
        self.assertRedirects(resp, self.url)

