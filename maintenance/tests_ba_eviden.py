"""Tata letak foto eviden di PDF Berita Acara: selalu dua kolom.

Dulu foto disusun flex-wrap tanpa lebar kolom, sehingga foto potret masuk tiga
per baris dan yang di tepi terpotong kertas.
"""
import re

from django.template.loader import render_to_string
from django.test import SimpleTestCase

TEMPLATE = {
    'ba_generic':      'UP2B/FML/04-1014',
    'ba_pemasangan':   'UP2B/FML/04-1014',
    'ba_pembongkaran': 'UP2B/FML/04-1014',
    'ba_penggantian':  'UP2B/FML/04-1014',
    'ba_gangguan':     'UP2B/FML/04-1013',
}


class TataLetakEvidenTests(SimpleTestCase):
    def _html(self, nama, jumlah):
        return render_to_string(f'maintenance/pdf/{nama}.html', {
            'eviden_list': [{'b64': f'FOTO{i}', 'mime': 'image/jpeg', 'catatan': f'ket {i}'}
                            for i in range(jumlah)],
        })

    def test_dua_foto_per_baris(self):
        for nama, nomor in TEMPLATE.items():
            for jumlah in (1, 2, 5, 6):
                with self.subTest(template=nama, jumlah=jumlah):
                    html = self._html(nama, jumlah)
                    baris = re.findall(r'<tr class="ev-baris">(.*?)</tr>', html, re.S)
                    isi = [re.findall(r'FOTO\d+', b) for b in baris]
                    semua = [f'FOTO{i}' for i in range(jumlah)]
                    self.assertEqual(isi, [semua[i:i + 2] for i in range(0, jumlah, 2)])
                    # Baris ganjil tetap dua sel, kecuali foto tunggal (di tengah).
                    for b in baris:
                        self.assertEqual(b.count('class="ev-sel"'), 1 if jumlah == 1 else 2)
                    eviden = html[html.index('<table class="ev-tbl">'):]
                    self.assertIn(nomor, eviden)
                    self.assertNotIn('flex-wrap', html)

    def test_tanpa_foto_tanpa_halaman_eviden(self):
        for nama in TEMPLATE:
            with self.subTest(template=nama):
                self.assertNotIn('ev-tbl', self._html(nama, 0))
