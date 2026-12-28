"""Admin Host Zabbix & RTU: Save tidak boleh gagal karena log banyak, dan
lokasi/perangkat bisa diisi langsung dari daftar host."""
from datetime import timedelta
from html.parser import HTMLParser

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from devices.models import Device, DeviceType, SiteLocation, UserProfile

from .admin import LOG_TERAKHIR
from .models import RTU, RTULog, ZabbixAlertLog, ZabbixEventLog, ZabbixHost


class _Isian(HTMLParser):
    """Isian yang dikirim browser dari form ber-id tertentu."""

    def __init__(self, form_id):
        super().__init__()
        self.form_id, self.data, self.aktif, self.select = form_id, {}, False, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'form':
            self.aktif = a.get('id') == self.form_id
        if not self.aktif:
            return
        nama = a.get('name')
        if tag == 'input' and nama and a.get('type') not in ('submit', 'file'):
            if a.get('type') != 'checkbox' or (nama != '_selected_action' and 'checked' in a):
                self.data[nama] = a.get('value', '')
        elif tag == 'textarea' and nama:
            self.data[nama] = ''
        elif tag == 'select':
            self.select = nama
        elif tag == 'option' and self.select and 'selected' in a:
            self.data[self.select] = a.get('value', '')

    def handle_endtag(self, tag):
        if tag == 'form':
            self.aktif = False
        elif tag == 'select':
            self.select = None


class AdminHostZabbixTests(TestCase):

    def setUp(self):
        user = User.objects.create_superuser('admin_uji', password='x')
        UserProfile.objects.update_or_create(user=user, defaults={'force_password_change': False})
        self.client.force_login(user)
        self.lokasi = SiteLocation.objects.create(nama='GI TELLO')
        jenis = DeviceType.objects.create(name='IED BCU')
        self.device = Device.objects.create(nama='BCU_KOPEL', lokasi='GI TELLO', jenis=jenis)
        Device.objects.create(nama='BCU_KOPEL', lokasi='GI BARRU', jenis=jenis)
        Device.objects.create(nama='BCU_KOPEL', lokasi='GI LAMA', jenis=jenis, is_deleted=True)

    def _isian(self, url, form_id):
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        parser = _Isian(form_id)
        parser.feed(resp.content.decode())
        self.assertTrue(parser.data)
        return resp, parser.data

    def _host(self, i=0):
        return ZabbixHost.objects.create(zabbix_hostid=f'id{i}', nama=f'HOST {i:03}')

    def test_host_dengan_log_banyak_bisa_disimpan(self):
        host = self._host()
        kini = timezone.now()
        ZabbixEventLog.objects.bulk_create(
            ZabbixEventLog(host=host, state='OK', problem_name=f'<b>masalah {i}</b>',
                           mulai=kini - timedelta(minutes=i)) for i in range(400))
        ZabbixAlertLog.objects.bulk_create(
            ZabbixAlertLog(host=host, jenis='OK', pesan='x') for _ in range(100))
        url = reverse('admin:device_mon_zabbixhost_change', args=[host.pk])
        resp, data = self._isian(url, 'zabbixhost_form')
        self.assertLess(len(data), 50)
        self.assertContains(resp, '&lt;b&gt;masalah 0&lt;/b&gt;')      # terbaru, di-escape
        self.assertNotContains(resp, f'masalah {LOG_TERAKHIR}&lt;')

        resp = self.client.post(url, {**data, 'lokasi': self.lokasi.pk, 'device': self.device.pk})
        self.assertEqual(resp.status_code, 302)
        host.refresh_from_db()
        self.assertEqual((host.lokasi, host.device), (self.lokasi, self.device))
        self.assertEqual(host.logs.count(), 400)

    def test_tautan_semua_log_terbuka(self):
        host = self._host()
        for model, isi in ((ZabbixEventLog, {'state': 'OK', 'mulai': timezone.now()}),
                           (ZabbixAlertLog, {'jenis': 'OK', 'pesan': 'x'})):
            model.objects.create(host=host, **isi)
            url = reverse(f'admin:device_mon_{model._meta.model_name}_changelist')
            url = f'{url}?host__id__exact={host.pk}'
            self.assertContains(
                self.client.get(reverse('admin:device_mon_zabbixhost_change', args=[host.pk])), url)
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_rtu_dengan_log_banyak_bisa_disimpan(self):
        rtu = RTU.objects.create(nama='RTU UJI')
        RTULog.objects.bulk_create(
            RTULog(rtu=rtu, state='UP', mulai=timezone.now() - timedelta(minutes=i)) for i in range(600))
        url = reverse('admin:device_mon_rtu_change', args=[rtu.pk])
        _, data = self._isian(url, 'rtu_form')
        self.assertEqual(self.client.post(url, {**data, 'lokasi': 'GI TELLO'}).status_code, 302)
        rtu.refresh_from_db()
        self.assertEqual(rtu.lokasi, 'GI TELLO')

    def test_halaman_tambah_terbuka(self):
        for nama in ('zabbixhost', 'rtu'):
            self.assertEqual(self.client.get(reverse(f'admin:device_mon_{nama}_add')).status_code, 200)

    def test_isi_dari_daftar_satu_halaman_penuh(self):
        for i in range(100):
            self._host(i)
        url = reverse('admin:device_mon_zabbixhost_changelist')
        _, data = self._isian(url + '?all=', 'changelist-form')
        self.assertEqual(data['form-TOTAL_FORMS'], '100')
        self.assertLess(len(data) + 100, settings.DATA_UPLOAD_MAX_NUMBER_FIELDS)
        data.update({'form-0-lokasi': self.lokasi.pk, 'form-0-device': self.device.pk, '_save': 'Save'})
        self.assertEqual(self.client.post(url + '?all=', data).status_code, 302)
        host = ZabbixHost.objects.get(pk=data['form-0-id'])
        self.assertEqual((host.lokasi, host.device), (self.lokasi, self.device))
        self.assertEqual(ZabbixHost.objects.filter(device=None).count(), 99)
        self.assertContains(self.client.get(url), 'BCU_KOPEL — GI TELLO')

    def test_pilihan_perangkat_menyebut_lokasi(self):
        resp = self.client.get(reverse('admin:device_mon_zabbixhost_pilihan_perangkat'), {
            'term': 'BCU_KOPEL', 'app_label': 'device_mon',
            'model_name': 'zabbixhost', 'field_name': 'device'})
        self.assertEqual({r['text'] for r in resp.json()['results']},
                         {'BCU_KOPEL — GI TELLO', 'BCU_KOPEL — GI BARRU'})
