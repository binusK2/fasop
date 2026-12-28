"""Tes Kesiapan Fasilitas Operasi: tombol Snapshot / Muat dari Aset ada di kepala
tabelnya masing-masing (bukan dikumpulkan di kepala laporan), hanya mengisi
tabel itu, dan hasilnya tampil di tabel yang tombolnya ditekan."""
import re
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from devices.models import Device, DeviceType, UserProfile
from device_mon.models import RTU, ZabbixGroup, ZabbixHost, ZabbixInstance

from . import kesiapan_monitor
from .models import SEKSI_CHOICES, KesiapanFasilitas, KesiapanItem

# Seksi → endpoint tombol RTU / muat dari aset. Ditulis ulang di sini (tidak diambil dari
# views) supaya tes tidak memercayai kode yang sedang diujinya.
URL_AKSI = {
    'remote_station':  'kesiapan_snapshot_rtu',
    'master_station':  'kesiapan_muat_master_station',
    'catu_daya':       'kesiapan_muat_catu_daya',
    'proteksi_sistem': 'kesiapan_muat_dfr',
}

# Seksi yang punya tombol Snapshot Device Monitor.
SEKSI_SNAPSHOT = ('master_station', 'telekomunikasi', 'catu_daya', 'proteksi_sistem')

AWAL_KARTU = '<div class="card mb-4" id="seksi-'


def _user(username, role, superuser=False):
    if superuser:
        u = User.objects.create_superuser(username, f'{username}@contoh.id', 'rahasia-tes-123')
    else:
        u = User.objects.create_user(username, f'{username}@contoh.id', 'rahasia-tes-123')
    p, _ = UserProfile.objects.get_or_create(user=u)
    p.role = role
    p.force_password_change = False
    p.save()
    return User.objects.get(pk=u.pk)


def _pecah(html):
    """(kepala laporan, {seksi: HTML kartu seksi itu})."""
    potong = re.split(r'(?=' + re.escape(AWAL_KARTU) + ')', html)
    blok = {}
    for p in potong[1:]:
        key = re.match(re.escape(AWAL_KARTU) + r'([a-z_]+)"', p).group(1)
        blok[key] = p
    return potong[0], blok


def _jumlah_per_seksi(report):
    return {
        key: KesiapanItem.objects.filter(kesiapan=report, seksi=key).count()
        for key, _ in SEKSI_CHOICES
    }


class TombolPerTabelTest(TestCase):

    def setUp(self):
        self.teknisi = _user('teknisi', 'technician')
        self.report = KesiapanFasilitas.objects.create(
            judul='Kesiapan Uji', pelaksana=self.teknisi,
        )
        self.url_detail = reverse('kesiapan_detail', kwargs={'pk': self.report.pk})

    def _url(self, seksi):
        return reverse(URL_AKSI[seksi], kwargs={'pk': self.report.pk})

    def _url_snapshot(self, seksi):
        return reverse('kesiapan_snapshot_monitor',
                       kwargs={'pk': self.report.pk, 'seksi': seksi})

    def _halaman(self, user):
        self.client.force_login(user)
        resp = self.client.get(self.url_detail)
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_tiap_tabel_punya_tombolnya_sendiri(self):
        kepala, blok = _pecah(self._halaman(self.teknisi))
        self.assertEqual(set(blok), {k for k, _ in SEKSI_CHOICES})
        tombol = [(s, self._url(s)) for s in URL_AKSI]
        tombol += [(s, self._url_snapshot(s)) for s in SEKSI_SNAPSHOT]
        for seksi, url in tombol:
            aksi = f'action="{url}"'
            self.assertIn(aksi, blok[seksi], f'{seksi}: tombolnya tidak ada di tabelnya')
            for lain, isi in blok.items():
                if lain != seksi:
                    self.assertNotIn(aksi, isi, f'tombol {seksi} ikut muncul di tabel {lain}')

    def test_kepala_laporan_tanpa_tombol_isi_otomatis(self):
        html = self._halaman(self.teknisi)
        kepala, _ = _pecah(html)
        for seksi in URL_AKSI:
            self.assertNotIn(self._url(seksi), kepala, f'tombol {seksi} masih di kepala laporan')
            self.assertEqual(html.count(f'action="{self._url(seksi)}"'), 1)
        # Aksi tingkat laporan tetap di kepala.
        self.assertIn(reverse('kesiapan_selesai', kwargs={'pk': self.report.pk}), kepala)

    def test_role_tanpa_hak_isi_tidak_melihat_tombol(self):
        for username, role in (('viewer', 'viewer'), ('mgmt', 'management'),
                               ('operator', 'operator')):
            html = self._halaman(_user(username, role))
            for seksi in URL_AKSI:
                self.assertNotIn(self._url(seksi), html, f'{role} melihat tombol {seksi}')
            self.assertNotIn('data-aksi-seksi', html)

    def test_laporan_selesai_tanpa_tombol(self):
        self.report.is_selesai = True
        self.report.save()
        html = self._halaman(self.teknisi)
        for seksi in URL_AKSI:
            self.assertNotIn(self._url(seksi), html)


