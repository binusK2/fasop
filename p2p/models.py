"""Commissioning Point-to-Point SCADA.

``P2P`` = satu pekerjaan commissioning di satu gardu induk (nomor
``P2P-YYYYMM-XXXX``, tanggal, pengawas & pelaksana). Di dalamnya ada
``LembarP2P`` — satu formulir baku (TM / TSS / TSD / RCD) per bay, isian
point-nya disimpan sebagai JSON yang bentuknya ditentukan p2p/formulir.py.
"""
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone

from devices.models import SiteLocation

from . import formulir


def _nomor_p2p():
    prefix = timezone.now().strftime('P2P-%Y%m-')
    last = P2P.objects.filter(nomor__startswith=prefix).order_by('-nomor').first()
    try:
        seq = int(last.nomor.split('-')[-1]) + 1 if last else 1
    except (ValueError, IndexError):
        seq = 1
    return f'{prefix}{seq:04d}'


class P2P(models.Model):
    nomor = models.CharField(max_length=25, unique=True, editable=False, verbose_name='Nomor')
    lokasi = models.ForeignKey(SiteLocation, on_delete=models.PROTECT, related_name='p2p_set',
                               verbose_name='Gardu Induk')
    nama_gi = models.CharField(
        max_length=150, verbose_name='Nama GI di formulir',
        help_text='Tertulis di baris "Nama GI" formulir, mis. BANTAENG SMELTER 150kV.')
    tanggal = models.DateField(verbose_name='Tanggal pelaksanaan')
    pekerjaan = models.CharField(max_length=200, blank=True, verbose_name='Pekerjaan',
                                 help_text='mis. Penambahan bay SMLTR-3')

    pengawas1_instansi = models.CharField(max_length=100, blank=True, default='UP2B SISTEM MAKASSAR',
                                          verbose_name='Pengawas 1 — instansi')
    pengawas1_nama = models.CharField(max_length=100, blank=True, verbose_name='Pengawas 1 — nama')
    pengawas2_instansi = models.CharField(max_length=100, blank=True, default='UPP KITRING SULSEL',
                                          verbose_name='Pengawas 2 — instansi')
    pengawas2_nama = models.CharField(max_length=100, blank=True, verbose_name='Pengawas 2 — nama')
    pelaksana_instansi = models.CharField(max_length=100, blank=True, default='PT',
                                          verbose_name='Pelaksana — instansi')
    pelaksana_nama = models.CharField(max_length=100, blank=True, verbose_name='Pelaksana — nama')

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Dibuat oleh')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Diubah oleh')
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True, verbose_name='Dihapus')
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Dihapus oleh')

    class Meta:
        verbose_name = 'Commissioning P2P'
        verbose_name_plural = 'Commissioning P2P'
        ordering = ['-tanggal', '-id']

    def __str__(self):
        return f'{self.nomor} — {self.nama_gi}'

    def save(self, *args, **kwargs):
        if not self.nomor:
            self.nomor = _nomor_p2p()
        super().save(*args, **kwargs)

    def tanda_tangan(self):
        return [
            ('Pengawas', self.pengawas1_instansi, self.pengawas1_nama),
            ('Pengawas', self.pengawas2_instansi, self.pengawas2_nama),
            ('Pelaksana', self.pelaksana_instansi, self.pelaksana_nama),
        ]


class LembarP2P(models.Model):
    JENIS_CHOICES = formulir.PILIHAN_JENIS

    p2p = models.ForeignKey(P2P, on_delete=models.CASCADE, related_name='lembar')
    jenis = models.CharField(max_length=5, choices=JENIS_CHOICES, verbose_name='Formulir')
    nama_bay = models.CharField(max_length=100, blank=True, verbose_name='Bay',
                                help_text='Mengisi kolom "Nama Bay" point baru & nama sheet Excel.')
    tanggal = models.DateField(null=True, blank=True, verbose_name='Hari / tanggal uji',
                               help_text='Kosong = ikut tanggal P2P.')
    catatan = models.TextField(blank=True, verbose_name='Catatan')
    data = models.JSONField(default=formulir.data_kosong)
    versi = models.PositiveIntegerField(default=1)
    urutan = models.PositiveIntegerField(default=0)

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Diubah oleh')
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True, verbose_name='Dihapus')
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Dihapus oleh')

    class Meta:
        verbose_name = 'Lembar P2P'
        verbose_name_plural = 'Lembar P2P'
        ordering = ['urutan', 'id']

    def __str__(self):
        return f'{self.p2p.nomor} · {self.judul_pendek}'

    @property
    def spek(self):
        return formulir.JENIS[self.jenis]

    @property
    def judul_pendek(self):
        return f'{self.spek.singkat} {self.nama_bay}'.strip()

    @property
    def tanggal_uji(self):
        return self.tanggal or self.p2p.tanggal

    def ringkas(self):
        return formulir.ringkas(self.jenis, self.data or formulir.data_kosong())
