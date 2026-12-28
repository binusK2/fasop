"""Label QR pita 24 mm (perangkat & fiber optic).

Ukuran label harus tetap 50 x 24 mm apa pun panjang namanya, dan kedua halaman
memakai kerangka yang sama. Muat-tidaknya teks dihitung browser, jadi yang
dijaga di sini adalah isi label dan aturan ukurannya.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Device, DeviceType, FiberOptic, UserProfile


class LabelQrTests(TestCase):

    def setUp(self):
        user = User.objects.create_superuser('label', password='x')
        profil, _ = UserProfile.objects.get_or_create(user=user)
        profil.force_password_change = False
        profil.save()
        self.client.force_login(user)

    def _periksa_kerangka(self, resp, token):
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'devices/_label_qr.html')
        # "24mm auto" bukan nilai @page yang sah: browser mengabaikannya.
        self.assertContains(resp, '@page { size: 24mm 50mm; margin: 0; }')
        self.assertContains(resp, f'/{token}/"></div>')
        self.assertNotContains(resp, '{%')
        # QR di kiri: digambar sebelum teks.
        html = resp.content.decode()
        self.assertLess(html.index('id="qr-label"'), html.index('class="l-teks"'))

    def test_perangkat(self):
        d = Device.objects.create(
            nama='SWITCH BAY TRAFO-1 PROTEKSI GI PLTMG BAUBAU',
            jenis=DeviceType.objects.create(name='SWITCH LABEL'),
            lokasi='GI BAUBAU', ip_address='192.0.2.7', serial_number='SN-77')
        resp = self.client.get(reverse('device_qr', args=[d.pk]))
        self._periksa_kerangka(resp, d.public_token)
        for teks in (d.nama, 'SWITCH LABEL', 'GI BAUBAU', '192.0.2.7', 'SN-77'):
            self.assertContains(resp, teks)

    def test_perangkat_tanpa_ip_dan_sn(self):
        d = Device.objects.create(
            nama='MASTER TRIP', jenis=DeviceType.objects.create(name='MT LABEL'), lokasi='GI TELLO')
        resp = self.client.get(reverse('device_qr', args=[d.pk]))
        self._periksa_kerangka(resp, d.public_token)
        self.assertNotContains(resp, '<b>IP</b>')
        self.assertNotContains(resp, '<b>SN</b>')

    def test_fiber_optic(self):
        fo = FiberOptic.objects.create(
            nama='LINK FO GI TELLO - GI BARRU', lokasi_a='GI TELLO', lokasi_b='GI BARRU',
            jumlah_core=12, panjang_km='4.35')
        resp = self.client.get(reverse('fo_qr', args=[fo.pk]))
        self._periksa_kerangka(resp, fo.public_token)
        for teks in (fo.nama, 'FIBER OPTIC', '<b>A</b>GI TELLO', '<b>B</b>GI BARRU', '12 Core · 4.35 km'):
            self.assertContains(resp, teks)
