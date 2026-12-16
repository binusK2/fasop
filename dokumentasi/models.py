from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.contrib.auth.models import User
from devices.models import Device
from django.utils import timezone
import os
import re


def slugify_simple(text):
    text = str(text).strip().upper()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s]+', '_', text)
    return text[:40]


DOKUMENTASI_ALLOWED_EXTENSIONS = ['pdf', 'doc', 'docx', 'xls', 'xlsx', 'jpg', 'jpeg', 'png']
DOKUMENTASI_MAX_UPLOAD_SIZE = 20 * 1024 * 1024


def validate_dokumentasi_file_size(file_obj):
    if file_obj.size > DOKUMENTASI_MAX_UPLOAD_SIZE:
        raise ValidationError('Ukuran file maksimal 20 MB.')


dokumentasi_file_validators = [
    FileExtensionValidator(allowed_extensions=DOKUMENTASI_ALLOWED_EXTENSIONS),
    validate_dokumentasi_file_size,
]


# ── Setting Rele ────────────────────────────────────────────────────────────

def setting_file_upload(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.pdf'
    nama = slugify_simple(instance.device.nama if instance.device_id else 'DEVICE')
    tgl = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    return f'dokumentasi/setting/{nama}_{tgl}{ext}'


def _generate_nomor_sr():
    prefix = timezone.now().strftime('SR-%Y%m-')
    last = SettingRele.objects.filter(nomor__startswith=prefix).order_by('-nomor').first()
    if last:
        try:
            seq = int(last.nomor.split('-')[-1]) + 1
        except (ValueError, IndexError):
            seq = 1
    else:
        seq = 1
    return f'{prefix}{seq:04d}'


TIPE_SETTING_CHOICES = (
    ('oc_ground',    'OC Ground'),
    ('oc_phase',     'OC Phase'),
    ('ef',           'Earth Fault (EF)'),
    ('differential', 'Differential'),
    ('distance',     'Distance'),
    ('ds',           'Defense Scheme (DS)'),
    ('master_trip',  'Master Trip'),
    ('ufls',         'UFLS'),
    ('lainnya',      'Lainnya'),
)


class SettingRele(models.Model):
    STATUS_CHOICES = (
        ('draft',            'Draft'),
        ('on_check',         'On Check'),
        ('perlu_perbaikan',  'Perlu Perbaikan'),
        ('uptodate',         'Up to Date'),
    )

    nomor        = models.CharField(max_length=25, unique=True, editable=False, verbose_name='Nomor')
    device       = models.ForeignKey(Device, on_delete=models.CASCADE, related_name='setting_rele', verbose_name='Perangkat Rele')
    judul        = models.CharField(max_length=200, verbose_name='Judul')
    tipe_setting = models.CharField(max_length=20, choices=TIPE_SETTING_CHOICES, blank=True, verbose_name='Tipe Setting')
    penyulang_bay = models.CharField(max_length=100, blank=True, verbose_name='Penyulang / Bay')
    tanggal      = models.DateField(verbose_name='Tanggal')
    versi        = models.CharField(max_length=50, blank=True, verbose_name='Versi / Revisi')
    file_setting = models.FileField(
        upload_to=setting_file_upload,
        null=True,
        blank=True,
        validators=dokumentasi_file_validators,
        verbose_name='File Setting',
    )
    keterangan   = models.TextField(blank=True, verbose_name='Keterangan')
    checker      = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='setting_rele_checked', verbose_name='Checker')
    tanggal_cek  = models.DateField(null=True, blank=True, verbose_name='Tanggal Cek')
    status       = models.CharField(max_length=25, choices=STATUS_CHOICES, default='draft', verbose_name='Status')
    catatan_perbaikan = models.TextField(blank=True, verbose_name='Catatan Perbaikan',
                                         help_text='Diisi checker saat mengembalikan dokumen untuk diperbaiki')
    created_by   = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='setting_rele_dibuat', verbose_name='Dibuat Oleh')
    created_at   = models.DateTimeField(auto_now_add=True)
    updated_at   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-tanggal', '-created_at']
        verbose_name = 'Setting Rele'
        verbose_name_plural = 'Setting Rele'

    def __str__(self):
        return f'{self.nomor} — {self.device.nama}'

    def save(self, *args, **kwargs):
        if not self.nomor:
            self.nomor = _generate_nomor_sr()
        if not self.pk and not self.versi:
            self.versi = '0001'
        super().save(*args, **kwargs)

    @property
    def file_ext(self):
        if self.file_setting:
            return os.path.splitext(self.file_setting.name)[1].lower().lstrip('.')
        return ''


