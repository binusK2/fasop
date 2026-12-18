"""Tes Kesiapan Fasilitas Operasi: tombol Snapshot / Muat Data ada di kepala
tabelnya masing-masing (bukan dikumpulkan di kepala laporan), hanya mengisi
tabel itu, dan hasilnya tampil di tabel yang tombolnya ditekan."""
import re

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from devices.models import Device, DeviceType, UserProfile
from device_mon.models import RTU

from .models import SEKSI_CHOICES, KesiapanFasilitas, KesiapanItem

# Seksi → endpoint tombolnya. Ditulis ulang di sini (tidak diambil dari
# views) supaya tes tidak memercayai kode yang sedang diujinya.
URL_AKSI = {
    'remote_station':  'kesiapan_snapshot_rtu',
    'master_station':  'kesiapan_muat_master_station',
    'telekomunikasi':  'kesiapan_muat_telekomunikasi',
    'catu_daya':       'kesiapan_muat_catu_daya',
    'proteksi_sistem': 'kesiapan_muat_dfr',
}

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

    def _halaman(self, user):
        self.client.force_login(user)
        resp = self.client.get(self.url_detail)
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_tiap_tabel_punya_tombolnya_sendiri(self):
        kepala, blok = _pecah(self._halaman(self.teknisi))
        self.assertEqual(set(blok), {k for k, _ in SEKSI_CHOICES})
        for seksi in URL_AKSI:
            aksi = f'action="{self._url(seksi)}"'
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
        harapan = {'remote_station': 2, 'master_station': 1, 'telekomunikasi': 1,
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