class AksiHanyaMengisiTabelnyaTest(TestCase):

    def setUp(self):
        self.teknisi = _user('teknisi', 'technician')
        self.report = KesiapanFasilitas.objects.create(
            judul='Kesiapan Uji', pelaksana=self.teknisi,
        )
        self.url_detail = reverse('kesiapan_detail', kwargs={'pk': self.report.pk})
        for nama, jenis in (('MS-01', 'Master Station'), ('VOIP-01', 'VoIP'),
                            ('GENSET-01', 'GENSET'), ('UPS-01', 'UPS'),
                            ('DFR-01', 'DFR')):
            Device.objects.create(
                nama=nama, jenis=DeviceType.objects.get_or_create(name=jenis)[0],
                merk='X', lokasi='GI TELLO',
            )
        RTU.objects.create(nama='RTU TELLO', lokasi='GI TELLO', state='UP')
        RTU.objects.create(nama='RTU BONTOALA', lokasi='GI BONTOALA', state='DOWN')
        self.client.force_login(self.teknisi)

    def _tekan(self, seksi):
        return self.client.post(reverse(URL_AKSI[seksi], kwargs={'pk': self.report.pk}))

    def test_tiap_tombol_hanya_mengisi_tabelnya(self):
        harapan = {'remote_station': 2, 'master_station': 1,
                   'catu_daya': 2, 'proteksi_sistem': 1}
        sebelum = _jumlah_per_seksi(self.report)
        for seksi, n in harapan.items():
            resp = self._tekan(seksi)
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp['Location'], f'{self.url_detail}#seksi-{seksi}')
            sesudah = _jumlah_per_seksi(self.report)
            for key in sesudah:
                selisih = sesudah[key] - sebelum[key]
                self.assertEqual(selisih, n if key == seksi else 0,
                                 f'tombol {seksi} mengubah tabel {key}')
            sebelum = sesudah

    def test_snapshot_rtu_memotret_status(self):
        self._tekan('remote_station')
        status = dict(KesiapanItem.objects.filter(
            kesiapan=self.report, seksi='remote_station',
        ).values_list('nama', 'status'))
        self.assertEqual(status, {'RTU TELLO': 'normal', 'RTU BONTOALA': 'gangguan'})

    def test_hasil_tampil_di_tabel_yang_ditekan(self):
        self._tekan('proteksi_sistem')
        kepala, blok = _pecah(self.client.get(self.url_detail).content.decode())
        teks = '1 DFR dimuat dari inventori ke Proteksi Sistem.'
        self.assertIn(teks, blok['proteksi_sistem'])
        self.assertNotIn(teks, kepala)
        for lain, isi in blok.items():
            if lain != 'proteksi_sistem':
                self.assertNotIn(teks, isi)
        # Ditampilkan sekali saja, seperti pesan biasa.
        self.assertNotIn(teks, self.client.get(self.url_detail).content.decode())

    def test_tidak_ada_yang_baru_tetap_dikabarkan(self):
        self._tekan('catu_daya')
        self.client.get(self.url_detail)
        self._tekan('catu_daya')
        _, blok = _pecah(self.client.get(self.url_detail).content.decode())
        self.assertIn('Semua perangkat Catu Daya sudah terpasang', blok['catu_daya'])
        self.assertIn('alert-info', blok['catu_daya'])

    def test_hasil_tidak_muncul_di_laporan_lain(self):
        lain = KesiapanFasilitas.objects.create(judul='Lain', pelaksana=self.teknisi)
        self._tekan('proteksi_sistem')
        html = self.client.get(reverse('kesiapan_detail', kwargs={'pk': lain.pk})).content.decode()
        self.assertNotIn('DFR dimuat dari inventori', html)

    def test_pesan_biasa_tampil_sekali(self):
        """base.html sudah menggambar ``messages``; template Kesiapan dulu
        menggambarnya lagi sehingga tiap pesan muncul dua kali."""
        resp = self.client.post(
            reverse('kesiapan_ubah', kwargs={'pk': self.report.pk}),
            {'judul': 'Judul Baru', 'catatan': ''}, follow=True,
        )
        self.assertEqual(resp.content.decode().count('Informasi laporan diperbarui.'), 1)

        resp = self.client.post(
            reverse('kesiapan_hapus', kwargs={'pk': self.report.pk}), follow=True,
        )
        self.assertEqual(resp.redirect_chain[-1][0], reverse('kesiapan_list'))
        self.assertEqual(resp.content.decode().count('Laporan kesiapan dihapus.'), 1)

    def test_laporan_selesai_menolak_tanpa_mengisi(self):
        self.report.is_selesai = True
        self.report.save()
        for seksi in URL_AKSI:
            self._tekan(seksi)
        self.assertEqual(sum(_jumlah_per_seksi(self.report).values()), 0)


