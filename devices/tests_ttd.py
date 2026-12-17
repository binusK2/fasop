"""Tanda tangan digital dokumen formulir (devices/ttd.py) + helper PDF (fasop/pdf.py).

``MediaTtdMixin``/``beri_ttd`` dipakai juga tes LM SCADA & P2P: gambar tanda
tangan Profil ditulis ke MEDIA_ROOT sementara, bukan ke media sungguhan.
"""
import base64
import io
import shutil
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from PIL import Image

from devices import ttd
from devices.tests_management import _user
from fasop import pdf

MEDIA_TES = tempfile.mkdtemp(prefix='fasop_tes_ttd_')


def gambar_bytes(fmt='PNG', ukuran=(1200, 400)):
    buf = io.BytesIO()
    Image.new('RGBA' if fmt == 'PNG' else 'RGB', ukuran, (20, 40, 160)).save(buf, fmt)
    return buf.getvalue()


def beri_ttd(user, fmt='PNG', nama='ttd.png'):
    """Unggah gambar tanda tangan ke Profil user (MEDIA_ROOT harus sudah di-override)."""
    p = user.profile
    p.signature.save(nama, ContentFile(gambar_bytes(fmt)), save=True)
    return user


class MediaTtdMixin:
    """MEDIA_ROOT sementara untuk satu kelas tes (mixin: override_settings
    sebagai dekorator hanya boleh di subclass SimpleTestCase)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_tes = override_settings(MEDIA_ROOT=MEDIA_TES)
        cls._media_tes.enable()

    @classmethod
    def tearDownClass(cls):
        cls._media_tes.disable()
        super().tearDownClass()
        shutil.rmtree(MEDIA_TES, ignore_errors=True)


class WeasyPalsu:
    """Pengganti modul weasyprint: menyimpan HTML yang dirender, mengembalikan PDF palsu."""

    def __init__(self):
        self.html = []

        def _html(string):
            self.html.append(string)
            return SimpleNamespace(write_pdf=lambda: b'%PDF-1.7 palsu')
        self.HTML = _html

    def pasang(self):
        return mock.patch.dict(sys.modules, {'weasyprint': self})


class TtdTest(MediaTtdMixin, TestCase):

    def test_peran_penanda_tangan(self):
        tek, am = _user('tek', 'technician'), _user('am', 'asisten_manager')
        mgmt, viewer = _user('mgmt', 'management'), _user('vw', 'viewer')
        su = _user('su', 'technician', superuser=True)
        self.assertTrue(ttd.bisa_ttd(tek, 'engineer'))
        self.assertFalse(ttd.bisa_ttd(tek, 'am'))
        self.assertTrue(ttd.bisa_ttd(am, 'am'))
        self.assertFalse(ttd.bisa_ttd(am, 'engineer'))
        for u in (mgmt, viewer):
            for peran in ('engineer', 'am'):
                self.assertFalse(ttd.bisa_ttd(u, peran))
        self.assertTrue(ttd.bisa_ttd(su, 'engineer') and ttd.bisa_ttd(su, 'am'))
        self.assertFalse(ttd.bisa_ttd(tek, 'peran-karangan'))

    def test_gambar_disalin_sebagai_png_kecil(self):
        tek = beri_ttd(_user('tek', 'technician'), fmt='JPEG', nama='ttd.jpg')
        uri = ttd.gambar_ttd(tek)
        self.assertTrue(uri.startswith('data:image/png;base64,'))
        img = Image.open(io.BytesIO(base64.b64decode(uri.split(',', 1)[1])))
        self.assertEqual(img.format, 'PNG')
        self.assertLessEqual(img.width, ttd.UKURAN_MAKS[0])
        self.assertLessEqual(img.height, ttd.UKURAN_MAKS[1])

    def test_tanpa_gambar_atau_format_asing_ditolak(self):
        tek = _user('tek', 'technician')
        with self.assertRaisesMessage(ttd.TtdTidakSiap, 'Profil'):
            ttd.gambar_ttd(tek)
        # TIFF bisa dibuka Pillow, tapi bukan format tanda tangan yang diterima.
        beri_ttd(tek, fmt='TIFF', nama='ttd.png')
        with self.assertRaisesMessage(ttd.TtdTidakSiap, 'TIFF'):
            ttd.gambar_ttd(tek)
        tek.profile.signature.save('rusak.png', ContentFile(b'bukan gambar'), save=True)
        with self.assertRaisesMessage(ttd.TtdTidakSiap, 'tidak bisa dibaca'):
            ttd.gambar_ttd(tek)


class PdfTest(TestCase):

    def test_pdf_dari_weasyprint(self):
        palsu = WeasyPalsu()
        with palsu.pasang(), mock.patch.object(pdf, 'render_to_string', return_value='<html><body>x</body></html>'):
            resp = pdf.respons_pdf('apa.html', {}, 'Dokumen Uji.pdf')
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertIn('Dokumen Uji.pdf', resp['Content-Disposition'])
        self.assertEqual(resp.content, b'%PDF-1.7 palsu')

    def test_tanpa_weasyprint_jadi_html_cetak(self):
        with mock.patch.dict(sys.modules, {'weasyprint': None}), \
                mock.patch.object(pdf, 'render_to_string', return_value='<html><body><p>isi</p></body></html>'):
            resp = pdf.respons_pdf('apa.html', {}, 'Dokumen Uji.pdf')
        isi = resp.content.decode()
        self.assertTrue(resp['Content-Type'].startswith('text/html'))
        self.assertIn('Ctrl+P', isi)
        self.assertIn('<p>isi</p>', isi)
        self.assertLess(isi.index('Ctrl+P'), isi.index('<p>isi</p>'))
        # wsgiref (runserver) menolak header yang bukan str persis — SafeString pun ditolak.
        self.assertIs(type(resp['X-PDF-Cadangan']), str)

    def test_logo_data_uri(self):
        self.assertTrue(pdf.data_uri_static('img/pln_logo_conv.png').startswith('data:image/png;base64,'))
        self.assertEqual(pdf.data_uri_static('img/tidak-ada.png'), '')
