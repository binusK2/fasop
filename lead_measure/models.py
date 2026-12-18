"""Lead Measure per bidang — progress yang dihitung dari data FASOP lain.

Sebagian besar angkanya TIDAK disimpan: pemeliharaan Preventive dibaca langsung
dari app ``maintenance`` (lead_measure/telekomunikasi.py). Yang disimpan di sini
hanya isian manual yang memang tidak punya sumber lain di FASOP.
"""
from django.contrib.auth.models import User
from django.db import models

from devices.models import SiteLocation


class MonitoringBaterai(models.Model):
    """LM Telekomunikasi 2 — pemasangan online monitoring battery 48 V, satu baris per GI.

    Isian manual. GI yang ditargetkan tidak ditentukan di sini, melainkan dari
    rectifier 48 V yang terdaftar di Peralatan (``telekomunikasi.perangkat_rectifier``);
    baris ini hanya mencatat status pemasangannya. GI tanpa baris = belum terpasang."""

    BELUM, PROSES, TERPASANG, TIDAK_TARGET = 'belum', 'proses', 'terpasang', 'tidak_target'
    STATUS_CHOICES = (
        (BELUM, 'Belum terpasang'),
        (PROSES, 'Dalam pemasangan'),
        (TERPASANG, 'Terpasang'),
        (TIDAK_TARGET, 'Tidak ditargetkan'),
    )

    lokasi = models.OneToOneField(SiteLocation, on_delete=models.PROTECT, related_name='monitoring_baterai',
                                  verbose_name='Gardu Induk')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=BELUM, verbose_name='Status')
    tanggal_pasang = models.DateField(null=True, blank=True, verbose_name='Tanggal terpasang')
    perangkat = models.CharField(max_length=150, blank=True, verbose_name='Perangkat monitoring',
                                 help_text='Merk / tipe perangkat online monitoring yang dipasang.')
    keterangan = models.TextField(blank=True, verbose_name='Keterangan')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Dibuat oleh')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Diubah oleh')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Monitoring Baterai 48 V (LM Telekomunikasi)'
        verbose_name_plural = 'Monitoring Baterai 48 V (LM Telekomunikasi)'
        ordering = ['lokasi__nama']

    def __str__(self):
        return f'{self.lokasi.nama} — {self.get_status_display()}'
