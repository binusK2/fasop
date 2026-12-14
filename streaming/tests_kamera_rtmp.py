"""
Kamera action (DJI Osmo dkk.) yang mengirim RTMP langsung ke MediaMTX dan
membuka sesi live-nya sendiri saat mulai mengirim — lihat KameraRtmp,
views.kamera_rtmp_webhook, dan deploy/kamera_rtmp_relay.sh.
"""
import json
import re
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from devices.models import UserProfile

from .models import PUBLISHER_ABANDON_SECONDS, KameraRtmp, LiveSession

SECRET = 'rahasia-mtx'


def _user(username, role='technician'):
    user = User.objects.create_user(username=username, password='rahasia123')
    UserProfile.objects.update_or_create(
        user=user, defaults={'role': role, 'force_password_change': False},
    )
    return user


class KameraRtmpModelTest(TestCase):
    def setUp(self):
        self.teknisi = _user('tek_rtmp_model')
        self.kamera = KameraRtmp.objects.create(nama='Osmo 1', lokasi='ULTG Makassar', pemilik=self.teknisi)

    def test_kunci_dibuat_otomatis_dan_unik(self):
        lain = KameraRtmp.objects.create(nama='Osmo 2', pemilik=self.teknisi)
        self.assertRegex(self.kamera.kunci, r'^[0-9a-f]{24}$')
        self.assertNotEqual(self.kamera.kunci, lain.kunci)

    @override_settings(MEDIAMTX_RTMP_URL='rtmp://203.0.113.10:1935/')
    def test_alamat_rtmp_disusun_dari_setting(self):
        self.assertEqual(self.kamera.alamat_rtmp, f'rtmp://203.0.113.10:1935/kamera/{self.kamera.kunci}')

    @override_settings(MEDIAMTX_RTMP_URL='')
    def test_tanpa_setting_alamat_kosong(self):
        """Lebih baik tidak menampilkan apa-apa daripada alamat yang tak terjangkau kamera."""
        self.assertEqual(self.kamera.alamat_rtmp, '')

    def test_dari_path_hanya_kamera_aktif_dengan_bentuk_path_persis(self):
        self.assertEqual(KameraRtmp.dari_path(self.kamera.path_mediamtx), self.kamera)
        for path in ('kamera/', f'kamera/{self.kamera.kunci}/x', f'live-{self.kamera.kunci}',
                     f'xkamera/{self.kamera.kunci}', 'kamera/tidakada'):
            self.assertIsNone(KameraRtmp.dari_path(path), path)
        self.kamera.aktif = False
        self.kamera.save()
        self.assertIsNone(KameraRtmp.dari_path(self.kamera.path_mediamtx))

    def test_ganti_kunci_mematikan_alamat_lama(self):
        lama = self.kamera.path_mediamtx
        self.kamera.ganti_kunci()
        self.assertIsNone(KameraRtmp.dari_path(lama))
        self.assertEqual(KameraRtmp.dari_path(self.kamera.path_mediamtx), self.kamera)


