"""Lead Measure SCADA — dua formulir yang berdiri sendiri.

``LeadMeasure`` (nomor ``LM-YYYYMM-XXXX``) = formulir LM BASIC: pengecekan
kesiapan bay SCADA di satu gardu induk (blok per bay, JSON di ``data``).
``CorrectiveLM`` (nomor ``CLM-YYYYMM-XXXX``) = formulir CORR LM: penelusuran
end-to-end satu sinyal. Keduanya dibuat terpisah (pengguna memilih jenisnya
saat membuat LM baru), masing-masing dengan gardu induk, TTD, Excel, dan PDF
sendiri. ``CorrectiveLM.lm`` hanya rujukan opsional ke LM BASIC asal
penelusurannya. Bentuk kedua formulir ditentukan lm_scada/formulir.py.
"""
from django.contrib.auth.models import User
from django.db import models
from django.urls import reverse
from django.utils import timezone

from devices import ttd
from devices.models import SiteLocation

from . import formulir

LABEL_ENGINEER = 'Engineer UP2B Sistem Makassar'
LABEL_AM = 'Assistant Manager Fasilitas Operasi'


def _nomor_berikut(model, awalan):
    prefix = timezone.now().strftime(f'{awalan}-%Y%m-')
    last = model.objects.filter(nomor__startswith=prefix).order_by('-nomor').first()
    try:
        seq = int(last.nomor.split('-')[-1]) + 1 if last else 1
    except (ValueError, IndexError):
        seq = 1
    return f'{prefix}{seq:04d}'


class _Jejak(models.Model):
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Dibuat oleh')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Diubah oleh')
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True, verbose_name='Dihapus')
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Dihapus oleh')
    versi = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        abstract = True


class _DuaTtd(models.Model):
    """TTD digital Engineer UP2B lalu AM (devices/ttd.py), dipakai kedua formulir.

    Selama ada TTD, isi formulirnya terkunci. Subkelas wajib punya ``mengetahui``
    dan ``siap_ttd`` / ``pesan_belum_siap``."""
    JENIS_DOK = 'Formulir'

    ttd_engineer = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+', verbose_name='TTD Engineer')
    ttd_engineer_nama = models.CharField(max_length=150, blank=True, verbose_name='TTD Engineer — nama')
    ttd_engineer_gambar = models.TextField(blank=True, editable=False)
    ttd_engineer_at = models.DateTimeField(null=True, blank=True, verbose_name='TTD Engineer — waktu')
    ttd_am = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+', verbose_name='TTD AM')
    ttd_am_nama = models.CharField(max_length=150, blank=True, verbose_name='TTD AM — nama')
    ttd_am_gambar = models.TextField(blank=True, editable=False)
    ttd_am_at = models.DateTimeField(null=True, blank=True, verbose_name='TTD AM — waktu')

    class Meta:
        abstract = True

    @property
    def terkunci(self):
        """Sudah ditandatangani → isi formulir tidak boleh diubah."""
        return self.ttd_engineer_at is not None or self.ttd_am_at is not None

    @property
    def status_ttd(self):
        if self.ttd_am_at:
            return 'selesai'
        if self.ttd_engineer_at:
            return 'engineer'
        return 'draft'

    @property
    def label_status_ttd(self):
        return {'selesai': 'Selesai — TTD AM', 'engineer': 'Menunggu TTD AM',
                'draft': 'Belum TTD'}[self.status_ttd]

    @property
    def slot_engineer(self):
        return ttd.slot(self, 'engineer', LABEL_ENGINEER)

    @property
    def slot_am(self):
        return ttd.slot(self, 'am', LABEL_AM)

    @property
    def nama_mengetahui(self):
        """Nama di kolom Mengetahui: penanda tangan AM bila sudah TTD."""
        return self.ttd_am_nama if self.ttd_am_at else self.mengetahui