# ── Gambar Device ────────────────────────────────────────────────────────────

TIPE_GAMBAR_CHOICES = (
    ('wiring',      'Wiring Diagram'),
    ('single_line', 'Single Line Diagram'),
    ('skema',       'Skema Proteksi'),
    ('panel',       'Layout Panel'),
    ('lainnya',     'Lainnya'),
)


def gambar_upload(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.pdf'
    nama = slugify_simple(instance.device.nama if instance.device_id else 'DEVICE')
    tgl = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    return f'dokumentasi/gambar/{nama}_{tgl}{ext}'


def _generate_nomor_gr():
    prefix = timezone.now().strftime('GR-%Y%m-')
    last = GambarDevice.objects.filter(nomor__startswith=prefix).order_by('-nomor').first()
    if last:
        try:
            seq = int(last.nomor.split('-')[-1]) + 1
        except (ValueError, IndexError):
            seq = 1
    else:
        seq = 1
    return f'{prefix}{seq:04d}'


class GambarDevice(models.Model):
    nomor        = models.CharField(max_length=25, unique=True, editable=False, verbose_name='Nomor')
    device       = models.ForeignKey(Device, on_delete=models.CASCADE, related_name='gambar_device', verbose_name='Perangkat')
    judul        = models.CharField(max_length=200, verbose_name='Judul')
    tipe         = models.CharField(max_length=20, choices=TIPE_GAMBAR_CHOICES, default='wiring', verbose_name='Tipe Gambar')
    nomor_gambar = models.CharField(max_length=100, blank=True, verbose_name='Nomor Gambar')
    skala        = models.CharField(max_length=30, blank=True, verbose_name='Skala', help_text='Contoh: 1:100, NTS, A3')
    tanggal      = models.DateField(verbose_name='Tanggal')
    versi        = models.CharField(max_length=50, blank=True, verbose_name='Versi / Revisi')
    file_gambar  = models.FileField(
        upload_to=gambar_upload,
        null=True,
        blank=True,
        validators=dokumentasi_file_validators,
        verbose_name='File Gambar',
    )
    keterangan   = models.TextField(blank=True, verbose_name='Keterangan')
    checker      = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='gambar_device_checked', verbose_name='Checker')
    tanggal_cek  = models.DateField(null=True, blank=True, verbose_name='Tanggal Cek')
    created_by   = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='gambar_device_dibuat', verbose_name='Dibuat Oleh')
    created_at   = models.DateTimeField(auto_now_add=True)
    updated_at   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-tanggal', '-created_at']
        verbose_name = 'Gambar / Wiring Diagram'
        verbose_name_plural = 'Gambar / Wiring Diagram'

    def __str__(self):
        return f'{self.nomor} — {self.device.nama}'

    def save(self, *args, **kwargs):
        if not self.nomor:
            self.nomor = _generate_nomor_gr()
        super().save(*args, **kwargs)

    @property
    def file_ext(self):
        if self.file_gambar:
            return os.path.splitext(self.file_gambar.name)[1].lower().lstrip('.')
        return ''

    @property
    def is_image(self):
        return self.file_ext in ('jpg', 'jpeg', 'png', 'svg')


# ── Tabel Data (tabel dinamis) ──────────────────────────────────────────────
#
# Tabel bebas yang kolom & barisnya ditentukan pengguna sendiri — daftar IP
# IEC 104 RTU, data settingan, dan data tabular lain yang selama ini hidup di
# spreadsheet terpisah. Logika (validasi, simpan, duplikat, Excel) ada di
# dokumentasi/tabel_data.py; model di sini hanya penyimpanannya.
#
# Isi sel disimpan per baris sebagai JSON {kunci_kolom: teks}, BUKAN per posisi
# kolom: kolom bisa digeser, diganti nama, atau dihapus tanpa menyentuh isi
# baris lain. `kunci` kolom/baris adalah teks acak pendek yang stabil, bukan PK
# — editor di browser bisa membuat baris/kolom baru tanpa menunggu server.

def _generate_nomor_tb():
    prefix = timezone.now().strftime('TB-%Y%m-')
    last = TabelData.objects.filter(nomor__startswith=prefix).order_by('-nomor').first()
    if last:
        try:
            seq = int(last.nomor.split('-')[-1]) + 1
        except (ValueError, IndexError):
            seq = 1
    else:
        seq = 1
    return f'{prefix}{seq:04d}'