@override_settings(MEDIAMTX_AUTH_SECRET=SECRET)
class AuthWebhookKameraTest(TestCase):
    """Webhook auth MediaMTX untuk path kamera dan relay-nya."""

    def setUp(self):
        self.teknisi = _user('tek_rtmp_auth')
        self.kamera = KameraRtmp.objects.create(nama='Osmo', pemilik=self.teknisi)
        self.sesi_rtmp = LiveSession.objects.create(
            teknisi=self.teknisi, sumber='rtmp', kamera_rtmp=self.kamera,
        )
        self.sesi_hp = LiveSession.objects.create(teknisi=self.teknisi)

    def _auth(self, **payload):
        url = reverse('streaming:mediamtx_auth_webhook') + f'?key={SECRET}'
        return self.client.post(url, json.dumps(payload), content_type='application/json')

    def _internal(self, action, path):
        return self._auth(user='mtx-internal', password=SECRET, action=action, path=path)

    def test_kamera_terdaftar_boleh_publish_tanpa_kredensial(self):
        resp = self._auth(user='', action='publish', path=self.kamera.path_mediamtx, protocol='rtmp')
        self.assertEqual(resp.status_code, 200)

    def test_kunci_salah_atau_kamera_nonaktif_ditolak(self):
        self.assertEqual(self._auth(action='publish', path='kamera/ngawur').status_code, 403)
        self.kamera.aktif = False
        self.kamera.save()
        self.assertEqual(self._auth(action='publish', path=self.kamera.path_mediamtx).status_code, 403)

    def test_path_kamera_hanya_dibaca_relay_internal(self):
        """Penonton menonton salinan di video_path sesi — kunci kamera tidak boleh terbaca dari browser."""
        for token in ('', self.sesi_rtmp.view_token, self.sesi_rtmp.stream_key):
            resp = self._auth(user=token, action='read', path=self.kamera.path_mediamtx)
            self.assertEqual(resp.status_code, 403, token)
        self.assertEqual(self._internal('read', self.kamera.path_mediamtx).status_code, 200)

    def test_relay_internal_boleh_menulis_ke_sesi_rtmp_saja(self):
        self.assertEqual(self._internal('publish', self.sesi_rtmp.video_path).status_code, 200)
        self.assertEqual(self._internal('publish', self.sesi_hp.video_path).status_code, 403)
        self.sesi_rtmp.end()
        self.assertEqual(self._internal('publish', self.sesi_rtmp.video_path).status_code, 403)

    def test_browser_tidak_bisa_menimpa_video_kamera(self):
        """stream_key terlihat di path yang dibaca semua penonton."""
        resp = self._auth(user=self.sesi_rtmp.stream_key, action='publish', path=self.sesi_rtmp.video_path)
        self.assertEqual(resp.status_code, 403)
        # Sesi kamera HP tidak berubah perilakunya.
        resp = self._auth(user=self.sesi_hp.stream_key, action='publish', path=self.sesi_hp.video_path)
        self.assertEqual(resp.status_code, 200)

    def test_payload_persis_seperti_dikirim_mediamtx(self):
        """
        Bentuk body asli MediaMTX (mediamtx.org/docs/features/authentication):
        password ada di "password". Versi lama membaca "pass", sehingga
        mtx-internal SELALU ditolak — relay kamera gagal "403 not allowed" di
        produksi, dan ffmpeg rekaman sesi HP pun tidak pernah bisa membaca.
        """
        def kirim(path):
            return self._auth(
                user='mtx-internal', password=SECRET, token='', ip='127.0.0.1',
                action='read', path=path, protocol='rtsp', id='c0ffee', query='',
                userAgent='Lavf61.7.100',
            )
        self.assertEqual(kirim(self.kamera.path_mediamtx).status_code, 200)
        # Jalur rekaman sesi kamera HP (runOnReady all_others) memakai cek yang sama.
        self.assertEqual(kirim(self.sesi_hp.video_path).status_code, 200)

    def test_field_pass_bukan_kredensial(self):
        """"pass" hanya nama kunci authInternalUsers / query RTMP — bukan field payload HTTP."""
        resp = self._auth(user='mtx-internal', **{'pass': SECRET}, action='read', path=self.kamera.path_mediamtx)
        self.assertEqual(resp.status_code, 403)

    def test_secret_salah_ditolak(self):
        resp = self._auth(user='mtx-internal', password='salah', action='read', path=self.kamera.path_mediamtx)
        self.assertEqual(resp.status_code, 403)

    def test_penonton_tetap_bisa_membaca_video_sesi_rtmp(self):
        resp = self._auth(user=self.sesi_rtmp.view_token, action='read', path=self.sesi_rtmp.video_path)
        self.assertEqual(resp.status_code, 200)


