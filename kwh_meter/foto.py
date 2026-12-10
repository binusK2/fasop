"""
Foto peralatan kWh Meter — validasi unggahan dan penyimpanan + thumbnail.

Satu-satunya jalur yang membuat FotoKwhMeter dari form (halaman detail maupun
form tambah/edit meter), supaya aturan berkasnya tidak bisa berbeda antar
halaman.

Setiap berkas divalidasi lewat forms.ImageField (Pillow membaca ISINYA, bukan
namanya) lalu formatnya dibatasi ke foto biasa. Model yang dibuat dengan
objects.create() tidak pernah menjalankan validator field — lubang yang sama
pernah meloloskan .exe di Berita Acara — jadi jangan menyimpan berkas foto
tanpa lewat MultiFotoField.
"""
from django import forms
from django.core.exceptions import ValidationError

from devices.photo_utils import make_thumbnail

from .models import FotoKwhMeter

MAKS_FOTO_SEKALI = 10
MAKS_UKURAN_MB = 10
# MPO = JPEG multi-gambar dari sebagian kamera HP. Format lain (EPS, TIFF, BMP,
# ...) ditolak walau Pillow bisa membukanya: browser tidak menampilkannya, dan
# EPS dirender lewat Ghostscript (lihat devices.apps.matikan_ghostscript).
FORMAT_DIIZINKAN = {'JPEG', 'MPO', 'PNG', 'WEBP'}


class MultiFotoInput(forms.FileInput):
    allow_multiple_selected = True


class MultiFotoField(forms.ImageField):
    """Beberapa foto sekaligus; mengembalikan list berkas yang sudah tervalidasi."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', MultiFotoInput(attrs={
            'accept': 'image/jpeg,image/png,image/webp',
            'class': 'form-control form-control-sm',
        }))
        kwargs.setdefault('required', False)
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        berkas = [d for d in (data if isinstance(data, (list, tuple)) else [data]) if d]
        if not berkas:
            if self.required:
                raise ValidationError('Pilih minimal satu foto.', code='required')
            return []
        if len(berkas) > MAKS_FOTO_SEKALI:
            raise ValidationError(f'Maksimal {MAKS_FOTO_SEKALI} foto sekali unggah '
                                  f'(dipilih {len(berkas)}).', code='terlalu_banyak')
        tunggal = super().clean
        hasil, salah = [], []
        for f in berkas:
            if f.size > MAKS_UKURAN_MB * 1024 * 1024:
                salah.append(f'{f.name}: lebih dari {MAKS_UKURAN_MB} MB.')
                continue
            try:
                bersih = tunggal(f, initial)
            except ValidationError:
                salah.append(f'{f.name}: bukan berkas gambar yang valid.')
                continue
            fmt = getattr(getattr(bersih, 'image', None), 'format', None)
            if fmt not in FORMAT_DIIZINKAN:
                salah.append(f'{f.name}: format {fmt or "tidak dikenal"} tidak didukung '
                             f'(pakai JPG, PNG, atau WebP).')
                continue
            hasil.append(bersih)
        if salah:
            raise ValidationError(salah)
        return hasil


class FotoUnggahForm(forms.Form):
    """Form unggah foto di halaman detail meter."""
    foto = MultiFotoField(required=True, label='Foto peralatan')
    keterangan = forms.CharField(
        max_length=200, required=False, label='Keterangan',
        widget=forms.TextInput(attrs={'class': 'form-control form-control-sm',
                                      'list': 'saran-ket-foto',
                                      'placeholder': 'mis. Nameplate / pelat nama'}),
    )


def simpan_foto(meter, berkas_list, keterangan, user):
    """Simpan berkas (hasil MultiFotoField) sebagai FotoKwhMeter + thumbnail-nya."""
    dibuat = []
    for berkas in berkas_list:
        foto = FotoKwhMeter(meter=meter, keterangan=(keterangan or '').strip(),
                            diunggah_oleh=user)
        kecil = make_thumbnail(berkas)          # None kalau gagal — galeri memakai foto asli
        foto.foto.save(berkas.name, berkas, save=False)
        if kecil:
            foto.thumbnail.save('kecil.jpg', kecil, save=False)
        foto.save()
        dibuat.append(foto)
    return dibuat
