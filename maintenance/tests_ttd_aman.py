"""Tanda tangan di pemeliharaan & Berita Acara tidak bisa dipalsukan, ditimpa,
atau dipakai untuk isi yang tidak pernah ditandatangani.

Semua penjaga di sini diuji lewat POST langsung, bukan lewat tombolnya: tombol
yang disembunyikan tidak menghentikan tab lama atau permintaan yang dirakit
sendiri.
"""
import datetime
import sys
import types
from unittest import mock

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from auditlog.models import AuditLog
from devices.models import Device, DeviceType, UserProfile
from fasop.hashids_helper import encode

from .forms import MaintenanceForm
from .models import BeritaAcaraRecord, Maintenance, MaintenanceCorrective


def _user(username, role, **kw):
    u = User.objects.create_user(username=username, password='rahasia', **kw)
    profil, _ = UserProfile.objects.get_or_create(user=u)
    profil.role = role
    profil.force_password_change = False
    profil.save()
    return User.objects.get(pk=u.pk)


class _Dasar(TestCase):

    def setUp(self):
        self.teknisi = _user('tek_ttd', 'technician')
        self.am = _user('am_ttd', 'asisten_manager')
        # Jenis tanpa form khusus → hanya MaintenanceForm yang divalidasi.
        jenis = DeviceType.objects.create(name='JENIS UJI TTD')
        self.device = Device.objects.create(nama='ALAT-01', jenis=jenis, lokasi='GI TELLO')
        self.client.force_login(self.teknisi)

    def _pesan(self, resp):
        return ' '.join(str(m) for m in get_messages(resp.wsgi_request))

    def _m(self, status='Open', tipe='Preventive', **kw):
        return Maintenance.objects.create(
            device=self.device, maintenance_type=tipe, date=timezone.now(),
            description='uji', status=status, pelaksana_names=['Budi'], **kw)

    def _m_ttd(self, tipe='Preventive'):
        return self._m('Done', tipe, signed_by=self.am, signed_at=timezone.now())


class FormTidakMenerimaTtdTests(_Dasar):

    def _isian(self, **ubah):
        return {'date': '2026-12-01T10:00', 'maintenance_type': 'Preventive',
                'status': 'Open', 'description': 'isi', 'pelaksana_names': '["Budi"]',
                'signed_by': self.am.pk, 'signed_at': '2026-12-02 10:00',
                'catatan_am': 'karangan', 'is_deleted': 'on',
                'deleted_by': self.am.pk, **ubah}

    def _periksa(self, m):
        self.assertIsNone(m.signed_by)
        self.assertIsNone(m.signed_at)
        self.assertEqual(m.catatan_am, '')
        self.assertFalse(m.is_deleted)

    def test_field_form(self):
        """Field baru di form harus diputuskan sadar, bukan ikut dari model."""
        self.assertEqual(set(MaintenanceForm().fields), {
            'date', 'maintenance_type', 'status', 'description', 'photo',
            'pelaksana_names', 'pelaksana_input', 'update_device_photo'})

    def test_tambah(self):
        resp = self.client.post(
            reverse('maintenance_add_device', kwargs={'device_id': self.device.pk}),
            self._isian())
        self.assertEqual(resp.status_code, 302)
        self._periksa(Maintenance.semua_objects.get())

    def test_ubah(self):
        m = self._m()
        resp = self.client.post(reverse('maintenance_edit', args=[m.pk]),
                                self._isian(description='baru'))
        self.assertEqual(resp.status_code, 302)
        m = Maintenance.semua_objects.get()
        self.assertEqual(m.description, 'baru')
        self._periksa(m)