@override_settings(MEDIAMTX_AUTH_SECRET=SECRET)
class KameraRtmpWebhookTest(TestCase):
    def setUp(self):
        self.teknisi = _user('tek_rtmp_hook')
        self.kamera = KameraRtmp.objects.create(nama='Osmo Action', lokasi='GI Tello', pemilik=self.teknisi)
        patcher_tek = mock.patch('streaming.views.notif_ke_teknisi')
        patcher_am = mock.patch('streaming.views.notif_ke_am')
        self.notif_tek = patcher_tek.start()
        self.notif_am = patcher_am.start()
        self.addCleanup(patcher_tek.stop)
        self.addCleanup(patcher_am.stop)

    def _kirim(self, aksi, path=None, key=SECRET):
        url = reverse('streaming:kamera_rtmp_webhook') + f'?key={key}'
        body = {'path': path or self.kamera.path_mediamtx, 'aksi': aksi}
        return self.client.post(url, json.dumps(body), content_type='application/json')

    def test_kamera_siap_membuka_sesi_atas_nama_pemilik(self):
        resp = self._kirim('mulai')
        self.assertEqual(resp.status_code, 200)
        sesi = LiveSession.objects.get()
        self.assertEqual(resp.content.decode(), sesi.stream_key)
        self.assertEqual(sesi.sumber, 'rtmp')
        self.assertEqual(sesi.teknisi, self.teknisi)
        self.assertEqual(sesi.kamera_rtmp, self.kamera)
        self.assertEqual(sesi.judul, 'Osmo Action — GI Tello')
        self.assertTrue(sesi.siaran_aktif)
        self.kamera.refresh_from_db()
        self.assertIsNotNone(self.kamera.terakhir_tersambung)
        # Pemilik ikut diberi tahu — siarannya tidak dimulai dari FASOP.
        self.assertEqual(self.notif_tek.call_args.kwargs['exclude_user'], None)
        self.notif_am.assert_called_once()

    def test_sambung_ulang_melanjutkan_sesi_yang_sama(self):
        """Sinyal seluler putus sebentar tidak boleh melempar penonton ke sesi baru."""
        kunci1 = self._kirim('mulai').content.decode()
        kunci2 = self._kirim('mulai').content.decode()
        self.assertEqual(kunci1, kunci2)
        self.assertEqual(LiveSession.objects.count(), 1)
        self.assertEqual(self.notif_am.call_count, 1)

    def test_sambung_setelah_lama_hilang_membuka_sesi_baru(self):
        self._kirim('mulai')
        lama = LiveSession.objects.get()
        LiveSession.objects.filter(pk=lama.pk).update(
            publisher_last_seen=timezone.now() - timezone.timedelta(seconds=PUBLISHER_ABANDON_SECONDS + 60),
        )
        kunci = self._kirim('mulai').content.decode()
        lama.refresh_from_db()
        self.assertEqual(lama.status, 'ended')
        baru = LiveSession.objects.get(status='live')
        self.assertEqual(baru.stream_key, kunci)
        self.assertNotEqual(baru.pk, lama.pk)

    def test_denyut_menjaga_status_menyiar(self):
        self._kirim('mulai')
        sesi = LiveSession.objects.get()
        LiveSession.objects.filter(pk=sesi.pk).update(
            publisher_last_seen=timezone.now() - timezone.timedelta(minutes=2),
        )
        sesi.refresh_from_db()
        self.assertFalse(sesi.siaran_aktif)
        self.assertEqual(self._kirim('denyut').status_code, 200)
        sesi.refresh_from_db()
        self.assertTrue(sesi.siaran_aktif)

    def test_denyut_untuk_sesi_yang_sudah_diakhiri_menghentikan_relay(self):
        self._kirim('mulai')
        LiveSession.objects.get().end()
        resp = self._kirim('denyut')
        self.assertEqual(resp.status_code, 410)

    def test_ditolak(self):
        self.assertEqual(self._kirim('mulai', key='salah').status_code, 403)
        self.assertEqual(self._kirim('mulai', path='kamera/ngawur').status_code, 403)
        self.assertEqual(self._kirim('lainnya').status_code, 403)
        url = reverse('streaming:kamera_rtmp_webhook') + f'?key={SECRET}'
        self.assertEqual(self.client.get(url).status_code, 403)
        self.kamera.aktif = False
        self.kamera.save()
        self.assertEqual(self._kirim('mulai').status_code, 403)
        self.assertFalse(LiveSession.objects.exists())

    @override_settings(MEDIAMTX_AUTH_SECRET='')
    def test_tanpa_secret_selalu_ditolak(self):
        self.assertEqual(self._kirim('mulai', key='').status_code, 403)