def _dc(rectifier=(), error=None):
    """Bentuk balasan dcmon.baca_dcmon() yang dipakai snapshot."""
    return {'ok': error is None, 'error': error,
            'rect': {'aktif': bool(rectifier), 'rectifier': list(rectifier)}}


class SnapshotMonitorTest(TestCase):

    def setUp(self):
        self.teknisi = _user('teknisi', 'technician')
        self.client.force_login(self.teknisi)
        self.report = KesiapanFasilitas.objects.create(judul='Uji', pelaksana=self.teknisi)
        self.telkom = ZabbixInstance.objects.update_or_create(
            kode='telkom', defaults={'nama': 'Zabbix Telkom', 'aktif': True})[0]
        self.no = 0
        p = mock.patch('device_mon.dcmon.baca_dcmon_cached', return_value=_dc())
        self.dc = p.start()
        self.addCleanup(p.stop)

    def _host(self, nama, state='OK', severity='', grup=None, **kw):
        self.no += 1
        kw.setdefault('instance', self.telkom)
        h = ZabbixHost.objects.create(zabbix_hostid=str(self.no), nama=nama,
                                      state=state, severity=severity, **kw)
        if grup is not None:
            grup.hosts.add(h)
        return h

    def _grup(self, nama, **kw):
        return ZabbixGroup.objects.create(instance=self.telkom, nama=nama, **kw)

    def _snap(self, seksi='telekomunikasi'):
        return self.client.post(reverse(
            'kesiapan_snapshot_monitor', kwargs={'pk': self.report.pk, 'seksi': seksi}))

    def _status(self, seksi='telekomunikasi'):
        return dict(self.report.items.filter(seksi=seksi).values_list('nama', 'status'))

    def _hasil(self, seksi):
        _, blok = _pecah(self.client.get(
            reverse('kesiapan_detail', kwargs={'pk': self.report.pk})).content.decode())
        return blok[seksi]

    def test_semua_grup_voip_masuk_walau_nama_hostnya_hanya_lokasi(self):
        self._host('GI BAKARU', grup=self._grup('VoIP Makassar'))
        self._host('GI RAHA', grup=self._grup('VoIP Baubau'))
        self._host('GI BONE ICON', grup=self._grup('VoIP ICON+'))
        self._host('SERVER VOIP LUWUK')                       # belum dikelompokkan
        self._host('CRS GI BAKARU', grup=self._grup('CRS'))   # bukan VoIP
        self._host('GI MATI', grup=ZabbixGroup.objects.get(nama='VoIP Makassar'), aktif=False)
        resp = self._snap()
        self.assertTrue(resp['Location'].endswith('#seksi-telekomunikasi'))
        self.assertEqual(set(self._status()),
                         {'GI BAKARU', 'GI RAHA', 'GI BONE ICON', 'SERVER VOIP LUWUK'})
        self.assertEqual(self.report.items.get(nama='GI RAHA').sumber_monitor, 'VoIP Baubau')
        self.assertIn('4 perangkat dari Device Monitor', self._hasil('telekomunikasi'))

    def test_host_di_dua_grup_voip_satu_baris(self):
        h = self._host('GI RAHA', grup=self._grup('VoIP A'))
        self._grup('VoIP B').hosts.add(h)
        self._snap()
        self.assertEqual(self.report.items.get().sumber_monitor, 'VoIP A, VoIP B')

    def test_instansi_nonaktif_tidak_ikut(self):
        lain = ZabbixInstance.objects.create(kode='lama', nama='Lama', aktif=False)
        self._host('VOIP LAMA', instance=lain)
        self._snap()
        self.assertEqual(self._status(), {})

    def test_status_mengikuti_device_monitor(self):
        g = self._grup('VoIP Makassar')
        self._host('A', grup=g)
        self._host('B', 'PROBLEM', 'High', g, problem_name='Unavailable by ICMP ping')
        self._host('C', 'PROBLEM', 'Warning', g, problem_name='High response time')
        self._host('D', 'UNKNOWN', grup=g)
        self._snap()
        self.assertEqual(self._status(), {'A': 'normal', 'B': 'gangguan',
                                          'C': 'normal', 'D': 'gangguan'})
        self.assertEqual(self.report.items.get(nama='C').info_monitor,
                         'Warning: High response time')

    def test_snapshot_ulang_memperbarui_tanpa_menimpa_keterangan(self):
        h = self._host('A', 'PROBLEM', 'High', self._grup('VoIP'), problem_name='Putus')
        self._snap()
        self.report.items.update(keterangan='Sudah dilaporkan ke Telkom')
        ZabbixHost.objects.filter(pk=h.pk).update(state='OK', severity='', problem_name='')
        self._snap()
        item = self.report.items.get()
        self.assertEqual((item.status, item.info_monitor, item.keterangan),
                         ('normal', '', 'Sudah dilaporkan ke Telkom'))

    def _voip_aset(self, nama):
        return Device.objects.create(
            nama=nama, jenis=DeviceType.objects.get_or_create(name='VoIP')[0],
            merk='X', lokasi='GI TELLO')

    def _item_aset(self, device, **kw):
        return KesiapanItem.objects.create(
            kesiapan=self.report, seksi='telekomunikasi', nama=device.nama, device=device, **kw)

    def test_baris_voip_dari_aset_diganti_yang_diisi_orang_tetap(self):
        g = self._grup('VoIP')
        tertaut = self._voip_aset('VOIP TERTAUT')
        self._item_aset(tertaut, keterangan='catatan')
        self._item_aset(self._voip_aset('VOIP POLOS'))
        self._item_aset(self._voip_aset('VOIP DICATAT'), keterangan='kabel putus')
        self._host('GI TELLO', grup=g, device=tertaut)
        self._snap()
        self.assertEqual(set(self._status()), {'GI TELLO', 'VOIP DICATAT'})
        self.assertEqual(self.report.items.get(nama='GI TELLO').keterangan, 'catatan')
        self.assertIn('1 baris dari data aset diganti', self._hasil('telekomunikasi'))
        # Yang ditambahkan orang SETELAH snapshot tidak ikut terbuang.
        self._item_aset(self._voip_aset('VOIP MANUAL'))
        self._snap()
        self.assertIn('VOIP MANUAL', self._status())

    def test_tanpa_host_tidak_menghapus_baris_aset(self):
        self._item_aset(self._voip_aset('VOIP POLOS'))
        self._snap()
        self.assertEqual(set(self._status()), {'VOIP POLOS'})
        self.assertIn('Belum ada host Telekomunikasi', self._hasil('telekomunikasi'))

    def test_pilihan_admin_mengalahkan_nama_grup(self):
        self._host('SRV-1', grup=self._grup('Server Prosis', seksi_kesiapan='master_station'))
        self._host('X', grup=self._grup('VoIP Uji', seksi_kesiapan='tidak'))
        self._host('VOIP Y', grup=ZabbixGroup.objects.get(nama='VoIP Uji'))
        self._snap('master_station')
        self._snap('telekomunikasi')
        self.assertEqual(self._status('master_station'), {'SRV-1': 'normal'})
        self.assertEqual(self._status(), {})

    def test_tebakan_nama_tidak_kebablasan(self):
        for nama, seksi in (('DFR Sulsel', 'proteksi_sistem'), ('UPS UP2B', 'catu_daya'),
                            ('Master Station', 'master_station'), ('VoIP ICON+', 'telekomunikasi'),
                            ('UP2BS-MKS GI ANDOOLO', ''), ('Master Trip', ''), ('Router', '')):
            self.assertEqual(kesiapan_monitor.tebak_seksi(nama), seksi, nama)

    def test_catu_daya_dari_dc_monitoring(self):
        RTU.objects.create(nama='TELLO5', lokasi='GI TELLO 150kV', state='UP')
        self.dc.return_value = _dc([
            {'gi': 'TELLO5', 'rectifier': 'RECTIF1', 'kelas': 'normal', 'alasan': ''},
            {'gi': 'TELLO5', 'rectifier': 'RECTIF2', 'kelas': 'gangguan', 'alasan': 'VDC1 40 V'},
            {'gi': 'BARRU5', 'rectifier': 'RECTIF1', 'kelas': 'unknown', 'alasan': 'Belum ada ambang'},
        ])
        self._host('UPS UP2B')
        self._snap('catu_daya')
        self._snap('catu_daya')      # tidak menggandakan
        self.assertEqual(self._status('catu_daya'), {
            'RECTIF1 TELLO5': 'normal', 'RECTIF2 TELLO5': 'gangguan',
            'RECTIF1 BARRU5': 'gangguan', 'UPS UP2B': 'normal'})
        self.assertEqual(self.report.items.count(), 4)
        self.assertEqual(self.report.items.get(nama='RECTIF1 TELLO5').lokasi, 'GI TELLO 150kV')

    def test_dc_monitoring_gagal_dikabarkan_isi_lama_utuh(self):
        self.dc.return_value = _dc([{'gi': 'A5', 'rectifier': 'RECTIF1',
                                     'kelas': 'normal', 'alasan': ''}])
        self._snap('catu_daya')
        self.dc.return_value = _dc(error='historian tak terjangkau')
        self._snap('catu_daya')
        self.assertEqual(self._status('catu_daya'), {'RECTIF1 A5': 'normal'})
        self.assertIn('historian tak terjangkau', self._hasil('catu_daya'))

    def test_info_problem_tidak_tampil_di_halaman_publik(self):
        self._host('GI RAHA', 'PROBLEM', 'High', self._grup('VoIP Baubau'),
                   problem_name='Unavailable 10.1.2.3')
        self._snap()
        html = self.client.get(reverse(
            'kesiapan_publik', kwargs={'token': self.report.public_token})).content.decode()
        self.assertIn('VoIP Baubau', html)
        self.assertNotIn('10.1.2.3', html)
        self.assertIn('10.1.2.3', self._hasil('telekomunikasi'))

    def test_ditolak_saat_selesai_dan_untuk_viewer(self):
        self._host('VOIP A')
        self.client.force_login(_user('viewer', 'viewer'))
        self.assertEqual(self._snap().status_code, 403)
        self.client.force_login(self.teknisi)
        self.assertEqual(self._snap('remote_station').status_code, 404)
        KesiapanFasilitas.objects.filter(pk=self.report.pk).update(is_selesai=True)
        self._snap()
        self.assertEqual(self.report.items.count(), 0)

    def test_pilihan_seksi_di_grup_sama_dengan_kesiapan(self):
        pilihan = {k for k, _ in ZabbixGroup.SEKSI_KESIAPAN_CHOICES if k and k != 'tidak'}
        self.assertEqual(pilihan, {k for k, _ in SEKSI_CHOICES} - {'remote_station'})
        self.assertEqual(pilihan, set(kesiapan_monitor.SEKSI_MONITOR))