class UbahStatusTests(_Dasar):

    def _ubah(self, m, status):
        return self.client.post(reverse('maintenance_update_status', args=[m.pk]),
                                {} if status is None else {'status': status})

    def test_nilai_tak_dikenal_ditolak(self):
        m = self._m()
        for nilai in (None, '', 'Selesai', 'done'):
            with self.subTest(nilai=nilai):
                resp = self._ubah(m, nilai)
                self.assertEqual(resp.status_code, 302)
                self.assertIn('tidak dikenal', self._pesan(resp))
                m.refresh_from_db()
                self.assertEqual(m.status, 'Open')

    def test_yang_sudah_ttd_tidak_bisa_dibuka_kembali(self):
        m = self._m_ttd()
        resp = self._ubah(m, 'Open')
        self.assertIn('sudah ditandatangani', self._pesan(resp))
        m.refresh_from_db()
        self.assertEqual((m.status, m.signed_by), ('Done', self.am))

    def test_status_perbaikan_corrective_ikut(self):
        m = self._m(tipe='Corrective')
        corr = MaintenanceCorrective.objects.create(
            maintenance=m, deskripsi_masalah='x', tindakan='y',
            status_perbaikan='perlu_tindaklanjut')
        for status, harapan in (('Done', 'selesai'), ('Open', 'perlu_tindaklanjut')):
            with self.subTest(status=status):
                self._ubah(m, status)
                corr.refresh_from_db()
                m.refresh_from_db()
                self.assertEqual((m.status, corr.status_perbaikan), (status, harapan))


class TtdAmTests(_Dasar):

    def _ttd(self, m, user, catatan=''):
        self.client.force_login(user)
        return self.client.post(reverse('maintenance_sign', args=[m.pk]),
                                {'catatan_am': catatan})

    def test_open_ditolak_dan_tombolnya_tidak_ada(self):
        m = self._m('Open')
        self._ttd(m, self.am)
        m.refresh_from_db()
        self.assertIsNone(m.signed_by)
        resp = self.client.get(reverse('maintenance_view', args=[m.pk]))
        self.assertNotContains(resp, reverse('maintenance_sign', args=[m.pk]))

    def test_done_ditandatangani(self):
        m = self._m('Done')
        resp = self.client.get(reverse('maintenance_view', args=[m.pk]))
        self.assertNotContains(resp, reverse('maintenance_sign', args=[m.pk]))   # Teknisi
        self._ttd(m, self.am, 'baik')
        m.refresh_from_db()
        self.assertEqual((m.signed_by, m.catatan_am), (self.am, 'baik'))
        self.assertIsNotNone(m.signed_at)
        self.assertTrue(AuditLog.objects.filter(action='sign', object_id=m.pk).exists())

    def test_tombol_tampil_untuk_am_saat_done(self):
        m = self._m('Done')
        self.client.force_login(self.am)
        resp = self.client.get(reverse('maintenance_view', args=[m.pk]))
        self.assertContains(resp, reverse('maintenance_sign', args=[m.pk]))

    def test_ttd_am_lain_tidak_tertimpa(self):
        m = self._m('Done')
        self._ttd(m, self.am, 'pertama')
        self._ttd(m, _user('am_dua', 'asisten_manager'), 'kedua')
        m.refresh_from_db()
        self.assertEqual((m.signed_by, m.catatan_am), (self.am, 'pertama'))


class CorrectiveTerkunciTests(_Dasar):

    ISIAN = {'tanggal': '2026-12-01T10:00', 'pelaksana_names_input': '["Budi"]',
             'deskripsi_masalah': 'DIUBAH', 'tindakan': 'DIUBAH',
             'status_perbaikan': 'selesai'}

    def _corr(self, m):
        return MaintenanceCorrective.objects.create(
            maintenance=m, deskripsi_masalah='asli', tindakan='asli')

    def test_get_dan_post_ditolak_setelah_ttd(self):
        m = self._m_ttd('Corrective')
        corr = self._corr(m)
        url = reverse('corrective_edit', args=[m.pk])
        for resp in (self.client.get(url), self.client.post(url, self.ISIAN)):
            self.assertRedirects(resp, reverse('maintenance_view', args=[m.pk]),
                                 fetch_redirect_response=False)
        m.refresh_from_db()
        corr.refresh_from_db()
        self.assertEqual((m.description, corr.tindakan, m.signed_by),
                         ('uji', 'asli', self.am))

    def test_ttd_yang_masuk_saat_menyimpan_tidak_hilang(self):
        """AM menandatangani di antara baca dan simpan."""
        from maintenance import views
        m = self._m('Done', 'Corrective')
        corr = self._corr(m)
        asli = views.bersihkan_pelaksana

        def sambil_ttd(nilai):
            Maintenance.objects.filter(pk=m.pk).update(
                signed_by=self.am, signed_at=timezone.now())
            return asli(nilai)

        with mock.patch.object(views, 'bersihkan_pelaksana', side_effect=sambil_ttd):
            self.client.post(reverse('corrective_edit', args=[m.pk]), self.ISIAN)
        m.refresh_from_db()
        corr.refresh_from_db()
        self.assertEqual((m.signed_by, m.description, corr.tindakan),
                         (self.am, 'uji', 'asli'))

    def test_belum_ttd_tetap_bisa_dan_tercatat(self):
        m = self._m('Done', 'Corrective')
        corr = self._corr(m)
        self.client.post(reverse('corrective_edit', args=[m.pk]), self.ISIAN)
        corr.refresh_from_db()
        self.assertEqual(corr.tindakan, 'DIUBAH')
        self.assertTrue(AuditLog.objects.filter(action='update', object_id=m.pk).exists())


