"""Empat status operasi peralatan (devices/status_operasi.py): siapa yang masuk HAR rutin, dan
bahwa jadwal, inspeksi, Lead Measure, coverage, serta Health Index memakai aturan yang sama."""
import importlib
import io
import json
import re
import tempfile
from datetime import date
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from devices import status_operasi as so
from devices.management.commands.usulan_status_operasi import usulan
from devices.models import Branch, Device, DeviceLog, DeviceType, ItemBongkar, SiteLocation, UserProfile
from maintenance.models import Maintenance

GI = 'GI TELLO'


class _Data(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('uji_status', password='rahasia')
        profil, _ = UserProfile.objects.get_or_create(user=self.user)
        profil.role = 'technician'
        profil.force_password_change = False
        profil.save()
        self.client.force_login(self.user)
        self.jenis = DeviceType.objects.create(name='Radio')
        self.lokasi = SiteLocation.objects.create(nama=GI, latitude=-5.1, longitude=119.4)
        self.branch = Branch.objects.create(nama='UP2B')
        self.alat = {kode: self.buat(f'RADIO {kode}', status_operasi=kode) for kode in so.LABEL}
        self.di_gudang = self.buat('RADIO GUDANG')
        self.bongkar(self.di_gudang)
        self.har = {self.alat['operasi'].pk, self.alat['standby_on'].pk}

    def buat(self, nama, **kw):
        return Device.objects.create(**{'nama': nama, 'jenis': self.jenis, 'merk': 'X', 'lokasi': GI, **kw})

    @staticmethod
    def bongkar(device, tipe='perangkat', status='di_gudang'):
        return ItemBongkar.objects.create(device_asal=device, tipe=tipe, nama=device.nama,
                                          tanggal_bongkar=date(2026, 12, 1), status=status)

    def event(self, device, tipe, **kw):
        r = self.client.post(reverse('device_event_add', args=[device.pk]),
                             {'tipe': tipe, 'tanggal': '2026-12-20', **kw})
        self.assertEqual(r.status_code, 302)
        device.refresh_from_db()
        return device


class AturanTest(_Data):
    def test_hanya_operasi_dan_standby_on_masuk_har(self):
        self.assertEqual(set(so.masuk_har(Device.objects).values_list('pk', flat=True)), self.har)
        for d in Device.objects.all():
            self.assertEqual(d.masuk_har, d.pk in self.har, d.nama)

    def test_bongkar_komponen_atau_sudah_dipasang_kembali_tetap_masuk_har(self):
        d = self.alat['operasi']
        self.bongkar(d, tipe='komponen')
        self.bongkar(d, status='dipasang_kembali')
        self.assertTrue(d.masuk_har)
        self.assertIn(d.pk, so.masuk_har(Device.objects).values_list('pk', flat=True))
        self.bongkar(d, status='dibuang')
        self.assertFalse(d.masuk_har)

    def test_anotasi_dibongkar_sama_dan_tanpa_query_per_baris(self):
        with self.assertNumQueries(1):
            tanda = {d.pk: d.sudah_dibongkar for d in so.dengan_tanda_dibongkar(Device.objects.all())}
        self.assertEqual([pk for pk, ada in tanda.items() if ada], [self.di_gudang.pk])

    def test_setiap_status_punya_gaya(self):
        self.assertEqual(set(so.GAYA), set(so.LABEL))
        self.assertEqual([k for k, _ in Device.STATUS_CHOICES], list(so.LABEL))

    def test_baca_status(self):
        for teks, kode in (('Standby ON', 'standby_on'), ('standby-off', 'standby_off'), (' OPERASI ', 'operasi'),
                           ('tidak operasi', 'tidak_operasi'), ('aktif', None), ('', None), (None, None)):
            self.assertEqual(so.baca_status(teks), kode, teks)

    def test_template_tidak_menganggap_selain_operasi_sebagai_rusak(self):
        """Lencana dua keadaan (operasi / else merah) membuat Standby tampil "Tidak Operasi"."""
        pola = re.compile(r"status_operasi\s*={2,3}\s*'operasi'")
        akar = Path(settings.BASE_DIR)
        nakal = [str(p.relative_to(akar)) for app in ('devices', 'health_index', 'inspection', 'jadwal',
                                                      'maintenance', 'gudang', 'gangguan')
                 for p in (akar / app).rglob('*.html')
                 if p.name != 'device_public.html' and pola.search(p.read_text(encoding='utf-8'))]
        self.assertEqual(nakal, [])

    def test_migrasi_membetulkan_status_aktif(self):
        d = self.buat('RADIO SALAH', status_operasi='aktif')
        importlib.import_module('devices.migrations.0076_status_operasi_standby').betulkan_aktif(apps, None)
        d.refresh_from_db()
        self.assertEqual(d.status_operasi, 'operasi')


class PopulasiTest(_Data):
    """Semua fitur pemeliharaan menghitung populasi yang sama."""

    def test_jadwal(self):
        from jadwal.models import JadwalKunjungan
        kini = timezone.localtime()
        j = JadwalKunjungan.objects.create(lokasi=GI, bulan_rencana=kini.month, tahun_rencana=kini.year)
        Maintenance.objects.create(device=self.alat['standby_on'], maintenance_type='Preventive', date=kini)
        Maintenance.objects.create(device=self.alat['standby_off'], maintenance_type='Preventive', date=kini)
        p = j.get_progress()
        self.assertEqual((p['total'], p['selesai']), (2, 1))
        r = self.client.get(reverse('jadwal_detail', args=[j.pk]))
        self.assertEqual({x['device'].pk for x in r.context['device_data']}, self.har)
        self.assertEqual({d.pk for d in r.context['di_luar_har']},
                         {self.alat['standby_off'].pk, self.alat['tidak_operasi'].pk, self.di_gudang.pk})
        self.assertContains(r, '3 peralatan di lokasi ini tidak masuk pemeliharaan rutin')
        self.assertContains(r, 'Dibongkar')
        r = self.client.get(reverse('jadwal_list'))
        baris = [x for x in r.context['jadwal_data'] if x['jadwal'].pk == j.pk][0]
        self.assertEqual((baris['progress']['total'], baris['progress']['selesai']), (2, 1))

    def test_jadwal_di_dashboard_dan_pdf_sama(self):
        from unittest import mock
        from health_index.pdf_export import laporan_jadwal
        from jadwal.models import JadwalKunjungan
        kini = timezone.localtime()
        j = JadwalKunjungan.objects.create(lokasi=GI, bulan_rencana=kini.month, tahun_rencana=kini.year)
        for kode in ('standby_on', 'standby_off'):
            Maintenance.objects.create(device=self.alat[kode], maintenance_type='Preventive', date=kini)
        item = self.client.get(reverse('dashboard')).context['jadwal_terdekat'][0]
        self.assertEqual((item['progress']['total'], item['progress']['selesai']), (2, 1))
        tertulis, asli = [], laporan_jadwal._p
        with mock.patch.object(laporan_jadwal, '_p', side_effect=lambda t, *a, **k: tertulis.append(str(t)) or asli(t, *a, **k)):
            laporan_jadwal.generate_laporan_jadwal([j], tahun=kini.year)
        self.assertEqual([t for t in tertulis if t.startswith('RADIO')], ['RADIO operasi'])

    def test_selesai_semua_tidak_membuat_har_untuk_yang_dimatikan(self):
        from jadwal.models import JadwalKunjungan
        j = JadwalKunjungan.objects.create(lokasi=GI, bulan_rencana=12, tahun_rencana=2026)
        self.client.post(reverse('jadwal_selesai_semua', args=[j.pk]))
        self.assertEqual(set(Maintenance.objects.values_list('device_id', flat=True)), self.har)

    def test_inspeksi(self):
        from inspection.laporan import perangkat_operasi
        self.assertEqual(set(perangkat_operasi(Device.objects).values_list('pk', flat=True)), self.har)
        r = self.client.get(reverse('inspection_form', args=[self.alat['standby_off'].pk]))
        self.assertContains(r, 'Standby OFF', status_code=403)
        r = self.client.get(reverse('inspection_form', args=[self.di_gudang.pk]))
        self.assertContains(r, 'sudah dibongkar', status_code=403)
        r = self.client.get(reverse('inspection_device_list', args=[GI]))
        self.assertContains(r, 'Standby ON')
        self.assertNotContains(r, 'RADIO standby_off')

    def test_lead_measure(self):
        from lead_measure.umum import aset_dihitung
        self.assertEqual(set(aset_dihitung(Device.objects.all()).values_list('pk', flat=True)), self.har)

    def test_coverage(self):
        r = self.client.get(reverse('maintenance_coverage'))
        self.assertEqual([(x['lokasi'], x['total']) for x in r.context['lokasi_list']], [(GI, 2)])

    def test_rekap_ba_standby_tetap_normal(self):
        from maintenance.views import _ba_hitung
        r = _ba_hitung(['Radio'], 2026, 12)
        self.assertEqual((r['total'], r['normal'], r['tidak_normal']), (5, 4, 1))


class HealthIndexTest(_Data):
    def test_hanya_tidak_operasi_yang_memotong(self):
        from health_index.calculator import calculate_hi
        skor = {k: calculate_hi(d, save_snapshot=False)['score'] for k, d in self.alat.items()}
        self.assertEqual(skor['standby_on'], skor['operasi'])
        self.assertLess(skor['tidak_operasi'], skor['operasi'])

    def test_standby_off_tidak_dinilai_di_daftar(self):
        r = self.client.get(reverse('hi_list'))
        self.assertEqual(r.context['summary']['total'], 4)
        self.assertContains(r, '1 Standby OFF tidak dinilai')
        self.assertEqual(sum(self.client.get(reverse('dashboard')).context['hi_summary'].values()), 4)

    def test_rata_rata_peta_tanpa_standby_off(self):
        site = self.client.get(reverse('api_peta_jaringan')).json()['sites'][0]
        self.assertEqual(site['total_device'], 5)
        nilai = [d['hi_score'] for d in site['devices'] if d['status'] != 'standby_off']
        self.assertEqual(site['hi_avg'], round(sum(nilai) / len(nilai)))
        self.assertEqual({d['status_label'] for d in site['devices']}, set(so.LABEL.values()))

    def test_tidak_ditagih_har_kalau_di_luar_har(self):
        from health_index.calculator import calculate_hi, trigger_notifikasi
        from notifikasi.models import Notifikasi
        lama = timezone.now() - timezone.timedelta(days=900)
        for d in (self.alat['operasi'], self.alat['standby_off']):
            Maintenance.objects.create(device=d, maintenance_type='Preventive', date=lama, status='Done')
            hi = calculate_hi(d, save_snapshot=False)
            trigger_notifikasi(d, hi['score'], hi['score'], hi['kategori']['label'])
        self.assertEqual(set(Notifikasi.objects.filter(tipe='maintenance_overdue').values_list('device_id', flat=True)),
                         {self.alat['operasi'].pk})


class PembongkaranTest(_Data):
    def test_status_mengikuti_alasan(self):
        for alasan, status in (('rusak', 'tidak_operasi'), ('kinerja', 'tidak_operasi'), ('lifetime', 'standby_off'),
                               ('improvement', 'standby_off'), ('lainnya', 'standby_off')):
            d = self.event(self.buat(f'ALAT {alasan}'), 'pembongkaran', pembongkaran_tipe='perangkat',
                           bongkar_alasan=alasan, bongkar_branch_id=self.branch.pk)
            self.assertEqual((d.status_operasi, d.lokasi, d.masuk_har), (status, 'Gudang UP2B', False), alasan)
            log = DeviceLog.objects.filter(device=d, aksi='edit').first()
            self.assertIn(so.LABEL[status], json.dumps(log.perubahan))

    def test_bongkar_komponen_tidak_mengubah_status(self):
        d = self.event(self.alat['operasi'], 'pembongkaran', pembongkaran_tipe='komponen',
                       bongkar_alasan='rusak', komponen='PSU')
        self.assertEqual((d.status_operasi, d.lokasi, d.masuk_har), ('operasi', GI, True))

    def test_pasang_kembali_dari_detail(self):
        d = self.alat['tidak_operasi']
        self.bongkar(d)                       # tercatat dua kali
        item = self.bongkar(d)
        self.event(d, 'pemasangan', item_bongkar_id=item.pk)
        self.assertEqual((d.status_operasi, d.masuk_har), ('operasi', True))

    def test_pasang_kembali_dari_gudang(self):
        d = self.alat['standby_off']
        item = self.bongkar(d)
        self.client.post(reverse('gudang:bongkar_pasang_kembali', args=[item.pk]), {'lokasi_baru': 'GI MAROS'})
        d.refresh_from_db()
        self.assertEqual((d.status_operasi, d.lokasi, d.masuk_har), ('operasi', 'GI MAROS', True))

    def test_pasang_kembali_komponen_tidak_menyalakan_perangkat(self):
        d = self.alat['standby_off']
        item = self.bongkar(d, tipe='komponen')
        self.client.post(reverse('gudang:bongkar_pasang_kembali', args=[item.pk]), {})
        d.refresh_from_db()
        self.assertEqual(d.status_operasi, 'standby_off')

    def test_penggantian_perangkat(self):
        lama = self.event(self.alat['operasi'], 'penggantian_perangkat', alasan_penggantian='improvement',
                          pp_nama='RADIO BARU', branch_id=self.branch.pk)
        self.assertEqual((lama.status_operasi, lama.masuk_har), ('standby_off', False))
        baru = Device.objects.get(nama='RADIO BARU')
        self.assertEqual((baru.status_operasi, baru.masuk_har), ('operasi', True))


class HalamanTest(_Data):
    def test_dashboard_menghitung_keempat_status(self):
        r = self.client.get(reverse('dashboard'))
        self.assertEqual({s['kode']: s['jumlah'] for s in r.context['status_perangkat']},
                         {'operasi': 2, 'standby_on': 1, 'standby_off': 1, 'tidak_operasi': 1})
        self.assertEqual(sum(s['jumlah'] for s in r.context['status_perangkat']), r.context['total_devices'])
        for label in so.LABEL.values():
            self.assertContains(r, label)
        self.assertNotContains(r, '{% comment')

    def test_tautan_dashboard_menyaring_daftar(self):
        r = self.client.get(reverse('device_list'), {'_filter': 1, 'asset': 'UP2B', 'status_operasi': 'standby_on'})
        self.assertEqual([d.pk for d in r.context['page_obj']], [self.alat['standby_on'].pk])
        self.assertContains(r, '<option value="standby_on" selected>Standby ON</option>', html=True)

    def test_daftar_menandai_yang_dibongkar(self):
        r = self.client.get(reverse('device_list'), {'_filter': 1})
        self.assertContains(r, '>Dibongkar</span>'.replace('>', '</i>', 1), count=1)

    def test_distribusi_jenis(self):
        r = self.client.get(reverse('distribusi_jenis'))
        self.assertEqual(r.context['jenis_data'][0]['total'], 5)
        r = self.client.get(reverse('distribusi_jenis_detail', args=[self.jenis.pk]))
        self.assertEqual(sum(s['jumlah'] for s in r.context['status_perangkat']), 5)
        self.assertEqual(r.context['pct_operasi'], 40)

    def test_detail_form_dan_pencarian(self):
        for kode, d in self.alat.items():
            self.assertContains(self.client.get(reverse('device_view', args=[d.pk])), so.LABEL[kode])
        r = self.client.get(reverse('device_edit', args=[self.alat['standby_on'].pk]))
        self.assertContains(r, '<option value="standby_on" selected>Standby ON</option>', html=True)
        self.assertContains(r, 'tidak masuk pemeliharaan rutin')
        self.assertContains(self.client.get(reverse('global_search'), {'q': 'RADIO'}), 'Standby OFF')
        hasil = self.client.get(reverse('global_search_api'), {'q': 'standby_off'}).json()['results']
        self.assertEqual((hasil[0]['status_label'], hasil[0]['status_warna']), ('Standby OFF', '#94a3b8'))

    def test_halaman_publik(self):
        for kode, kelas in (('operasi', 'operasi'), ('standby_on', 'standby-on'), ('standby_off', 'standby-off'),
                            ('tidak_operasi', 'tidak')):
            d = self.alat[kode]
            Device.objects.filter(pk=d.pk).update(public_token=f'token-{kode}')
            r = self.client.get(reverse('device_public', args=[f'token-{kode}']))
            self.assertContains(r, f'<div class="status-header {kelas}">')

    def test_form_pemeliharaan_memperingatkan_tapi_tidak_mengunci(self):
        for kode, d in self.alat.items():
            r = self.client.get(reverse('maintenance_add_device', args=[d.pk]))
            cek = self.assertNotContains if d.masuk_har else self.assertContains
            cek(r, 'jadi tidak masuk pemeliharaan rutin')
        r = self.client.get(reverse('maintenance_add_device', args=[self.di_gudang.pk]))
        self.assertContains(r, 'belum dipasang kembali')


@override_settings(API_KEY='kunci-uji')
class ApiTest(_Data):
    def kirim(self, **kw):
        data = {'nama': 'RADIO API', 'jenis': 'Radio', 'merk': 'X', 'lokasi': GI, 'ip_address': '10.0.0.9', **kw}
        r = self.client.post(reverse('api:devices'),
                             json.dumps(data), content_type='application/json', HTTP_X_API_KEY='kunci-uji')
        self.assertIn(r.status_code, (200, 201), r.content)
        return Device.objects.get(ip_address='10.0.0.9').status_operasi

    def test_upsert(self):
        self.assertEqual(self.kirim(), 'operasi')
        self.assertEqual(self.kirim(status_operasi='Standby OFF'), 'standby_off')
        self.assertEqual(self.kirim(), 'standby_off')                       # tidak dikirim = tidak diubah
        self.assertEqual(self.kirim(status_operasi='entah'), 'standby_off')


class UsulanTest(_Data):
    def test_usulan_dari_keterangan(self):
        for ket, kode in (('HDD RUSAK', 'tidak_operasi'), ('Rusak, posisi OFF', 'tidak_operasi'),
                          ('KONDISI OFF', 'standby_off'), ('SPARE', 'standby_off'), ('TIDAK TERPAKAI', 'standby_off'),
                          ('RELE SUDAH DILEPAS', 'dibongkar'), ('Stand by', ''), ('Mux bawah', ''), ('', ''), (None, '')):
            self.assertEqual(usulan(ket)[0], kode, ket)

    def test_command_hanya_membaca(self):
        from openpyxl import load_workbook
        Device.objects.filter(pk=self.alat['tidak_operasi'].pk).update(keterangan='=KONDISI OFF')
        sebelum = list(Device.objects.order_by('pk').values_list('pk', 'status_operasi', 'keterangan'))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'u.xlsx'
            call_command('usulan_status_operasi', keluar=str(p), stdout=io.StringIO())
            wb = load_workbook(p)
            baris = list(wb.active.iter_rows(min_row=2))
            wb.close()
        self.assertEqual([(b[3].value, b[7].value) for b in baris], [('RADIO tidak_operasi', 'Standby OFF')])
        self.assertEqual(baris[0][5].data_type, 's')
        self.assertEqual(list(Device.objects.order_by('pk').values_list('pk', 'status_operasi', 'keterangan')), sebelum)
