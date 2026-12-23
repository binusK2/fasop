"""Pemeliharaan relay mengikuti formulir baku OPS.18 menurut sensing-nya.

Yang dijaga: lembar dipilih dari Sensing Relay di data peralatan (dua sensing =
dua lembar), form = halaman lihat = PDF, dan laporan yang sudah ada tetap tampil
di form tempat ia dulu diisi walau sensing peralatannya kemudian diubah.
"""
import re
from importlib import import_module
from unittest.mock import patch

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from devices.device_schema import DEVICE_SCHEMA
from devices.models import Device, DeviceType, UserProfile

from . import formulir_relay
from .forms import FORM_LEMBAR_RELAY, LembarRelayForms
from .models import (Maintenance, MaintenanceFrequencyRelay, MaintenanceMasterTrip,
                     MaintenanceRelayArus, MaintenanceRelayTegangan)

RDS = 'RELE DEFENSE SCHEME'

_KEPALA = ['No. Dokumen', 'Revisi', 'Halaman', 'Visual Inspection', 'Healthy']
_KAKI = ['Mengetahui,', 'Pelaksana Pemeliharaan', 'Asisten Manager Fasilitas Operasi']
_UKUR_V = ['V An', 'V Bn', 'V Cn', 'V AB', 'V BC', 'V AC', 'Frekuensi']
_INFO = ['Lokasi / Tanggal', 'Merek', 'Rasio VT', 'Type']
_CATATAN = ['Setting AUX RL/BO', 'Catatan/Saran Perbaikan', '*Supply DC', '*Selector',
            '*coret yang tidak perlu']
_COMMON = ['Common Positif RL ( Belakang RELE )', 'RL/DO', 'Common Negative ( Selektor Switch )', 'Tahap']

# Label formulir kertas, urut dari atas ke bawah (kiri lalu kanan).
URUTAN_KERTAS = {
    'frekuensi': ['FORM PEMELIHARAAN FREQUENCY RELAY', 'FR.01-OPS.18', *_KEPALA[3:],
                  'Frek out of range', 'Alarm', 'Measurement', *_UKUR_V, *_INFO, '*Vblock', 'No. Seri',
                  'Target', 'TRAFO', 'LINE', 'Fungsi*', 'UFLS', 'ISLAND', 'OFGS', 'Posisi Selektor',
                  'Setting Relay', 'F1 / T1', 'F7 / T7', *_COMMON, *_CATATAN, *_KAKI],
    'tegangan': ['FORM PEMELIHARAAN VOLTAGE RELAY', 'FR.04-OPS.18', *_KEPALA[3:],
                 'Frek out of range', 'Alarm', 'Measurement', *_UKUR_V, *_INFO, 'No. Seri',
                 'Target', 'TRAFO', 'LINE', 'Fungsi*', 'UVLS', 'OVLS', 'OVTS', 'Posisi Selektor',
                 'Setting Relay', 'V &lt;', 'V &lt;&lt;', 'V &gt;', 'V &gt;&gt;', 'F &lt;', 'F &lt;&lt;',
                 'F &gt;', *_COMMON, *_CATATAN, *_KAKI],
    'arus': ['FORM PEMELIHARAAN CURRENT RELAY', 'FR.03-OPS.18', *_KEPALA[3:],
             'Goose', 'Alarm', 'Measurement', 'I A', 'I B', 'I C', 'V A', 'V B', 'V C', 'Frekuensi',
             *_INFO, 'Rasio CT', 'No. Seri', 'Target', 'TRAFO', 'PENYULANG', 'Fungsi*', 'OLS', 'OGS',
             'UPLS', 'Posisi Selektor', 'Setting Relay', 'I &gt;', 'I &gt;&gt;', 'Under Power',
             'Over Power', *_COMMON, 'Setting AUX RL/BO', 'RL/DO',
             'STATUS KESIAPAN DEVICE &amp; SINYAL TRIP PADA TARGET', 'TEST COMM', 'Device 1', 'Device 6',
             'Catatan/Saran Perbaikan', '*coret yang tidak perlu', *_KAKI],
}