class BeritaAcaraTests(_Dasar):

    def setUp(self):
        super().setUp()
        self.engineer = _user('eng_ba', 'technician', first_name='Engineer', last_name='Asli')
        self.lain = _user('lain_ba', 'viewer')

    def _ba(self, status='draft', **kw):
        return BeritaAcaraRecord.objects.create(
            jenis='lainnya', nomor_ba='001/BA', tanggal=datetime.date(2026, 12, 1),
            pelaksana='Budi', created_by=self.teknisi, ttd_status=status, **kw)

    def _ba_selesai(self):
        return self._ba('signed_am', ttd_req_to=self.engineer,
                        ttd_engineer=self.engineer, ttd_am=self.am)

    # ── Pratinjau ──
    def _pratinjau(self, ba, user):
        html = []

        class HTML:
            def __init__(self, string=None, **kw):
                html.append(string)

            def write_pdf(self):
                return b'%PDF-uji'

        self.client.force_login(user)
        with mock.patch.dict(sys.modules, {'weasyprint': types.SimpleNamespace(HTML=HTML)}):
            resp = self.client.post(reverse('ba_preview_live'), {
                'jenis': 'lainnya', 'nomor_ba': 'KARANGAN/1', 'tanggal': '2026-12-01',
                'pelaksana': 'X', 'columns_json': '["Uraian"]', 'rows_json': '[["isi"]]',
                'record_hid': encode(ba.pk)})
        return resp, ''.join(html)

    def test_pratinjau_menolak_ba_orang_lain_dan_yang_sudah_ttd(self):
        for ba, user in ((self._ba_selesai(), self.lain), (self._ba(), self.lain),
                         (self._ba_selesai(), self.teknisi)):
            with self.subTest(status=ba.ttd_status, user=user.username):
                resp, html = self._pratinjau(ba, user)
                self.assertEqual(resp.status_code, 403)
                self.assertEqual(html, '')

    def test_pratinjau_draft_sendiri_tanpa_ttd(self):
        """TTD yang (karena sebab apa pun) menempel di draft pun tidak dicetak."""
        ba = self._ba(ttd_engineer=self.engineer, ttd_am=self.am)
        resp, html = self._pratinjau(ba, self.teknisi)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('KARANGAN/1', html)
        self.assertNotIn('Engineer Asli', html)

    # ── Minta & batalkan TTD ──
    def _minta(self, ba, eng):
        return self.client.post(reverse('ba_request_sign', args=[ba.pk]),
                                {'engineer_id': eng.pk})

    def test_minta_ttd_hanya_dari_draft(self):
        ba = self._ba_selesai()
        self._minta(ba, self.teknisi)
        ba.refresh_from_db()
        self.assertEqual((ba.ttd_status, ba.ttd_req_to), ('signed_am', self.engineer))

        ba = self._ba()
        self._minta(ba, self.engineer)
        ba.refresh_from_db()
        self.assertEqual((ba.ttd_status, ba.ttd_req_to), ('menunggu_engineer', self.engineer))

    def test_engineer_nonaktif_tidak_bisa_dipilih(self):
        pergi = _user('pergi', 'technician', is_active=False)
        ba = self._ba()
        self._minta(ba, pergi)
        ba.refresh_from_db()
        self.assertEqual(ba.ttd_status, 'draft')
        self.assertNotIn(pergi, self.client.get(reverse('ba_list')).context['engineers'])

    def test_batalkan_permintaan(self):
        ba = self._ba('menunggu_engineer', ttd_req_to=self.engineer)
        url = reverse('ba_cancel_request', args=[ba.pk])
        self.assertContains(self.client.get(reverse('ba_list')), url)

        self.client.force_login(self.lain)
        self.assertNotContains(self.client.get(reverse('ba_list')), url)
        self.client.post(url)
        ba.refresh_from_db()
        self.assertEqual(ba.ttd_status, 'menunggu_engineer')     # bukan pembuatnya

        self.client.force_login(self.teknisi)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url)
        ba.refresh_from_db()
        self.assertEqual((ba.ttd_status, ba.ttd_req_to), ('draft', None))

    def test_tidak_bisa_dibatalkan_setelah_ttd(self):
        ba = self._ba('signed_engineer', ttd_req_to=self.engineer, ttd_engineer=self.engineer)
        self.client.post(reverse('ba_cancel_request', args=[ba.pk]))
        ba.refresh_from_db()
        self.assertEqual((ba.ttd_status, ba.ttd_engineer), ('signed_engineer', self.engineer))

    def test_alur_lengkap_tercatat_di_audit_log(self):
        ba = self._ba()
        self._minta(ba, self.engineer)
        self.client.force_login(self.engineer)
        self.client.post(reverse('ba_sign_engineer', args=[ba.pk]))
        self.client.force_login(self.am)
        self.client.post(reverse('ba_sign_am', args=[ba.pk]))
        ba.refresh_from_db()
        self.assertEqual((ba.ttd_status, ba.ttd_engineer, ba.ttd_am),
                         ('signed_am', self.engineer, self.am))
        self.assertIsNotNone(ba.ttd_am_at)
        self.assertEqual(
            list(AuditLog.objects.filter(model_name='Berita Acara', object_id=ba.pk)
                 .order_by('pk').values_list('action', 'detail')),
            [('status', 'Minta TTD ke Engineer Asli'),
             ('sign', 'TTD Engineer'), ('sign', 'TTD AM')])

    # ── Hapus ──
    def _hapus(self, ba):
        return self.client.post(reverse('ba_delete', args=[ba.pk]))

    def test_yang_sudah_ttd_tidak_bisa_dihapus_pembuatnya(self):
        ba = self._ba_selesai()
        self.assertNotContains(self.client.get(reverse('ba_list')),
                               reverse('ba_delete', args=[ba.pk]))
        self._hapus(ba)
        self.assertTrue(BeritaAcaraRecord.objects.filter(pk=ba.pk).exists())

    def test_superuser_boleh_dan_tercatat(self):
        ba = self._ba_selesai()
        self.client.force_login(_user('su_ba', 'viewer', is_superuser=True))
        self.assertContains(self.client.get(reverse('ba_list')),
                            reverse('ba_delete', args=[ba.pk]))
        self._hapus(ba)
        self.assertFalse(BeritaAcaraRecord.objects.exists())
        catatan = AuditLog.objects.get(action='delete', model_name='Berita Acara')
        self.assertEqual(catatan.object_id, ba.pk)
        self.assertIn('001/BA', catatan.object_repr)

    def test_draft_dan_hasil_unggah_tetap_bisa_dihapus_pembuatnya(self):
        """BA unggahan berstatus Selesai tanpa TTD digital, dan tidak punya
        halaman edit — hapus lalu unggah ulang satu-satunya cara mengoreksinya."""
        for ba in (self._ba(), self._ba('signed_am', file_upload='ba/salah.pdf')):
            with self.subTest(status=ba.ttd_status):
                self._hapus(ba)
                self.assertFalse(BeritaAcaraRecord.objects.filter(pk=ba.pk).exists())
        self.assertTrue(AuditLog.objects.filter(
            action='delete', detail__contains='ba/salah.pdf').exists())