class TampilanKameraRtmpTest(TestCase):
    def setUp(self):
        self.teknisi = _user('tek_rtmp_view')
        self.kamera = KameraRtmp.objects.create(nama='Osmo View', pemilik=self.teknisi)
        self.sesi = LiveSession.objects.create(
            teknisi=self.teknisi, sumber='rtmp', kamera_rtmp=self.kamera, judul='Osmo View',
            publisher_last_seen=timezone.now(),
        )

    def test_pemilik_menonton_bukan_menyiarkan(self):
        """Videonya dari DJI Mimo — halaman siaran hanya akan menawarkan kamera HP."""
        self.client.force_login(self.teknisi)
        resp = self.client.get(reverse('streaming:detail', kwargs={'pk': self.sesi.pk}))
        self.assertTemplateUsed(resp, 'streaming/viewer.html')
        self.assertTemplateNotUsed(resp, 'streaming/broadcast.html')
        self.assertContains(resp, 'Akhiri Sesi')

    def test_penonton_lain_tanpa_tombol_akhiri(self):
        self.client.force_login(_user('tek_rtmp_lain'))
        resp = self.client.get(reverse('streaming:detail', kwargs={'pk': self.sesi.pk}))
        self.assertTemplateUsed(resp, 'streaming/viewer.html')
        self.assertNotContains(resp, 'Akhiri Sesi')

    def test_tidak_ada_pengawas_di_sesi_kamera(self):
        am = _user('am_rtmp', role='asisten_manager')
        self.client.force_login(am)
        resp = self.client.get(reverse('streaming:detail', kwargs={'pk': self.sesi.pk}))
        self.assertNotContains(resp, 'id="form-jadi-pengawas"')
        resp = self.client.post(reverse('streaming:join_pengawas', kwargs={'pk': self.sesi.pk}))
        self.assertEqual(resp.status_code, 403)
        self.sesi.refresh_from_db()
        self.assertIsNone(self.sesi.pengawas_id)

    def test_tombol_mulai_live_tidak_bisa_membuat_sesi_rtmp(self):
        self.client.force_login(self.teknisi)
        self.client.post(reverse('streaming:start'), {'sumber': 'rtmp', 'judul': 'Coba'})
        baru = LiveSession.objects.exclude(pk=self.sesi.pk).get()
        self.assertEqual(baru.sumber, 'perangkat')

    @override_settings(MEDIAMTX_RTMP_URL='rtmp://203.0.113.10:1935')
    def test_alamat_rtmp_hanya_untuk_pemilik_dan_superuser(self):
        self.client.force_login(self.teknisi)
        self.assertContains(self.client.get(reverse('streaming:list')), self.kamera.kunci)

        self.client.force_login(_user('tek_rtmp_bukan_pemilik'))
        self.assertNotContains(self.client.get(reverse('streaming:list')), self.kamera.kunci)

        self.client.force_login(_user('am_rtmp_daftar', role='asisten_manager'))
        self.assertNotContains(self.client.get(reverse('streaming:list')), self.kamera.kunci)

        admin = User.objects.create_superuser('su_rtmp', password='rahasia123')
        UserProfile.objects.update_or_create(user=admin, defaults={'force_password_change': False})
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse('streaming:list')), self.kamera.kunci)

    @override_settings(MEDIAMTX_RTMP_URL='')
    def test_tanpa_alamat_server_kunci_tidak_ditampilkan(self):
        self.client.force_login(self.teknisi)
        resp = self.client.get(reverse('streaming:list'))
        self.assertContains(resp, 'MEDIAMTX_RTMP_URL')
        self.assertNotContains(resp, self.kamera.kunci)

    def test_multi_view_memuat_sesi_kamera(self):
        self.client.force_login(_user('tek_rtmp_grid'))
        data = self.client.get(reverse('streaming:api_live_sessions')).json()
        kotak = data['sessions'][0]
        self.assertEqual(kotak['sumber'], 'rtmp')
        self.assertEqual(kotak['video_path'], self.sesi.video_path)
        self.assertEqual(kotak['kamera'], 'Osmo View')
        self.assertNotIn(self.kamera.kunci, json.dumps(data))

    def test_pemilik_bisa_mengakhiri(self):
        self.client.force_login(self.teknisi)
        self.client.post(reverse('streaming:end', kwargs={'pk': self.sesi.pk}))
        self.sesi.refresh_from_db()
        self.assertEqual(self.sesi.status, 'ended')


class KonfigurasiRelayTest(TestCase):
    """deploy/ tidak dijalankan tes apa pun — yang bisa dijaga adalah kecocokannya dengan kode."""

    DEPLOY = Path(settings.BASE_DIR) / 'deploy'

    def test_relay_memanggil_url_webhook_yang_benar(self):
        skrip = (self.DEPLOY / 'kamera_rtmp_relay.sh').read_text(encoding='utf-8')
        self.assertIn(reverse('streaming:kamera_rtmp_webhook'), skrip)
        self.assertNotIn('\r', skrip, 'skrip ber-CRLF tidak jalan di bash server')

    def test_mediamtx_menjalankan_relay_di_path_kamera_sebelum_all_others(self):
        yml = (self.DEPLOY / 'mediamtx.yml').read_text(encoding='utf-8')
        blok_kamera = yml.index('"~^kamera/.+$":')
        self.assertLess(blok_kamera, yml.index('  all_others:'))
        self.assertIn('kamera_rtmp_relay.sh', yml[blok_kamera:yml.index('  all_others:')])
        # Awalan path di yml harus sama dengan yang dipakai model.
        self.assertTrue(re.search(r'\^' + re.escape(KameraRtmp.AWALAN_PATH), yml))

    def test_setup_mengisi_path_skrip(self):
        setup = (self.DEPLOY / 'setup_streaming.sh').read_text(encoding='utf-8')
        self.assertIn('s#/GANTI/PATH/KE/REPO/FASOP/deploy#${SCRIPT_DIR}#g', setup)
