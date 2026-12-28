"""Peta dasar Leaflet di Daftar Site dan Peta Jaringan."""
from urllib.parse import urlsplit
import re

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import UserProfile


class PetaDasarTests(TestCase):

    def setUp(self):
        user = User.objects.create_user('peta', password='x', is_superuser=True)
        UserProfile.objects.update_or_create(user=user, defaults={'force_password_change': False})
        self.client.force_login(user)

    def test_tile_diizinkan_csp_dan_mengirim_referer(self):
        for nama in ('lokasi_list', 'peta_jaringan'):
            with self.subTest(halaman=nama):
                resp = self.client.get(reverse(nama))
                self.assertEqual(resp.status_code, 200)
                html = resp.content.decode()
                self.assertNotIn('cartocdn', html)
                self.assertIn('petaDasar().addTo(map)', html)
                tile = re.findall(r"L\.tileLayer\('([^']+)'", html)
                self.assertEqual(len(tile), 1)
                host = urlsplit(tile[0])
                img = resp.headers['Content-Security-Policy'].split('img-src')[1].split(';')[0].split()
                self.assertIn(f'{host.scheme}://{host.netloc}', img)
                # Tanpa Referer, OpenStreetMap mengirim gambar "Access blocked".
                self.assertIn("referrerPolicy: 'strict-origin-when-cross-origin'", html)