class DefinisiTests(SimpleTestCase):

    def test_pilihan_di_data_peralatan_sama_dengan_formulir(self):
        semua_skema = [s for f in formulir_relay.FORMULIR.values() for s in f.skema]
        for jenis in (RDS, 'UFLS'):
            skema = {f['key']: f.get('options') for f in DEVICE_SCHEMA[jenis]}
            self.assertEqual(skema['sensing_relay'], list(formulir_relay.PILIHAN_SENSING))
            self.assertCountEqual(skema['skema_relay'], semua_skema)

    def test_setiap_kolom_tergambar_di_lembarnya(self):
        """Kolom yang tidak digambar akan diam-diam dikosongkan saat edit."""
        for kode, form_class in FORM_LEMBAR_RELAY.items():
            form = form_class(prefix=kode, device=Device(nama='X'))
            html = render_to_string('maintenance/_relay_kertas.html',
                                    {'r': formulir_relay.susun(kode, form=form, utama=False)})
            for nama in form.fields:
                with self.subTest(lembar=kode, kolom=nama):
                    self.assertIn(f'name="{kode}-{nama}"', html)

    def test_pisah_fungsi(self):
        self.assertEqual(formulir_relay.pisah('OLS / UPLS'), ['OLS', 'UPLS'])
        self.assertEqual(formulir_relay.pisah('UFR ISLAND'), ['ISLAND'])
        self.assertEqual(formulir_relay.pisah(''), [])


class _Dasar(TestCase):

    def setUp(self):
        self.user = User.objects.create_superuser(username='uji_relay', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'asisten_manager'
        profil.display_name = 'Nama Asisten Manager'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)

    def _device(self, jenis=RDS, sensing=(), skema=(), **ubah):
        jenis, _ = DeviceType.objects.get_or_create(name=jenis)
        return Device.objects.create(**{
            'nama': 'RELAY UJI', 'jenis': jenis, 'merk': 'SEL', 'type': '451', 'serial_number': 'SN-77',
            'lokasi': 'GI TELLO',
            'spesifikasi': {'sensing_relay': list(sensing), 'skema_relay': list(skema)}, **ubah})

    def _isian(self, *kode, **ubah):
        return {'date': '2026-12-22T08:30', 'maintenance_type': 'Preventive', 'status': 'Open',
                'description': 'uji', 'pelaksana_names': '["Andi", "Budi"]',
                'lembar_relay': ','.join(kode), **ubah}

    def _tambah(self, device, *kode, **ubah):
        resp = self.client.post(reverse('maintenance_add_device', args=[device.pk]),
                                self._isian(*kode, **ubah))
        self.assertEqual(resp.status_code, 302, resp.context and resp.context['detail_form'].forms[0].errors)
        return Maintenance.objects.get(device=device)

    def _laporan(self, device, model, **isi):
        m = Maintenance.objects.create(device=device, maintenance_type='Preventive', description='lama',
                                       date=timezone.now(), pelaksana_names=['Citra'])
        model.objects.create(maintenance=m, **isi)
        return m

    def _html_pdf(self, maintenance=None, device=None):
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
        """[(kode, potongan HTML lembarnya)] tanpa <script>/<style>."""
        html = re.sub(r'<(script|style)\b.*?</\1>', '', html, flags=re.S)
        bagian = re.split(r'data-lembar="(\w+)"', html)
        return list(zip(bagian[1::2], bagian[2::2]))

    def _kode(self, html):
        return [k for k, _ in self._lembar(html)]

    def _buka(self, nama, obj):
        resp = self.client.get(reverse(nama, args=[obj.pk]))
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def _teks(self, html):
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html))