class TabelData(models.Model):
    nomor     = models.CharField(max_length=25, unique=True, editable=False, verbose_name='Nomor')
    judul     = models.CharField(max_length=200, verbose_name='Judul')
    deskripsi = models.TextField(blank=True, verbose_name='Deskripsi')
    versi     = models.PositiveIntegerField(
        default=1, verbose_name='Versi',
        help_text='Naik setiap kali isi tabel disimpan. Dipakai menolak simpanan '
                  'dari halaman yang dibuka sebelum orang lain menyimpan.',
    )

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='tabel_data_dibuat', verbose_name='Dibuat Oleh')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='tabel_data_diubah', verbose_name='Diubah Oleh')
    updated_at = models.DateTimeField(auto_now=True)

    is_deleted = models.BooleanField(default=False, db_index=True, verbose_name='Terhapus')
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='tabel_data_dihapus', verbose_name='Dihapus Oleh')

    class Meta:
        ordering = ['-updated_at']
        verbose_name = 'Tabel Data'
        verbose_name_plural = 'Tabel Data'

    def __str__(self):
        return f'{self.nomor} — {self.judul}'

    def save(self, *args, **kwargs):
        if not self.nomor:
            self.nomor = _generate_nomor_tb()
        super().save(*args, **kwargs)


class KolomTabel(models.Model):
    DUPLIKAT_CHOICES = (
        ('',         'Tidak dicek'),
        ('kolom',    'Oranye — nilai sama di kolom ini'),
        ('gabungan', 'Merah — kombinasi kolom bertanda merah sama'),
    )

    tabel    = models.ForeignKey(TabelData, on_delete=models.CASCADE, related_name='kolom')
    kunci    = models.CharField(max_length=16)
    nama     = models.CharField(max_length=150, verbose_name='Nama Kolom')
    kelompok = models.CharField(max_length=100, blank=True, verbose_name='Kelompok',
                                help_text='Judul di atas beberapa kolom, mis. "Addressing".')
    urutan   = models.PositiveIntegerField(default=0)
    duplikat = models.CharField(max_length=10, choices=DUPLIKAT_CHOICES, blank=True, default='',
                                verbose_name='Penanda Duplikat')

    class Meta:
        ordering = ['urutan', 'id']
        unique_together = ('tabel', 'kunci')
        verbose_name = 'Kolom Tabel'
        verbose_name_plural = 'Kolom Tabel'

    def __str__(self):
        return self.nama


class BarisTabel(models.Model):
    tabel  = models.ForeignKey(TabelData, on_delete=models.CASCADE, related_name='baris')
    kunci  = models.CharField(max_length=16)
    urutan = models.PositiveIntegerField(default=0)
    nilai  = models.JSONField(default=dict, blank=True)  # {kunci_kolom: teks}; sel kosong tidak disimpan

    class Meta:
        ordering = ['urutan', 'id']
        unique_together = ('tabel', 'kunci')
        verbose_name = 'Baris Tabel'
        verbose_name_plural = 'Baris Tabel'

    def __str__(self):
        return f'{self.tabel_id}:{self.kunci}'


class RevisiTabel(models.Model):
    """Salinan utuh isi tabel SETELAH tiap simpan — jalan pulang kalau ada
    yang menghapus kolom/baris tanpa sengaja. Dipangkas ke MAKS_REVISI terakhir
    per tabel (dokumentasi/tabel_data.py)."""
    tabel       = models.ForeignKey(TabelData, on_delete=models.CASCADE, related_name='revisi')
    versi       = models.PositiveIntegerField()
    isi         = models.JSONField()
    # Disalin dari `isi` supaya halaman Riwayat cukup .defer('isi') — tabel
    # ribuan baris × puluhan revisi tidak perlu diurai hanya untuk menghitung.
    jumlah_kolom = models.PositiveIntegerField(default=0)
    jumlah_baris = models.PositiveIntegerField(default=0)
    ringkasan   = models.CharField(max_length=255, blank=True)
    dibuat_oleh = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    dibuat_pada = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-versi']
        unique_together = ('tabel', 'versi')
        verbose_name = 'Revisi Tabel'
        verbose_name_plural = 'Revisi Tabel'

    def __str__(self):
        return f'{self.tabel_id} v{self.versi}'