class LeadMeasure(_DuaTtd, _Jejak):
    AREA_CHOICES = [(a, a) for a in formulir.AREA]
    TEGANGAN_CHOICES = [(t, f'{t} kV') for t in formulir.TEGANGAN]

    nomor = models.CharField(max_length=25, unique=True, editable=False, verbose_name='Nomor')
    lokasi = models.ForeignKey(SiteLocation, on_delete=models.PROTECT, related_name='lead_measure_set',
                               verbose_name='Gardu Induk')
    nama_gi = models.CharField(max_length=150, verbose_name='Lokasi di formulir',
                               help_text='Tertulis di baris "LOKASI" formulir, mis. GI Panakkukang.')
    area = models.CharField(max_length=20, choices=AREA_CHOICES, default=formulir.AREA[0],
                            verbose_name='Area')
    tegangan_kv = models.CharField(max_length=5, choices=TEGANGAN_CHOICES, blank=True,
                                   verbose_name='Tegangan GI (kV)')
    tanggal = models.DateField(verbose_name='Tanggal')
    data = models.JSONField(default=formulir.data_lm_kosong, verbose_name='Isian LM BASIC')
    pelaksana = models.JSONField(default=list, blank=True, verbose_name='Pelaksana',
                                 help_text='Maksimal 5 nama, sesuai kolom PELAKSANA formulir.')
    mengetahui = models.CharField(max_length=100, blank=True,
                                  verbose_name='Mengetahui (Asman Fasilitas Operasi)')

    JENIS_DOK = 'LM BASIC'

    class Meta:
        verbose_name = 'Lead Measure SCADA'
        verbose_name_plural = 'Lead Measure SCADA'
        ordering = ['-tanggal', '-id']

    def __str__(self):
        return f'{self.nomor} — {self.nama_gi}'

    def save(self, *args, **kwargs):
        if not self.nomor:
            self.nomor = _nomor_berikut(LeadMeasure, 'LM')
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse('lm_detail', kwargs={'pk': self.pk})

    def ringkas(self):
        return formulir.ringkas_lm(self.data)

    @property
    def siap_ttd(self):
        return bool(self.nama_bay)

    pesan_belum_siap = 'Isi LM BASIC dulu — formulir tanpa bay belum bisa ditandatangani.'

    @property
    def pelaksana_5(self):
        """Lima baris kolom PELAKSANA formulir (yang kosong tetap digambar)."""
        return ((self.pelaksana or []) + [''] * 5)[:5]

    @property
    def nama_bay(self):
        return [b['bay'] for b in (self.data or {}).get('bay') or [] if b.get('bay')]


class CorrectiveLM(_DuaTtd, _Jejak):
    JENIS_CHOICES = formulir.PILIHAN_JENIS
    PROTOKOL_CHOICES = [(p, p) for p in formulir.PROTOKOL]
    JENIS_DOK = 'Corrective LM'

    nomor = models.CharField(max_length=25, unique=True, editable=False, verbose_name='Nomor')
    lokasi = models.ForeignKey(SiteLocation, on_delete=models.PROTECT, related_name='corrective_lm_set',
                               verbose_name='Gardu Induk')
    nama_gi = models.CharField(max_length=150, verbose_name='Gardu Induk di formulir',
                               help_text='Tertulis di baris "Gardu Induk" formulir, mis. GI Panakkukang.')
    area = models.CharField(max_length=20, choices=LeadMeasure.AREA_CHOICES, default=formulir.AREA[0],
                            verbose_name='Area')
    # Rujukan opsional: LM BASIC yang isian "Tidak"-nya ditelusuri lewat formulir ini.
    lm = models.ForeignKey(LeadMeasure, on_delete=models.SET_NULL, null=True, blank=True,
                           related_name='korektif', verbose_name='Ditelusuri dari LM BASIC')
    tanggal = models.DateField(verbose_name='Tanggal')
    pelaksana = models.CharField(max_length=100, blank=True, verbose_name='Pelaksana')
    bay = models.CharField(max_length=100, blank=True, verbose_name='Bay / Peralatan')
    rtu = models.CharField(max_length=100, blank=True, verbose_name='RTU / Gateway SAS')
    nama_sinyal = models.CharField(max_length=150, blank=True, verbose_name='Nama Sinyal / Point')
    jenis_sinyal = models.CharField(max_length=3, choices=JENIS_CHOICES, verbose_name='Jenis Sinyal')
    asdu_ioa = models.CharField(max_length=50, blank=True, verbose_name='ASDU / IOA')
    protokol = models.CharField(max_length=10, choices=PROTOKOL_CHOICES, blank=True,
                                verbose_name='Protokol')
    data = models.JSONField(default=formulir.data_korektif_kosong, verbose_name='Isian daftar periksa')
    temuan = models.TextField(blank=True, verbose_name='Temuan & tindak lanjut')
    team_leader = models.CharField(max_length=100, blank=True, verbose_name='Team Leader')
    mengetahui = models.CharField(max_length=100, blank=True, verbose_name='Mengetahui')

    class Meta:
        verbose_name = 'Corrective Lead Measure'
        verbose_name_plural = 'Corrective Lead Measure'
        ordering = ['-tanggal', '-id']

    def __str__(self):
        return f'{self.nomor} — {self.judul_pendek}'

    def save(self, *args, **kwargs):
        if not self.nomor:
            self.nomor = _nomor_berikut(CorrectiveLM, 'CLM')
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse('lm_korektif_detail', kwargs={'pk': self.pk})

    @property
    def judul_pendek(self):
        bagian = [self.jenis_sinyal, self.bay, self.nama_sinyal]
        return ' · '.join(b for b in bagian if b)

    def ringkas(self):
        return formulir.ringkas_korektif(self.jenis_sinyal, self.data)

    @property
    def siap_ttd(self):
        return bool(self.bay or self.nama_sinyal)

    pesan_belum_siap = 'Isi bay atau nama sinyal dulu — formulir tanpa identitas sinyal belum bisa ditandatangani.'

    @property
    def lm_asal(self):
        """LM BASIC asal penelusuran, hanya bila masih ada."""
        return self.lm if self.lm_id and not self.lm.is_deleted else None