class PemilihanLembarTests(_Dasar):

    def test_sensing_menentukan_lembar(self):
        for sensing, kode in ((['Frekuensi'], ['frekuensi']), (['Tegangan'], ['tegangan']),
                              (['Arus'], ['arus']), (['Arus', 'Tegangan'], ['tegangan', 'arus'])):
            d = self._device(sensing=sensing)
            with self.subTest(sensing=sensing):
                self.assertEqual(self._kode(self._buka('maintenance_add_device', d)), kode)
                self.assertEqual(self._kode(self._html_pdf(device=d)), kode)

    def test_sensing_kosong_tetap_form_lama(self):
        for spek in ({}, {'sensing_relay': []}, None):
            d = self._device(spesifikasi=spek)
            resp = self.client.get(reverse('maintenance_add_device', args=[d.pk]))
            self.assertTemplateUsed(resp, 'maintenance/master_trip_form.html')
            self.assertContains(resp, 'Sensing Relay')
            self.assertContains(resp, reverse('device_edit', args=[d.pk]))

    def test_ufls_tanpa_isian_sensing_tetap_frekuensi(self):
        d = self._device('UFLS', spesifikasi={})
        self.assertEqual(self._kode(self._buka('maintenance_add_device', d)), ['frekuensi'])

    def test_master_trip_tidak_terpengaruh(self):
        d = self._device('MASTER TRIP', sensing=['Arus'])
        resp = self.client.get(reverse('maintenance_add_device', args=[d.pk]))
        self.assertTemplateUsed(resp, 'maintenance/master_trip_form.html')
        self.assertNotContains(resp, 'Sensing Relay')

    def test_isian_awal_dari_data_peralatan(self):
        d = self._device(sensing=['Arus'], skema=['OLS', 'UPLS'])
        form = LembarRelayForms(['arus'], d).forms[0]
        self.assertEqual([form.initial[k] for k in ('merek', 'tipe', 'no_seri', 'fungsi')],
                         ['SEL', '451', 'SN-77', 'OLS / UPLS'])
        html = self._buka('maintenance_add_device', d)
        for skema, dicentang in (('OLS', True), ('OGS', False), ('UPLS', True)):
            kotak = re.search(rf'<input type="checkbox" name="arus-fungsi" value="{skema}"([^>]*)>', html)
            self.assertEqual(' checked' in kotak[1], dicentang, skema)


class SusunanTests(_Dasar):

    def test_form_lihat_dan_pdf_seurutan_kertas(self):
        for f in formulir_relay.FORMULIR.values():
            d = self._device(sensing=[f.label])
            m = self._laporan(d, f.model)
            halaman = {'form baru': self._buka('maintenance_add_device', d),
                       'form edit': self._buka('maintenance_edit', m),
                       'lihat': self._buka('maintenance_view', m),
                       'pdf': self._html_pdf(m), 'pdf kosong': self._html_pdf(device=d)}
            for nama, html in halaman.items():
                with self.subTest(lembar=f.kode, halaman=nama):
                    (kode, lembar), = self._lembar(html)
                    self.assertEqual(kode, f.kode)
                    posisi = 0
                    for label in URUTAN_KERTAS[f.kode]:
                        ketemu = lembar.find(label, posisi)
                        self.assertGreaterEqual(ketemu, 0, f'"{label}" tidak ada / salah urutan')
                        posisi = ketemu + len(label)
                    for sisa in ('{#', '#}', '{%', '{{', 'None', 'SPV', 'Operator Gardu'):
                        self.assertNotIn(sisa, lembar)


