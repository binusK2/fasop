"""Lead Measure per bidang — progress yang dihitung dari data FASOP lain.

Sebagian besar angkanya TIDAK disimpan: pemeliharaan Preventive (dan form offline)
dibaca langsung dari app ``maintenance`` (``lead_measure/umum.py``). Yang disimpan di
sini hanya isian manual yang memang tidak punya sumber lain di FASOP: status
pemasangan monitoring baterai, kegiatan scanning setting pembangkit (SCAN KIT), dan
target manual per LM per tahun.
"""
from django.contrib.auth.models import User
from django.core.validators import MaxValueValidator, MinValueValidator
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


class TargetLeadMeasure(models.Model):
    """Target manual satu LM untuk satu tahun.

    Tanpa baris ini target = jumlah populasi (semua perangkat/GI yang dihitung). Diisi bila
    target LM tahun itu ditetapkan berbeda, atau untuk LM yang belum punya data populasi
    (mis. LM Prosis 2). ``kode`` sengaja tanpa ``choices`` — daftar LM hidup di modul per
    bidang (``telekomunikasi.LM``, ``prosis.LM``), dan mengganti judulnya tidak boleh
    melahirkan migrasi. Form halaman Target hanya menerima kode yang terdaftar.

    Target manual berlaku untuk seluruh UP2B; saat dashboard disaring per ULTG, target
    kembali ke populasi ULTG itu (target satu angka tidak bisa dibagi per ULTG)."""

    kode = models.CharField(max_length=10, verbose_name='Kode LM')
    tahun = models.PositiveSmallIntegerField(verbose_name='Tahun')
    target = models.PositiveIntegerField(null=True, blank=True, verbose_name='Target',
                                         help_text='Kosong = ikuti jumlah populasi.')
    keterangan = models.CharField(max_length=255, blank=True, verbose_name='Keterangan')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Diubah oleh')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Target Lead Measure'
        verbose_name_plural = 'Target Lead Measure'
        ordering = ['-tahun', 'kode']
        constraints = [models.UniqueConstraint(fields=['kode', 'tahun'], name='lead_target_kode_tahun_unik')]

    def __str__(self):
        return f'{self.kode} {self.tahun}: {self.target if self.target is not None else "populasi"}'


class ScanKit(models.Model):
    """LM Prosis 2 (SCAN KIT) — satu kegiatan scanning kesesuaian setting proteksi
    pembangkit terhadap Grid Code.

    Bentuknya mengikuti baris monitoring LM UIP3BSUL (sheet PROSIS): lokasi, jumlah unit yang
    di-scan, tanggal, ketidaksesuaian, tindak lanjut, pelaksana. Realisasi LM = jumlah
    ``jumlah`` (unit), bukan jumlah baris — satu kunjungan ke PLTU yang memeriksa dua unit
    terhitung dua, sama seperti di Excel.

    TTD AM: Asisten Manager (atau superuser) mengesahkan isian. Yang belum disahkan tetap
    terhitung sebagai realisasi, ditandai "belum TTD" — aturan yang sama dengan pemeliharaan
    yang masih Open dan form offline yang menunggu validasi. Selama sudah di-TTD, isian
    terkunci (tidak bisa diubah/dihapus) sampai TTD-nya dibatalkan.

    Hapus = soft delete (``is_deleted``), dipulihkan dari Admin. Query baru wajib menambah
    ``is_deleted=False`` sendiri — tidak ada manager penyaring."""

    tanggal = models.DateField(verbose_name='Tanggal scanning')
    lokasi = models.ForeignKey(SiteLocation, on_delete=models.PROTECT, related_name='scan_kit',
                               verbose_name='Lokasi / pembangkit')
    jumlah = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(999)], verbose_name='Jumlah unit di-scan',
        help_text='Unit pembangkit / rele yang setting-nya diperiksa pada kegiatan ini.')
    pelaksana = models.CharField(max_length=255, verbose_name='Pelaksana')
    ketidaksesuaian = models.TextField(blank=True, verbose_name='Ketidaksesuaian',
                                       help_text='Kosongkan bila semua setting sesuai Grid Code.')
    tindak_lanjut = models.TextField(blank=True, verbose_name='Tindak lanjut')

    ttd_am = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                               verbose_name='TTD Asisten Manager')
    ttd_am_nama = models.CharField(max_length=150, blank=True, verbose_name='Nama penanda tangan')
    ttd_am_at = models.DateTimeField(null=True, blank=True, verbose_name='Waktu TTD')

    is_deleted = models.BooleanField(default=False, verbose_name='Terhapus')
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Dihapus oleh')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Dibuat oleh')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Diubah oleh')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Scan KIT (LM Prosis 2)'
        verbose_name_plural = 'Scan KIT (LM Prosis 2)'
        ordering = ['-tanggal', '-pk']
        indexes = [models.Index(fields=['tanggal'], name='lead_scankit_tanggal')]

    def __str__(self):
        return f'{self.lokasi.nama} — {self.tanggal:%d-%m-%Y} ({self.jumlah} unit)'

    @property
    def sudah_ttd(self):
        return self.ttd_am_at is not None

    @property
    def ada_temuan(self):
        return bool((self.ketidaksesuaian or '').strip())
