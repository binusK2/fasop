"""
Panel — catatan pelengkap: panel merk/tipe apa, untuk peralatan apa, di mana.

Sengaja BUKAN devices.Device: panel tidak dihitung sebagai aset (dashboard,
Health Index, inspeksi, Lead Measure, API) dan tidak punya pemeliharaan. Karena
tabelnya terpisah, tidak ada satu pun query di app lain yang perlu
mengecualikannya. Yang dipakai bersama hanya master lokasi.
"""
from django.contrib.auth.models import User
from django.db import models


class Panel(models.Model):
    lokasi = models.ForeignKey(
        'devices.SiteLocation', on_delete=models.PROTECT,
        related_name='panel_set', verbose_name='Lokasi / GI',
    )
    untuk_peralatan = models.CharField(
        max_length=150, verbose_name='Panel untuk Peralatan',
        help_text='Peralatan yang terpasang di panel ini.',
    )
    merk = models.CharField(max_length=100, blank=True, verbose_name='Merk')
    tipe = models.CharField(max_length=100, blank=True, verbose_name='Type')
    asset_id = models.CharField(
        max_length=30, blank=True, verbose_name='Asset ID',
        help_text='Nomor identitas aset (angka). Kosongkan jika tidak ada.',
    )
    posisi = models.CharField(
        max_length=150, blank=True, verbose_name='Ruang / Posisi',
        help_text='Letak panel di lokasi itu, atau kode panelnya.',
    )
    tahun_pasang = models.PositiveIntegerField(null=True, blank=True, verbose_name='Tahun Pasang')
    keterangan = models.TextField(blank=True, verbose_name='Keterangan')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='panel_dibuat', verbose_name='Ditambahkan oleh')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='panel_diubah', verbose_name='Diubah oleh')
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='panel_dihapus', verbose_name='Dihapus oleh')
    is_deleted = models.BooleanField(default=False, db_index=True, verbose_name='Terhapus')

    class Meta:
        verbose_name = 'Panel'
        verbose_name_plural = 'Panel'
        ordering = ['lokasi__nama', 'untuk_peralatan', 'id']

    def __str__(self):
        return f'Panel {self.untuk_peralatan} — {self.lokasi}'