class SimpanTests(_Dasar):

    ARUS = {'arus-healthy': 'Normal', 'arus-goose_ket': 'Putus', 'arus-i_a': '312', 'arus-v_c': '20,1',
            'arus-rasio_ct': '2000', 'arus-rasio_ct_sek': '1', 'arus-fungsi': ['UPLS', 'OLS'],
            'arus-target_proteksi': ['PENYULANG'], 'arus-target12': 'P KIMA 3', 'arus-selektor12': 'ON',
            'arus-set1_nilai': '1200', 'arus-set1_waktu': '0.5', 'arus-set5_label': 'I >>>',
            'arus-set5_nilai': '1500', 'arus-p7_rl': 'RL7', 'arus-n7_pin': 'X9', 'arus-aux6_led': 'LED6',
            'arus-dev6_jenis': 'RELE', 'arus-dev6_gi': 'GI DAYA', 'arus-dev6_ready': 'READY',
            'arus-dev6_comm': 'NOT', 'arus-catatan': 'Catatan arus'}

    def test_simpan_lihat_edit_dan_cetak(self):
        d = self._device(sensing=['Arus'])
        m = self._tambah(d, 'arus', **self.ARUS)
        detail = m.maintenancerelayarus
        self.assertEqual((detail.goose, detail.goose_ket, detail.alarm), ('Abnormal', 'Putus', ''))
        self.assertEqual((detail.fungsi, detail.target_proteksi), ('OLS / UPLS', 'PENYULANG'))
        for html in (self._buka('maintenance_view', m), self._html_pdf(m)):
            teks = self._teks(self._lembar(html)[0][1])
            for isi in ('312', '20,1', '2000', 'P KIMA 3', '1200', 'I &gt;&gt;&gt;', '1500', 'RL7', 'X9',
                        'LED6', 'GI DAYA', 'Putus', 'Catatan arus', '1. Andi', '2. Budi',
                        'GI TELLO / Selasa, 22 Desember 2026 / 08:30 WITA'):
                self.assertIn(isi, teks)
        # Edit: yang terkirim kosong benar-benar jadi kosong, barisnya tetap satu.
        resp = self.client.post(reverse('maintenance_edit', args=[m.pk]),
                                self._isian('arus', **{'arus-i_a': '300'}))
        self.assertEqual(resp.status_code, 302)
        detail = MaintenanceRelayArus.objects.get(maintenance=m)
        self.assertEqual((detail.i_a, detail.healthy, detail.fungsi), ('300', '', ''))

    def test_dua_sensing_dua_lembar_satu_laporan(self):
        d = self._device(nama='OLS-UVLS IBT #1', sensing=['Arus', 'Tegangan'], skema=['OLS', 'UVLS'])
        form = self._buka('maintenance_add_device', d)
        self.assertEqual(form.count('name="date"'), 1)
        self.assertEqual(form.count('name="pelaksana_names"'), 1)
        m = self._tambah(d, 'tegangan', 'arus', **self.ARUS,
                         **{'tegangan-v_an': '86,7', 'tegangan-set1_nilai': '135', 'tegangan-fungsi': ['UVLS'],
                            'tegangan-catatan': 'Catatan tegangan'})
        self.assertEqual((m.maintenancerelaytegangan.set1_nilai, m.maintenancerelayarus.set1_nilai),
                         ('135', '1200'))
        for html in (self._buka('maintenance_view', m), self._html_pdf(m)):
            (k1, tegangan), (k2, arus) = self._lembar(html)
            self.assertEqual((k1, k2), ('tegangan', 'arus'))
            self.assertIn('Catatan tegangan', tegangan)
            self.assertNotIn('Catatan tegangan', arus)
            self.assertIn('Catatan arus', arus)
            for lembar in (tegangan, arus):
                self.assertIn('Andi', lembar)
        self.assertEqual(self._html_pdf(m).count('class="halaman"'), 2)

    def test_isian_salah_tidak_menyimpan_apa_pun(self):
        d = self._device('UFLS')
        resp = self.client.post(reverse('maintenance_add_device', args=[d.pk]),
                                self._isian('frekuensi', **{'frekuensi-f1_hz': 'abc', 'frekuensi-v_an': '86'}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Belum tersimpan')
        self.assertContains(resp, 'value="86"')
        self.assertFalse(Maintenance.objects.exists())

    def test_sensing_berubah_saat_form_terbuka_ditolak(self):
        """Isian lembar arus yang tiba setelah sensing-nya jadi Tegangan."""
        d = self._device(sensing=['Tegangan'])
        resp = self.client.post(reverse('maintenance_add_device', args=[d.pk]),
                                self._isian('arus', **self.ARUS))
        self.assertContains(resp, 'Sensing relay di data peralatan berubah')
        self.assertFalse(Maintenance.objects.exists())


class LaporanLamaTests(_Dasar):

    FREKUENSI = dict(healthy='Normal', alarm='Abnormal', fungsi='CDSAS', target_proteksi='TRAFO',
                     rasio_vt='20000', rasio_vt_sek='110', v_an='11.8', target_v_an='BILI-BILI #2',
                     target_frekuensi='EXPRESS', f1_hz='49.10', f1_s='0.20', f7_neg_pin='N7',
                     aux7_led='L7', supply_dc='110 VDC', selektor='Tahap 3', catatan='catatan lama')

    def test_laporan_frekuensi_lama_tetap_terbaca(self):
        m = self._laporan(self._device('UFLS', spesifikasi={}), MaintenanceFrequencyRelay, **self.FREKUENSI)
        for html in (self._buka('maintenance_view', m), self._html_pdf(m)):
            teks = self._teks(self._lembar(html)[0][1])
            for isi in ('CDSAS', '20000', '110', '11.8', 'BILI-BILI #2', 'EXPRESS', '49.10', '0.20', 'N7',
                        'L7', '110 VDC', 'Tahap 3', 'catatan lama', 'SEL', '451', 'SN-77'):
                self.assertIn(isi, teks)

    def test_simpan_ulang_laporan_lama_tidak_mengubah_isinya(self):
        m = self._laporan(self._device('UFLS', spesifikasi={}), MaintenanceFrequencyRelay, **self.FREKUENSI)
        form = LembarRelayForms(['frekuensi'], m.device, maintenance=m).forms[0]
        data = {form[n].html_name: form[n].value() for n in form.fields if form[n].value()}
        resp = self.client.post(reverse('maintenance_edit', args=[m.pk]), self._isian('frekuensi', **data))
        self.assertEqual(resp.status_code, 302)
        detail = MaintenanceFrequencyRelay.objects.get(maintenance=m)
        for nama, nilai in self.FREKUENSI.items():
            self.assertEqual(str(getattr(detail, nama)), nilai, nama)

    def test_laporan_form_master_trip_tetap_di_form_itu(self):
        """Rele Defense Scheme yang sudah di-HAR sebelum sensing-nya diisi."""
        d = self._device(sensing=['Arus'])
        m = self._laporan(d, MaintenanceMasterTrip, merek='SEL', i_a='99.9')
        resp = self.client.get(reverse('maintenance_edit', args=[m.pk]))
        self.assertTemplateUsed(resp, 'maintenance/master_trip_form.html')
        self.assertContains(resp, '99.9')
        lihat = self._buka('maintenance_view', m)
        self.assertEqual(self._kode(lihat), [])
        self.assertIn('99.9', lihat)
        pdf = self._html_pdf(m)
        self.assertEqual(self._kode(pdf), [])
        self.assertIn('99.9', pdf)

    def test_sensing_diganti_lembar_tersimpan_tetap_ada(self):
        d = self._device(sensing=['Tegangan'])
        m = self._laporan(d, MaintenanceRelayTegangan, v_an='86.5')
        d.spesifikasi = {'sensing_relay': ['Arus']}
        d.save()
        self.assertEqual(self._kode(self._buka('maintenance_view', m)), ['tegangan'])
        self.assertEqual(self._kode(self._html_pdf(m)), ['tegangan'])
        self.assertEqual(self._kode(self._buka('maintenance_edit', m)), ['tegangan', 'arus'])


class IsiAwalSensingTests(TestCase):

    def test_dari_nama(self):
        dari_nama = import_module('devices.migrations.0078_isi_sensing_relay').dari_nama
        for nama, hasil in {
            'UFR ISLAND GI MAROS': (['Frekuensi'], ['ISLAND']),
            'UFLS ISLAND EXP #6': (['Frekuensi'], ['UFLS', 'ISLAND']),
            'OFGS GI BAKARU': (['Frekuensi'], ['OFGS']),
            'UVLS #1 GI TELLO 30 kV': (['Tegangan'], ['UVLS']),
            'OVTS GI RAHA': (['Tegangan'], ['OVTS']),
            'OLS #1 GI POSO': (['Arus'], ['OLS']),
            'UPLS #2 GI POSO': (['Arus'], ['UPLS']),
            'OLS-UVLS IBT #1 GI PUUWATU 150': (['Tegangan', 'Arus'], ['OLS', 'UVLS']),
            # Belum diputuskan: jangan ditebak.
            'ADS GI KASIPUTE': ([], []), 'CDSAS GI TALLO LAMA': ([], []),
            'RL1 OVTS LINE 1 BUNGKU - KODAL': ([], []), 'UVRS GI BULUKUMBA': ([], []), '': ([], []),
        }.items():
            with self.subTest(nama=nama):
                self.assertEqual(dari_nama(nama), hasil)

    def test_isian_yang_sudah_ada_tidak_ditimpa(self):
        from django.apps import apps
        rds = DeviceType.objects.get_or_create(name=RDS)[0]
        ufls = DeviceType.objects.get_or_create(name='UFLS')[0]
        buat = lambda nama, jenis, spek: Device.objects.create(nama=nama, jenis=jenis, lokasi='X', spesifikasi=spek)
        ols = buat('OLS A', rds, {'bay': 'TRAFO 1'})
        diisi = buat('OLS B', rds, {'sensing_relay': ['Tegangan']})
        ads = buat('ADS C', rds, None)
        ufr = buat('UFR 1 GI DAYA', ufls, {})
        import_module('devices.migrations.0078_isi_sensing_relay').isi(apps, None)
        for d in (ols, diisi, ads, ufr):
            d.refresh_from_db()
        self.assertEqual(ols.spesifikasi, {'bay': 'TRAFO 1', 'sensing_relay': ['Arus'], 'skema_relay': ['OLS']})
        self.assertEqual(diisi.spesifikasi, {'sensing_relay': ['Tegangan']})
        self.assertFalse(ads.spesifikasi)
        self.assertEqual(ufr.spesifikasi, {'sensing_relay': ['Frekuensi'], 'skema_relay': ['UFLS']})
