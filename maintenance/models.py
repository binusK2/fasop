from django.core.exceptions import ValidationError
from django.db import models
from devices.models import Device
from django.contrib.auth.models import User
from django.utils import timezone
import os
import re


def slugify_simple(text):
    text = str(text).strip().upper()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s]+', '_', text)
    return text[:40]


def validate_ba_file_size(file_obj):
    if file_obj.size > 20 * 1024 * 1024:
        raise ValidationError('Ukuran file BA maksimal 20 MB.')


# File BA hasil upload hanya PDF atau Word. Atribut accept di
# ba_upload.html hanya penyaring pemilih file di browser (mudah dilewati);
# penegakannya di sini.
BA_UPLOAD_EKSTENSI = ['pdf', 'doc', 'docx']

# Tanda tangan biner di awal berkas. Ekstensi saja tidak cukup: .exe yang
# di-rename jadi .pdf lolos FileExtensionValidator.
_TANDA_PDF = b'%PDF-'
_TANDA_OLE2 = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'   # .doc (Word 97-2003)
_TANDA_ZIP = b'PK\x03\x04'                         # .docx (Office Open XML)


def _file_lama(file_obj):
    """True untuk berkas yang SUDAH tersimpan (FieldFile ter-commit).

    Validator field juga dijalankan saat BA lama disunting dari Admin. BA
    upload sebelum aturan ini boleh berupa JPG/PNG/XLSX; tanpa pengecualian
    ini barisnya tidak bisa disimpan lagi sama sekali. Yang dijaga adalah
    unggahan BARU."""
    return getattr(file_obj, '_committed', False) is True


def validate_ba_file_ekstensi(file_obj):
    if _file_lama(file_obj):
        return
    ext = os.path.splitext(file_obj.name or '')[1].lower().lstrip('.')
    if ext not in BA_UPLOAD_EKSTENSI:
        raise ValidationError(
            f'Format file ".{ext or "?"}" tidak diizinkan. '
            'File BA hanya boleh PDF atau Word (.pdf, .doc, .docx).'
        )


def _isi_sesuai_ekstensi(file_obj):
    """True bila isi berkas benar-benar PDF/Word sesuai ekstensinya.

    Dipakai bersama validator BA dan Form Offline — pesannya yang berbeda,
    pemeriksaan tanda tangan binernya sama."""
    import zipfile

    ext = os.path.splitext(file_obj.name or '')[1].lower().lstrip('.')
    try:
        file_obj.seek(0)
        kepala = file_obj.read(8)
        file_obj.seek(0)
    except Exception:
        return False

    if ext == 'pdf':
        return kepala.startswith(_TANDA_PDF)
    if ext == 'doc':
        return kepala.startswith(_TANDA_OLE2)
    if ext == 'docx':
        if not kepala.startswith(_TANDA_ZIP):
            return False
        try:
            with zipfile.ZipFile(file_obj) as zf:
                return 'word/document.xml' in zf.namelist()
        except zipfile.BadZipFile:
            return False
        finally:
            file_obj.seek(0)
    return False  # ekstensi lain sudah ditolak validator ekstensi


def validate_ba_file_isi(file_obj):
    """Isi berkas harus benar-benar PDF/Word sesuai ekstensinya."""
    if _file_lama(file_obj):
        return
    if not _isi_sesuai_ekstensi(file_obj):
        raise ValidationError(
            'Isi file tidak sesuai ekstensinya. File BA harus dokumen PDF atau Word asli.')


# Urutan penting: ekstensi dulu, baru isi — pesan "format tidak diizinkan"
# lebih jelas daripada "isi tidak sesuai" untuk .exe biasa.
ba_file_validators = [
    validate_ba_file_ekstensi,
    validate_ba_file_size,
    validate_ba_file_isi,
]


# ── Form Offline: aturan berkas yang sama dengan BA upload (PDF/Word asli,
#    maks 20 MB), pesannya menyebut "form offline" ─────────────────────────
def validate_form_offline_ekstensi(file_obj):
    if _file_lama(file_obj):
        return
    ext = os.path.splitext(file_obj.name or '')[1].lower().lstrip('.')
    if ext not in BA_UPLOAD_EKSTENSI:
        raise ValidationError(
            f'Format file ".{ext or "?"}" tidak diizinkan. '
            'Form offline hanya boleh PDF atau Word (.pdf, .doc, .docx).')


def validate_form_offline_size(file_obj):
    if _file_lama(file_obj):
        return
    if file_obj.size > 20 * 1024 * 1024:
        raise ValidationError('Ukuran form offline maksimal 20 MB.')


def validate_form_offline_isi(file_obj):
    if _file_lama(file_obj):
        return
    if not _isi_sesuai_ekstensi(file_obj):
        raise ValidationError(
            'Isi file tidak sesuai ekstensinya. Form offline harus dokumen PDF atau Word asli.')


form_offline_validators = [
    validate_form_offline_ekstensi,
    validate_form_offline_size,
    validate_form_offline_isi,
]


def maintenance_photo_upload(instance, filename):
    ext   = os.path.splitext(filename)[1].lower() or '.jpg'
    nama  = slugify_simple(instance.device.nama if instance.device else 'PERANGKAT')
    lokasi = slugify_simple(instance.device.lokasi if instance.device and instance.device.lokasi else 'LOKASI')
    tgl   = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    return f'maintenance_photos/{nama}_{lokasi}_{tgl}{ext}'


# ─────────────────────────────────────────────────────────────
# MODEL UTAMA MAINTENANCE
# ─────────────────────────────────────────────────────────────
class MaintenanceManager(models.Manager):
    """
    Default manager MENYARING is_deleted=True secara otomatis -- beda dari
    devices.Device yang memfilternya eksplisit di tiap query pemanggil.
    Maintenance dipakai di puluhan tempat lintas app (health_index, jadwal,
    gudang, devices) untuk skor HI, prioritas jadwal, dan laporan; kalau
    filternya eksplisit per-query seperti Device, satu tempat yang lupa
    berarti data yang sudah di-soft-delete Teknisi diam-diam ikut terhitung
    lagi. Manager ini menutup kemungkinan itu di satu tempat -- termasuk
    otomatis untuk get_object_or_404(Maintenance, pk=...) di halaman
    edit/detail/PDF, bukan cuma daftar & laporan.

    CATATAN: filter manager TIDAK berlaku untuk lookup lintas relasi (mis.
    Device.objects.filter(maintenance__status=...)) -- itu jadi JOIN SQL
    langsung yang melewati get_queryset() manager ini. Tempat yang memakai
    pola itu (devices/views.py, jadwal/models.py) menambahkan
    maintenance__is_deleted=False sendiri.

    Untuk melihat/memulihkan data yang sudah di-soft-delete (site admin),
    pakai Maintenance.semua_objects, bukan Maintenance.objects.
    """
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class Maintenance(models.Model):

    MAINTENANCE_TYPE = (
        ('Preventive', 'Preventive'),
        ('Corrective', 'Corrective'),
    )

    STATUS_CHOICES = (
        ('Open', 'Open'),
        ('Done', 'Done'),
    )

    device          = models.ForeignKey(Device, on_delete=models.CASCADE)
    maintenance_type = models.CharField(max_length=20, choices=MAINTENANCE_TYPE)
    date            = models.DateTimeField()
    description     = models.TextField(blank=True)
    technicians     = models.ManyToManyField(User, blank=True, related_name='maintenance_technician_set', verbose_name='Pelaksana')
    pelaksana_names = models.JSONField(default=list, blank=True, verbose_name='Nama Pelaksana')
    signed_by       = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='signed_maintenances', verbose_name='Ditandatangani oleh')
    signed_at       = models.DateTimeField(null=True, blank=True, verbose_name='Waktu TTD')
    catatan_am      = models.TextField(blank=True, default='', verbose_name='Catatan Asisten Manager')
    status          = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Open')
    photo           = models.ImageField(upload_to=maintenance_photo_upload, blank=True, null=True)
    created_at      = models.DateTimeField(auto_now_add=True)
    deleted_by      = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='deleted_maintenances', verbose_name='Dihapus oleh',
    )
    is_deleted      = models.BooleanField(default=False, verbose_name='Dihapus (soft-delete)')

    objects = MaintenanceManager()
    semua_objects = models.Manager()  # unfiltered -- lihat & pulihkan dari site admin

    class Meta:
        ordering = ['-date']
        indexes = [
            models.Index(fields=['device', 'status', '-date'], name='maint_dev_status_date_idx'),
            models.Index(fields=['status', '-date'], name='maint_status_date_idx'),
            models.Index(fields=['maintenance_type', '-date'], name='maint_type_date_idx'),
            models.Index(fields=['is_deleted'], name='maint_is_deleted_idx'),
        ]

    def __str__(self):
        return f"{self.device} — {self.maintenance_type} ({self.date})"


# ─────────────────────────────────────────────────────────────
# DETAIL PLC
# ─────────────────────────────────────────────────────────────
class MaintenancePLC(models.Model):

    STATUS_CHECK = (
        ('OK', 'OK'),
        ('NOK', 'NOK'),
    )

    maintenance         = models.OneToOneField(Maintenance, on_delete=models.CASCADE)
    akses_plc           = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    remote_akses_plc    = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    transmission_line   = models.FloatField(null=True, blank=True)
    rx_pilot_level      = models.FloatField(null=True, blank=True)
    freq_tx             = models.FloatField(null=True, blank=True, verbose_name='Frequency TX (MHz)')
    bandwidth_tx        = models.FloatField(null=True, blank=True, verbose_name='Bandwidth TX (MHz)')
    freq_rx             = models.FloatField(null=True, blank=True, verbose_name='Frequency RX (MHz)')
    bandwidth_rx        = models.FloatField(null=True, blank=True, verbose_name='Bandwidth RX (MHz)')
    time_sync           = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    wave_trap           = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    imu                 = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    kabel_coaxial       = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    modul_terpasang     = models.JSONField(default=list, blank=True, verbose_name='Modul Terpasang')

    class Meta:
        verbose_name = 'Maintenance PLC'


# ─────────────────────────────────────────────────────────────
# DETAIL ROUTER / SWITCH
# ─────────────────────────────────────────────────────────────
class MaintenanceRouter(models.Model):

    STATUS_CHECK = (
        ('OK', 'OK'),
        ('NOK', 'NOK'),
    )

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE)

    # Checklist fisik
    kondisi_fisik   = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True,
                                       verbose_name='Kondisi Fisik Unit')
    led_link        = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True,
                                       verbose_name='Indikator LED Link/Port')
    kondisi_kabel   = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True,
                                       verbose_name='Kondisi Kabel & Konektor')

    # Nilai pengukuran
    tegangan_input  = models.FloatField(null=True, blank=True, verbose_name='Tegangan Input (V)')
    suhu_perangkat  = models.FloatField(null=True, blank=True, verbose_name='Suhu Perangkat (°C)')
    cpu_load        = models.FloatField(null=True, blank=True, verbose_name='CPU Load (%)')
    memory_usage    = models.FloatField(null=True, blank=True, verbose_name='Memory Usage (%)')

    # Kondisi interface / port
    jumlah_port_aktif   = models.PositiveSmallIntegerField(null=True, blank=True,
                                                           verbose_name='Port Aktif')
    jumlah_port_total   = models.PositiveSmallIntegerField(null=True, blank=True,
                                                           verbose_name='Port Total')
    status_routing      = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True,
                                           verbose_name='IP / Routing Status')
    detail_port         = models.TextField(blank=True,
                                           verbose_name='Detail Status Port')

    # SFP Port (jumlah + detail per port disimpan sebagai JSON)
    jumlah_sfp_port  = models.PositiveSmallIntegerField(null=True, blank=True,
                                                        verbose_name='Jumlah SFP Port')
    sfp_port_data    = models.TextField(blank=True,
                                        verbose_name='Data SFP Port (JSON)')

    # Catatan bebas
    catatan_tambahan = models.TextField(blank=True, verbose_name='Catatan Tambahan')

    class Meta:
        verbose_name = 'Maintenance Router/Switch'


# ─────────────────────────────────────────────────────────────
# DETAIL RADIO KOMUNIKASI
# ─────────────────────────────────────────────────────────────
class MaintenanceRadio(models.Model):

    STATUS_CHECK = (
        ('OK', 'OK'),
        ('NOK', 'NOK'),
    )

    KEBERSIHAN_CHOICES = (
        ('Bersih', 'Bersih'),
        ('Kotor', 'Kotor'),
    )

    LAMPU_CHOICES = (
        ('Menyala', 'Menyala'),
        ('Tidak Menyala', 'Tidak Menyala'),
        ('Redup', 'Redup'),
        ('Tidak Ada', 'Tidak Ada'),
    )

    ANTENA_CHOICES = (
        ('Directional', 'Directional'),
        ('Bidirectional', 'Bidirectional'),
    )

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE)

    # Kondisi ruangan
    suhu_ruangan        = models.FloatField(null=True, blank=True, verbose_name='Suhu Ruangan (°C)')
    kebersihan          = models.CharField(max_length=10, choices=KEBERSIHAN_CHOICES, blank=True)
    lampu_penerangan    = models.CharField(max_length=15, choices=LAMPU_CHOICES, blank=True)

    # Peralatan terpasang (checklist keberadaan)
    ada_radio           = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Radio')
    ada_battery         = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Battery')
    merk_battery        = models.CharField(max_length=100, blank=True, verbose_name='Merk Battery')
    ada_power_supply    = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Power Supply')
    merk_power_supply   = models.CharField(max_length=100, blank=True, verbose_name='Merk Power Supply')
    jenis_antena        = models.CharField(max_length=15, choices=ANTENA_CHOICES, blank=True, verbose_name='Jenis Antena')

    # Pengukuran
    swr                 = models.FloatField(null=True, blank=True, verbose_name='SWR')
    power_tx            = models.FloatField(null=True, blank=True, verbose_name='Power TX (W)')
    tegangan_battery    = models.FloatField(null=True, blank=True, verbose_name='Tegangan Battery (V)')
    tegangan_psu        = models.FloatField(null=True, blank=True, verbose_name='Tegangan Power Supply (V)')
    frekuensi_tx        = models.FloatField(null=True, blank=True, verbose_name='Frekuensi TX / Tone (MHz)')
    frekuensi_rx        = models.FloatField(null=True, blank=True, verbose_name='Frekuensi RX / Tone (MHz)')

    # Catatan
    catatan             = models.TextField(blank=True, verbose_name='Catatan')

    class Meta:
        verbose_name = 'Maintenance Radio'


# ─────────────────────────────────────────────────────────────────────
# DETAIL REPEATER
# Repeater fisiknya terdiri dari 2 unit radio terpisah (TX & RX) yang
# saling berpasangan, jadi field pengukuran & identitas perangkat
# (merk/tipe) digandakan per unit — beda dengan Device.merk/type yang
# cuma menampung identitas 1 unit.
# ─────────────────────────────────────────────────────────────────────
class MaintenanceRepeater(models.Model):

    STATUS_CHECK = (
        ('OK', 'OK'),
        ('NOK', 'NOK'),
    )

    KEBERSIHAN_CHOICES = (
        ('Bersih', 'Bersih'),
        ('Kotor', 'Kotor'),
    )

    LAMPU_CHOICES = (
        ('Menyala', 'Menyala'),
        ('Tidak Menyala', 'Tidak Menyala'),
        ('Redup', 'Redup'),
        ('Tidak Ada', 'Tidak Ada'),
    )

    ANTENA_CHOICES = (
        ('Directional', 'Directional'),
        ('Bidirectional', 'Bidirectional'),
    )

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE)

    # Kondisi ruangan
    suhu_ruangan        = models.FloatField(null=True, blank=True, verbose_name='Suhu Ruangan (°C)')
    kebersihan          = models.CharField(max_length=10, choices=KEBERSIHAN_CHOICES, blank=True)
    lampu_penerangan    = models.CharField(max_length=15, choices=LAMPU_CHOICES, blank=True)

    # Peralatan terpasang (checklist keberadaan)
    ada_radio_tx        = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Radio TX')
    ada_radio_rx        = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Radio RX')
    ada_battery         = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Battery')
    merk_battery        = models.CharField(max_length=100, blank=True, verbose_name='Merk Battery')
    ada_power_supply    = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Power Supply')
    merk_power_supply   = models.CharField(max_length=100, blank=True, verbose_name='Merk Power Supply')
    jenis_antena        = models.CharField(max_length=15, choices=ANTENA_CHOICES, blank=True, verbose_name='Jenis Antena')

    # Identitas unit Radio TX (beda dari Device.merk/type yang cuma 1 unit)
    merk_radio_tx       = models.CharField(max_length=100, blank=True, verbose_name='Merk Radio TX')
    tipe_radio_tx       = models.CharField(max_length=100, blank=True, verbose_name='Tipe/Model Radio TX')

    # Identitas unit Radio RX
    merk_radio_rx       = models.CharField(max_length=100, blank=True, verbose_name='Merk Radio RX')
    tipe_radio_rx       = models.CharField(max_length=100, blank=True, verbose_name='Tipe/Model Radio RX')

    # Pengukuran umum
    tegangan_battery    = models.FloatField(null=True, blank=True, verbose_name='Tegangan Battery (V)')
    tegangan_psu        = models.FloatField(null=True, blank=True, verbose_name='Tegangan Power Supply (V)')

    # Pengukuran unit TX
    swr_tx              = models.FloatField(null=True, blank=True, verbose_name='SWR TX')
    power_tx            = models.FloatField(null=True, blank=True, verbose_name='Power TX (W)')
    frekuensi_tx        = models.FloatField(null=True, blank=True, verbose_name='Frekuensi TX / Tone (MHz)')

    # Pengukuran unit RX
    swr_rx              = models.FloatField(null=True, blank=True, verbose_name='SWR RX')
    frekuensi_rx        = models.FloatField(null=True, blank=True, verbose_name='Frekuensi RX / Tone (MHz)')

    # Catatan
    catatan             = models.TextField(blank=True, verbose_name='Catatan')

    class Meta:
        verbose_name = 'Maintenance Repeater'


# ─────────────────────────────────────────────────────────────────────
# DETAIL VOIP
# ─────────────────────────────────────────────────────────────────────
class MaintenanceVoIP(models.Model):

    STATUS_CHECK = (
        ('OK', 'OK'),
        ('NOK', 'NOK'),
    )

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE)

    # Informasi perangkat
    ip_address       = models.CharField(max_length=50, blank=True, verbose_name='IP Address')
    extension_number = models.CharField(max_length=50, blank=True, verbose_name='Extension Number')
    sip_server_1     = models.CharField(max_length=100, blank=True, verbose_name='SIP Server 1')
    sip_server_2     = models.CharField(max_length=100, blank=True, verbose_name='SIP Server 2')

    # Kondisi lingkungan
    suhu_ruangan    = models.FloatField(null=True, blank=True, verbose_name='Suhu Ruangan (°C)')

    # Checklist OK/NOK
    kondisi_fisik   = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True,
                                        verbose_name='Kondisi Fisik Perangkat')
    ntp_server      = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True,
                                        verbose_name='NTP Server')
    webconfig       = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True,
                                        verbose_name='Web Config')

    # Power Supply
    ps_merk         = models.CharField(max_length=100, blank=True, verbose_name='Merk Power Supply')
    ps_tegangan_input = models.FloatField(null=True, blank=True, verbose_name='Tegangan Input PSU (V)')
    ps_status       = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True,
                                        verbose_name='Status Power Supply')

    # Pengujian Perangkat
    PENGUJIAN_CHOICES = (
        ('Normal',       'Normal'),
        ('Putus-Putus',  'Putus-Putus'),
        ('Gangguan',     'Gangguan'),
    )
    pengujian_perangkat = models.CharField(max_length=15, blank=True, choices=PENGUJIAN_CHOICES,
                                            verbose_name='Pengujian Perangkat')

    # Catatan
    catatan         = models.TextField(blank=True, verbose_name='Catatan')

    class Meta:
        verbose_name = 'Maintenance VoIP'


# ─────────────────────────────────────────────────────────────────────
# DETAIL MULTIPLEXER
# ─────────────────────────────────────────────────────────────────────
class MaintenanceMux(models.Model):

    STATUS_CHECK = (('OK', 'OK'), ('NOK', 'NOK'), ('Tidak Terpasang', 'Tidak Terpasang'),)
    KEBERSIHAN_CHOICES = (('Bersih', 'Bersih'), ('Kotor', 'Kotor'),)
    LAMPU_CHOICES = (
        ('Menyala', 'Menyala'),
        ('Tidak Menyala', 'Tidak Menyala'),
        ('Redup', 'Redup'),
    )

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE)

    # Kondisi Lingkungan
    suhu_ruangan      = models.FloatField(null=True, blank=True, verbose_name='Suhu Ruangan (°C)')
    kebersihan        = models.CharField(max_length=10, choices=KEBERSIHAN_CHOICES, blank=True)
    lampu_penerangan  = models.CharField(max_length=15, choices=LAMPU_CHOICES, blank=True)

    # Peralatan Terpasang
    brand             = models.CharField(max_length=100, blank=True, verbose_name='Brand')
    firmware          = models.CharField(max_length=100, blank=True, verbose_name='Firmware')
    sync_source_1     = models.CharField(max_length=100, blank=True, verbose_name='Sync Source 1')
    sync_source_2     = models.CharField(max_length=100, blank=True, verbose_name='Sync Source 2')

    # CPU
    cpu_1             = models.TextField(blank=True, verbose_name='CPU 1')
    cpu_2             = models.TextField(blank=True, verbose_name='CPU 2')

    # HS 1
    hs1_merk          = models.CharField(max_length=100, blank=True)
    hs1_tx_bias       = models.FloatField(null=True, blank=True, verbose_name='HS1 TX Bias (mA)')
    hs1_jarak         = models.FloatField(null=True, blank=True, verbose_name='HS1 Jarak (km)')
    hs1_tx            = models.FloatField(null=True, blank=True, verbose_name='HS1 Nilai TX (dBm)')
    hs1_lambda        = models.FloatField(null=True, blank=True, verbose_name='HS1 Lambda (nm)')
    hs1_suhu          = models.FloatField(null=True, blank=True, verbose_name='HS1 Suhu (°C)')
    hs1_rx            = models.FloatField(null=True, blank=True, verbose_name='HS1 Nilai RX (dBm)')
    hs1_bandwidth     = models.CharField(max_length=50, blank=True, verbose_name='HS1 Bandwidth')

    # HS 2
    hs2_merk          = models.CharField(max_length=100, blank=True)
    hs2_tx_bias       = models.FloatField(null=True, blank=True, verbose_name='HS2 TX Bias (mA)')
    hs2_jarak         = models.FloatField(null=True, blank=True, verbose_name='HS2 Jarak (km)')
    hs2_tx            = models.FloatField(null=True, blank=True, verbose_name='HS2 Nilai TX (dBm)')
    hs2_lambda        = models.FloatField(null=True, blank=True, verbose_name='HS2 Lambda (nm)')
    hs2_suhu          = models.FloatField(null=True, blank=True, verbose_name='HS2 Suhu (°C)')
    hs2_rx            = models.FloatField(null=True, blank=True, verbose_name='HS2 Nilai RX (dBm)')
    hs2_bandwidth     = models.CharField(max_length=50, blank=True, verbose_name='HS2 Bandwidth')

    # Slot A–H (nama modul + keterangan isian)
    slot_a_modul      = models.CharField(max_length=100, blank=True, verbose_name='Slot A Modul')
    slot_a_isian      = models.TextField(blank=True, verbose_name='Slot A Isian')
    slot_b_modul      = models.CharField(max_length=100, blank=True, verbose_name='Slot B Modul')
    slot_b_isian      = models.TextField(blank=True, verbose_name='Slot B Isian')
    slot_c_modul      = models.CharField(max_length=100, blank=True, verbose_name='Slot C Modul')
    slot_c_isian      = models.TextField(blank=True, verbose_name='Slot C Isian')
    slot_d_modul      = models.CharField(max_length=100, blank=True, verbose_name='Slot D Modul')
    slot_d_isian      = models.TextField(blank=True, verbose_name='Slot D Isian')
    slot_e_modul      = models.CharField(max_length=100, blank=True, verbose_name='Slot E Modul')
    slot_e_isian      = models.TextField(blank=True, verbose_name='Slot E Isian')
    slot_f_modul      = models.CharField(max_length=100, blank=True, verbose_name='Slot F Modul')
    slot_f_isian      = models.TextField(blank=True, verbose_name='Slot F Isian')
    slot_g_modul      = models.CharField(max_length=100, blank=True, verbose_name='Slot G Modul')
    slot_g_isian      = models.TextField(blank=True, verbose_name='Slot G Isian')
    slot_h_modul      = models.CharField(max_length=100, blank=True, verbose_name='Slot H Modul')
    slot_h_isian      = models.TextField(blank=True, verbose_name='Slot H Isian')

    # PSU 1
    psu1_status       = models.CharField(max_length=20, choices=STATUS_CHECK, blank=True)
    psu1_temp1        = models.FloatField(null=True, blank=True, verbose_name='PSU1 Temp Sensor 1 (°C)')
    psu1_temp2        = models.FloatField(null=True, blank=True, verbose_name='PSU1 Temp Sensor 2 (°C)')
    psu1_temp3        = models.FloatField(null=True, blank=True, verbose_name='PSU1 Temp Sensor 3 (°C)')

    # PSU 2
    psu2_status       = models.CharField(max_length=20, choices=STATUS_CHECK, blank=True)
    psu2_temp1        = models.FloatField(null=True, blank=True, verbose_name='PSU2 Temp Sensor 1 (°C)')
    psu2_temp2        = models.FloatField(null=True, blank=True, verbose_name='PSU2 Temp Sensor 2 (°C)')
    psu2_temp3        = models.FloatField(null=True, blank=True, verbose_name='PSU2 Temp Sensor 3 (°C)')

    # FAN
    fan_status        = models.CharField(max_length=20, choices=STATUS_CHECK, blank=True)

    # Catatan
    catatan           = models.TextField(blank=True, verbose_name='Catatan')

    class Meta:
        verbose_name = 'Maintenance Multiplexer'


# ─────────────────────────────────────────────────────────────────────
# DETAIL RECTIFIER & BATTERY
# ─────────────────────────────────────────────────────────────────────
class MaintenanceRectifier(models.Model):

    STATUS_CHECK  = (('OK','OK'),('NOK','NOK'),)
    EXHAUST_CHOICES = (
        ('Terpasang','Terpasang'),
        ('Tidak Terpasang','Tidak Terpasang'),
        ('Rusak','Rusak'),
    )
    KEBERSIHAN_CHOICES = (('Bersih','Bersih'),('Kotor','Kotor'),)
    LAMPU_CHOICES = (
        ('Menyala','Menyala'),
        ('Tidak Menyala','Tidak Menyala'),
        ('Redup','Redup'),
    )

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE)

    # ── Kondisi Lingkungan ───────────────────────────────────────────
    suhu_ruangan      = models.FloatField(null=True, blank=True, verbose_name='Suhu Ruangan (°C)')
    exhaust_fan       = models.CharField(max_length=20, choices=EXHAUST_CHOICES, blank=True)
    kebersihan        = models.CharField(max_length=10, choices=KEBERSIHAN_CHOICES, blank=True)
    lampu_penerangan  = models.CharField(max_length=15, choices=LAMPU_CHOICES, blank=True)

    # ── Rectifier 1 ─────────────────────────────────────────────────
    rect1_merk           = models.CharField(max_length=100, blank=True)
    rect1_tipe           = models.CharField(max_length=100, blank=True)
    rect1_kondisi        = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    rect1_kapasitas      = models.CharField(max_length=50, blank=True)
    rect1_v_rectifier    = models.FloatField(null=True, blank=True, verbose_name='Rect1 V Rectifier (V)')
    rect1_v_battery      = models.FloatField(null=True, blank=True, verbose_name='Rect1 V Battery (V)')
    rect1_teg_pos_ground = models.FloatField(null=True, blank=True, verbose_name='Rect1 Teg(+) Ground (V)')
    rect1_teg_neg_ground = models.FloatField(null=True, blank=True, verbose_name='Rect1 Teg(-) Ground (V)')
    rect1_v_dropper      = models.FloatField(null=True, blank=True, verbose_name='Rect1 Dropper (V)')
    rect1_v_load         = models.FloatField(null=True, blank=True, verbose_name='Rect1 V Load (V)')
    rect1_a_rectifier    = models.FloatField(null=True, blank=True, verbose_name='Rect1 Arus Rectifier (A)')
    rect1_a_battery      = models.FloatField(null=True, blank=True, verbose_name='Rect1 Arus Battery (A)')
    rect1_a_load         = models.FloatField(null=True, blank=True, verbose_name='Rect1 Arus Load (A)')


    # ── Battery Bank 1 ──────────────────────────────────────────────
    bat1_merk              = models.CharField(max_length=100, blank=True)
    bat1_tipe              = models.CharField(max_length=100, blank=True)
    bat1_kondisi           = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    bat1_kapasitas         = models.CharField(max_length=50, blank=True)
    bat1_jumlah            = models.IntegerField(null=True, blank=True, verbose_name='Jumlah Cell Bank 1')
    bat1_kondisi_kabel     = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    bat1_kondisi_mur_baut  = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    bat1_kondisi_sel_rak   = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True)
    bat1_air_battery       = models.FloatField(null=True, blank=True, verbose_name='Air Battery Bank 1 (V)')
    bat1_v_total           = models.FloatField(null=True, blank=True, verbose_name='V Total Bank 1 (V)')
    bat1_v_load            = models.FloatField(null=True, blank=True, verbose_name='V Load Bank 1 (V)')
    # JSON: [{"cell":1,"v_float":2.13,"vd_0":null,"vd_half":null,"vd_1":null,"vd_2":null,"v_boost":null}, ...]
    bat1_cells             = models.JSONField(default=list, blank=True, verbose_name='Data Cell Bank 1')

    # ── Catatan ─────────────────────────────────────────────────────
    catatan = models.TextField(blank=True, default='')

    class Meta:
        verbose_name = 'Maintenance Rectifier & Battery'

# ─────────────────────────────────────────────────────────────
# CORRECTIVE MAINTENANCE (ringkas, terrelasi)
# ─────────────────────────────────────────────────────────────

def corrective_foto_upload(instance, filename):
    import os, re
    from django.utils import timezone
    ext  = os.path.splitext(filename)[1].lower() or '.jpg'
    nama = re.sub(r'[^\w]', '_', str(instance.maintenance.device.nama if instance.maintenance else 'DEV'))[:30]
    tgl  = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    return f'corrective_photos/{nama}_{tgl}{ext}'


class MaintenanceCorrective(models.Model):
    """
    Detail Corrective Maintenance — ringkas & terrelasi.
    FK ke Maintenance (type=Corrective) dan opsional ke Gangguan.
    """
    JENIS_KERUSAKAN = (
        ('hardware',   'Hardware / Fisik'),
        ('software',   'Software / Konfigurasi'),
        ('power',      'Power / Catu Daya'),
        ('komunikasi', 'Komunikasi / Jaringan'),
        ('mekanik',    'Mekanik / Konektor'),
        ('lainnya',    'Lainnya'),
    )

    STATUS_CHOICES = (
        ('selesai',          'Selesai'),
        ('perlu_tindaklanjut', 'Perlu Tindak Lanjut'),
    )

    maintenance         = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='corrective_detail'
    )
    gangguan            = models.ForeignKey(
        'gangguan.Gangguan',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='corrective_maintenances',
        verbose_name='Terkait Gangguan',
    )
    jenis_kerusakan     = models.CharField(
        max_length=20, choices=JENIS_KERUSAKAN,
        blank=True, verbose_name='Jenis Kerusakan'
    )
    deskripsi_masalah   = models.TextField(verbose_name='Deskripsi Masalah / Kerusakan')
    tindakan            = models.TextField(verbose_name='Tindakan yang Dilakukan')
    komponen_diganti    = models.BooleanField(default=False, verbose_name='Ada Komponen Diganti?')
    nama_komponen       = models.CharField(max_length=150, blank=True, verbose_name='Nama Komponen')
    komponen_terkait    = models.ForeignKey(
        'devices.DeviceComponent',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='corrective_maintenances',
        verbose_name='Komponen Terkait',
        help_text='Pilih komponen spesifik yang diperbaiki/diganti',
    )
    kondisi_sebelum     = models.CharField(max_length=200, blank=True, verbose_name='Kondisi Sebelum')
    kondisi_sesudah     = models.CharField(max_length=200, blank=True, verbose_name='Kondisi Sesudah')
    durasi_jam          = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Durasi (jam)')
    durasi_menit        = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Durasi (menit)')
    status_perbaikan    = models.CharField(
        max_length=25, choices=STATUS_CHOICES,
        default='selesai', verbose_name='Status Perbaikan'
    )
    foto_sebelum        = models.ImageField(
        upload_to=corrective_foto_upload, blank=True, null=True,
        verbose_name='Foto Sebelum'
    )
    foto_sesudah        = models.ImageField(
        upload_to=corrective_foto_upload, blank=True, null=True,
        verbose_name='Foto Sesudah'
    )

    class Meta:
        verbose_name        = 'Detail Corrective Maintenance'
        verbose_name_plural = 'Detail Corrective Maintenance'

    def __str__(self):
        return f'Corrective — {self.maintenance.device.nama}'

    @property
    def durasi_display(self):
        parts = []
        if self.durasi_jam:   parts.append(f'{self.durasi_jam}j')
        if self.durasi_menit: parts.append(f'{self.durasi_menit}m')
        return ' '.join(parts) if parts else '—'


# ─────────────────────────────────────────────────────────────────────
# DETAIL TELEPROTEKSI
# ─────────────────────────────────────────────────────────────────────
class MaintenanceTeleproteksi(models.Model):

    STATUS_CHECK = (('OK', 'OK'), ('NOK', 'NOK'),)

    TIPE_TP = (
        ('Digital', 'Digital'),
        ('Analog',  'Analog'),
    )

    PORT_COMM = (
        ('E1',  'E1'),
        ('G64', 'G64'),
        ('E&M', 'E&M'),
        ('PLC', 'PLC'),
    )

    SKEMA_COMMAND = (
        ('',               '— Pilih —'),
        ('Distance',       'Distance'),
        ('DEF',            'DEF'),
        ('DTT',            'DTT'),
        ('Tidak Terpakai', 'Tidak Terpakai'),
    )

    TEG_STANDBY = (
        ('48',  '48 V'),
        ('110', '110 V'),
        ('220', '220 V'),
    )

    POLARITAS = (
        ('negatif', 'Negatif'),
        ('positif', 'Positif'),
    )

    KEBERSIHAN = (
        ('Bersih', 'Bersih'),
        ('Kotor',  'Kotor'),
    )

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE)

    # ── Informasi Umum ───────────────────────────────────────────────
    suhu_ruangan        = models.FloatField(null=True, blank=True, verbose_name='Suhu Ruangan (°C)')
    kebersihan_perangkat = models.CharField(max_length=10, choices=KEBERSIHAN, blank=True, verbose_name='Kebersihan Perangkat')
    kebersihan_panel    = models.CharField(max_length=10, choices=KEBERSIHAN, blank=True, verbose_name='Kebersihan Panel')
    lampu               = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Lampu')

    # ── Informasi Perangkat ──────────────────────────────────────────
    link            = models.CharField(max_length=200, blank=True, verbose_name='Link (terhubung ke)')
    tipe_tp         = models.CharField(max_length=10, choices=TIPE_TP, blank=True, verbose_name='Tipe Teleproteksi')
    versi_program   = models.CharField(max_length=100, blank=True, verbose_name='Versi Program')
    address_tp      = models.CharField(max_length=100, blank=True, verbose_name='Address TP (Digital)')
    port_comm       = models.CharField(max_length=10, choices=PORT_COMM, blank=True, verbose_name='Port Comm TP')
    akses_tp        = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Akses TP')
    remote_akses_tp = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Remote Akses TP')

    # ── Kondisi Peralatan ────────────────────────────────────────────
    jumlah_skema = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Jumlah Skema')

    # Skema 1
    skema_1_command          = models.CharField(max_length=20, choices=SKEMA_COMMAND, blank=True, verbose_name='Skema 1 Command')
    skema_1_send_minus       = models.FloatField(null=True, blank=True, verbose_name='Skema 1 Teg Standby Send (-) V')
    skema_1_send_plus        = models.FloatField(null=True, blank=True, verbose_name='Skema 1 Teg Standby Send (+) V')
    skema_1_receive_minus    = models.FloatField(null=True, blank=True, verbose_name='Skema 1 Teg Standby Receive (-) V')
    skema_1_receive_plus     = models.FloatField(null=True, blank=True, verbose_name='Skema 1 Teg Standby Receive (+) V')

    # Skema 2
    skema_2_command          = models.CharField(max_length=20, choices=SKEMA_COMMAND, blank=True, verbose_name='Skema 2 Command')
    skema_2_send_minus       = models.FloatField(null=True, blank=True, verbose_name='Skema 2 Teg Standby Send (-) V')
    skema_2_send_plus        = models.FloatField(null=True, blank=True, verbose_name='Skema 2 Teg Standby Send (+) V')
    skema_2_receive_minus    = models.FloatField(null=True, blank=True, verbose_name='Skema 2 Teg Standby Receive (-) V')
    skema_2_receive_plus     = models.FloatField(null=True, blank=True, verbose_name='Skema 2 Teg Standby Receive (+) V')

    # Skema 3
    skema_3_command          = models.CharField(max_length=20, choices=SKEMA_COMMAND, blank=True, verbose_name='Skema 3 Command')
    skema_3_send_minus       = models.FloatField(null=True, blank=True, verbose_name='Skema 3 Teg Standby Send (-) V')
    skema_3_send_plus        = models.FloatField(null=True, blank=True, verbose_name='Skema 3 Teg Standby Send (+) V')
    skema_3_receive_minus    = models.FloatField(null=True, blank=True, verbose_name='Skema 3 Teg Standby Receive (-) V')
    skema_3_receive_plus     = models.FloatField(null=True, blank=True, verbose_name='Skema 3 Teg Standby Receive (+) V')

    # Skema 4
    skema_4_command          = models.CharField(max_length=20, choices=SKEMA_COMMAND, blank=True, verbose_name='Skema 4 Command')
    skema_4_send_minus       = models.FloatField(null=True, blank=True, verbose_name='Skema 4 Teg Standby Send (-) V')
    skema_4_send_plus        = models.FloatField(null=True, blank=True, verbose_name='Skema 4 Teg Standby Send (+) V')
    skema_4_receive_minus    = models.FloatField(null=True, blank=True, verbose_name='Skema 4 Teg Standby Receive (-) V')
    skema_4_receive_plus     = models.FloatField(null=True, blank=True, verbose_name='Skema 4 Teg Standby Receive (+) V')

    # ── Teg Standby & Polaritas (field baru — menggantikan minus/plus) ────
    # Skema 1
    skema_1_send_teg         = models.CharField(max_length=10, choices=TEG_STANDBY, blank=True, verbose_name='Skema 1 Teg Send')
    skema_1_send_pol         = models.CharField(max_length=10, choices=POLARITAS,   blank=True, verbose_name='Skema 1 Polaritas Send')
    skema_1_receive_teg      = models.CharField(max_length=10, choices=TEG_STANDBY, blank=True, verbose_name='Skema 1 Teg Receive')
    skema_1_receive_pol      = models.CharField(max_length=10, choices=POLARITAS,   blank=True, verbose_name='Skema 1 Polaritas Receive')
    # Skema 2
    skema_2_send_teg         = models.CharField(max_length=10, choices=TEG_STANDBY, blank=True, verbose_name='Skema 2 Teg Send')
    skema_2_send_pol         = models.CharField(max_length=10, choices=POLARITAS,   blank=True, verbose_name='Skema 2 Polaritas Send')
    skema_2_receive_teg      = models.CharField(max_length=10, choices=TEG_STANDBY, blank=True, verbose_name='Skema 2 Teg Receive')
    skema_2_receive_pol      = models.CharField(max_length=10, choices=POLARITAS,   blank=True, verbose_name='Skema 2 Polaritas Receive')
    # Skema 3
    skema_3_send_teg         = models.CharField(max_length=10, choices=TEG_STANDBY, blank=True, verbose_name='Skema 3 Teg Send')
    skema_3_send_pol         = models.CharField(max_length=10, choices=POLARITAS,   blank=True, verbose_name='Skema 3 Polaritas Send')
    skema_3_receive_teg      = models.CharField(max_length=10, choices=TEG_STANDBY, blank=True, verbose_name='Skema 3 Teg Receive')
    skema_3_receive_pol      = models.CharField(max_length=10, choices=POLARITAS,   blank=True, verbose_name='Skema 3 Polaritas Receive')
    # Skema 4
    skema_4_send_teg         = models.CharField(max_length=10, choices=TEG_STANDBY, blank=True, verbose_name='Skema 4 Teg Send')
    skema_4_send_pol         = models.CharField(max_length=10, choices=POLARITAS,   blank=True, verbose_name='Skema 4 Polaritas Send')
    skema_4_receive_teg      = models.CharField(max_length=10, choices=TEG_STANDBY, blank=True, verbose_name='Skema 4 Teg Receive')
    skema_4_receive_pol      = models.CharField(max_length=10, choices=POLARITAS,   blank=True, verbose_name='Skema 4 Polaritas Receive')

    # ── Pengujian per Skema ──────────────────────────────────────────
    skema_1_send_result     = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Pengujian Send Command 1')
    skema_1_receive_result  = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Pengujian Receive Command 1')
    skema_2_send_result     = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Pengujian Send Command 2')
    skema_2_receive_result  = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Pengujian Receive Command 2')
    skema_3_send_result     = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Pengujian Send Command 3')
    skema_3_receive_result  = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Pengujian Receive Command 3')
    skema_4_send_result     = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Pengujian Send Command 4')
    skema_4_receive_result  = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Pengujian Receive Command 4')

    # ── Pengujian Umum ───────────────────────────────────────────────
    time_sync   = models.CharField(max_length=3, choices=STATUS_CHECK, blank=True, verbose_name='Time Sync')
    loop_test   = models.FloatField(null=True, blank=True, verbose_name='Loop Test (ms)')

    # ── Catatan ──────────────────────────────────────────────────────
    catatan     = models.TextField(blank=True, verbose_name='Catatan')

    class Meta:
        verbose_name = 'Maintenance Teleproteksi'


# ─────────────────────────────────────────────────────────────────────
# DETAIL GENSET
# ─────────────────────────────────────────────────────────────────────
class MaintenanceGenset(models.Model):

    MCB_CHOICES = (('ON', 'ON'), ('OFF', 'OFF'),)

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE)

    # ── Perangkat Pendukung: Batere ──────────────────────────────────
    air_accu            = models.FloatField(null=True, blank=True, verbose_name='Air Accu (mm)')
    tegangan_batere     = models.FloatField(null=True, blank=True, verbose_name='Tegangan Batere (VDC)')
    arus_pengisian      = models.FloatField(null=True, blank=True, verbose_name='Arus Pengisian (A)')

    # ── Perangkat Pendukung: Charger ─────────────────────────────────
    tegangan_charger    = models.FloatField(null=True, blank=True, verbose_name='Tegangan Charger (VDC)')
    arus_beban_charger  = models.FloatField(null=True, blank=True, verbose_name='Arus Beban Charger (A)')

    # ── Perangkat Utama Genset ───────────────────────────────────────
    radiator            = models.FloatField(null=True, blank=True, verbose_name='Radiator (°C)')
    kapasitas_tangki    = models.FloatField(null=True, blank=True, verbose_name='Kapasitas Tangki (liter)')
    tangki_bbm_sebelum  = models.FloatField(null=True, blank=True, verbose_name='Tangki BBM Sebelum (%)')
    tangki_bbm_sesudah  = models.FloatField(null=True, blank=True, verbose_name='Tangki BBM Sesudah (%)')
    mcb                 = models.CharField(max_length=3, choices=MCB_CHOICES, blank=True, verbose_name='MCB')
    pelumas             = models.CharField(max_length=100, blank=True, verbose_name='Pelumas')

    # ── Waktu Transisi ───────────────────────────────────────────────
    waktu_transisi      = models.FloatField(null=True, blank=True, verbose_name='Waktu Transisi (detik)')

    # ── Pengukuran Supply PLN ────────────────────────────────────────
    pln_f_r             = models.FloatField(null=True, blank=True, verbose_name='PLN Frekuensi R-N (Hz)')
    pln_f_s             = models.FloatField(null=True, blank=True, verbose_name='PLN Frekuensi S-N (Hz)')
    pln_f_t             = models.FloatField(null=True, blank=True, verbose_name='PLN Frekuensi T-N (Hz)')
    pln_v_rn            = models.FloatField(null=True, blank=True, verbose_name='PLN Teg 1Ph R-N (V)')
    pln_v_sn            = models.FloatField(null=True, blank=True, verbose_name='PLN Teg 1Ph S-N (V)')
    pln_v_tn            = models.FloatField(null=True, blank=True, verbose_name='PLN Teg 1Ph T-N (V)')
    pln_v_rs            = models.FloatField(null=True, blank=True, verbose_name='PLN Teg 3Ph R-S (V)')
    pln_v_st            = models.FloatField(null=True, blank=True, verbose_name='PLN Teg 3Ph S-T (V)')
    pln_v_tr            = models.FloatField(null=True, blank=True, verbose_name='PLN Teg 3Ph T-R (V)')
    pln_i_r             = models.FloatField(null=True, blank=True, verbose_name='PLN Arus R (A)')
    pln_i_s             = models.FloatField(null=True, blank=True, verbose_name='PLN Arus S (A)')
    pln_i_t             = models.FloatField(null=True, blank=True, verbose_name='PLN Arus T (A)')

    # ── Pengukuran Supply Genset ─────────────────────────────────────
    gen_f_r             = models.FloatField(null=True, blank=True, verbose_name='Genset Frekuensi R-N (Hz)')
    gen_f_s             = models.FloatField(null=True, blank=True, verbose_name='Genset Frekuensi S-N (Hz)')
    gen_f_t             = models.FloatField(null=True, blank=True, verbose_name='Genset Frekuensi T-N (Hz)')
    gen_v_rn            = models.FloatField(null=True, blank=True, verbose_name='Genset Teg 1Ph R-N (V)')
    gen_v_sn            = models.FloatField(null=True, blank=True, verbose_name='Genset Teg 1Ph S-N (V)')
    gen_v_tn            = models.FloatField(null=True, blank=True, verbose_name='Genset Teg 1Ph T-N (V)')
    gen_v_rs            = models.FloatField(null=True, blank=True, verbose_name='Genset Teg 3Ph R-S (V)')
    gen_v_st            = models.FloatField(null=True, blank=True, verbose_name='Genset Teg 3Ph S-T (V)')
    gen_v_tr            = models.FloatField(null=True, blank=True, verbose_name='Genset Teg 3Ph T-R (V)')
    gen_i_r             = models.FloatField(null=True, blank=True, verbose_name='Genset Arus R (A)')
    gen_i_s             = models.FloatField(null=True, blank=True, verbose_name='Genset Arus S (A)')
    gen_i_t             = models.FloatField(null=True, blank=True, verbose_name='Genset Arus T (A)')

    # ── MDF Cubicle ──────────────────────────────────────────────────
    oil_pressure        = models.FloatField(null=True, blank=True, verbose_name='Oil Pressure (Kpa)')
    engine_temperature  = models.FloatField(null=True, blank=True, verbose_name='Engine Temperature (°C)')
    batere_condition    = models.FloatField(null=True, blank=True, verbose_name='Batere Condition (VDC)')
    rpm                 = models.FloatField(null=True, blank=True, verbose_name='RPM')

    # ── Counter Analog ───────────────────────────────────────────────
    counter_sebelum     = models.FloatField(null=True, blank=True, verbose_name='Counter Sebelum (jam)')
    counter_sesudah     = models.FloatField(null=True, blank=True, verbose_name='Counter Sesudah (jam)')

    # ── Jam Operasi ──────────────────────────────────────────────────
    waktu_start         = models.TimeField(null=True, blank=True, verbose_name='Waktu Start')
    waktu_stop          = models.TimeField(null=True, blank=True, verbose_name='Waktu Stop')

    # ── Catatan ──────────────────────────────────────────────────────
    catatan             = models.TextField(blank=True, verbose_name='Catatan')

    class Meta:
        verbose_name = 'Maintenance Genset'

    @property
    def durasi_menit(self):
        if self.waktu_start and self.waktu_stop:
            from datetime import datetime, date, timedelta
            start = datetime.combine(date.today(), self.waktu_start)
            stop  = datetime.combine(date.today(), self.waktu_stop)
            if stop < start:
                stop += timedelta(days=1)
            return int((stop - start).total_seconds() / 60)
        return None

    @property
    def bbm_terpakai(self):
        """Selisih % BBM (sebelum - sesudah)."""
        if self.tangki_bbm_sebelum is not None and self.tangki_bbm_sesudah is not None:
            return round(self.tangki_bbm_sebelum - self.tangki_bbm_sesudah, 1)
        return None

    @property
    def persen_bbm_sesudah(self):
        """Nilai % BBM sesudah (langsung dari field)."""
        return self.tangki_bbm_sesudah

    @property
    def selisih_counter(self):
        if self.counter_sebelum is not None and self.counter_sesudah is not None:
            return round(self.counter_sesudah - self.counter_sebelum, 2)
        return None


# ─────────────────────────────────────────────────────────────
# DETAIL RTU (model AK3)
# ─────────────────────────────────────────────────────────────
class MaintenanceRTU(models.Model):
    """
    Detail pemeliharaan RTU AK3.
    Indikasi per modul disimpan sebagai JSONField:
      { "RY": {"sb": true, "sd": true}, "ER": {"sb": false, "sd": true}, ... }
    sb = sebelum, sd = sesudah
    """

    maintenance = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='maintenancertu'
    )

    # ── RTU: CP-2016 ─────────────────────────────────────────────────
    cp2016_jumlah = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Jumlah CP-2016')
    cp2016_data   = models.JSONField(default=dict, blank=True, verbose_name='Indikasi CP-2016')

    # ── RTU: CP-2019 ─────────────────────────────────────────────────
    cp2019_jumlah = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Jumlah CP-2019')
    cp2019_data   = models.JSONField(default=dict, blank=True, verbose_name='Indikasi CP-2019')

    # ── RTU: DI-2112/2113 ────────────────────────────────────────────
    di2112_jumlah = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Jumlah DI-2112/2113')
    di2112_data   = models.JSONField(default=dict, blank=True, verbose_name='Indikasi DI-2112/2113')

    # ── RTU: DO-2210/2211 ────────────────────────────────────────────
    do2210_jumlah = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Jumlah DO-2210/2211')
    do2210_data   = models.JSONField(default=dict, blank=True, verbose_name='Indikasi DO-2210/2211')

    # ── RTU: AI-2300 ─────────────────────────────────────────────────
    ai2300_data   = models.JSONField(default=dict, blank=True, verbose_name='Indikasi AI-2300')

    # ── IED ──────────────────────────────────────────────────────────
    ied_data      = models.JSONField(default=dict, blank=True, verbose_name='Indikasi IED')

    # ── Power Supply 48 VDC ──────────────────────────────────────────
    ps48_teg_beban   = models.FloatField(null=True, blank=True, verbose_name='48V Tegangan Beban (V)')
    ps48_arus_beban  = models.FloatField(null=True, blank=True, verbose_name='48V Arus Beban (A)')
    ps48_teg_supply  = models.FloatField(null=True, blank=True, verbose_name='48V Tegangan Supply (V)')
    ps48_arus_supply = models.FloatField(null=True, blank=True, verbose_name='48V Arus Supply (A)')

    # ── Power Supply 110 VDC ─────────────────────────────────────────
    ps110_teg_beban   = models.FloatField(null=True, blank=True, verbose_name='110V Tegangan Beban (V)')
    ps110_arus_beban  = models.FloatField(null=True, blank=True, verbose_name='110V Arus Beban (A)')
    ps110_teg_supply  = models.FloatField(null=True, blank=True, verbose_name='110V Tegangan Supply (V)')
    ps110_arus_supply = models.FloatField(null=True, blank=True, verbose_name='110V Arus Supply (A)')

    class Meta:
        verbose_name = 'Maintenance RTU'


# ─────────────────────────────────────────────────────────────
# DETAIL SAS (SERVER / GATEWAY SAS)
# ─────────────────────────────────────────────────────────────
class MaintenanceSAS(models.Model):

    BERSIH_CHOICES = (('BERSIH', 'Bersih'), ('TIDAK BERSIH', 'Tidak Bersih'),)
    OK_ALARM       = (('OK', 'OK'), ('ALARM', 'Alarm'),)
    ADA_CHOICES    = (('ADA', 'Ada'), ('TIDAK ADA', 'Tidak Ada'),)
    OK_NOK         = (('OK', 'OK'), ('NOK', 'NOK'),)
    FAN_CHOICES    = (
        ('ADA, BERFUNGSI',     'Ada, Berfungsi'),
        ('ADA, TIDAK BERFUNGSI', 'Ada, Tidak Berfungsi'),
        ('TIDAK ADA',          'Tidak Ada'),
    )

    maintenance = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='maintenancesas'
    )

    # ── Spesifikasi ──────────────────────────────────────────
    spek_merk           = models.CharField(max_length=100, blank=True, default='', verbose_name='Merk')
    spek_type           = models.CharField(max_length=100, blank=True, default='', verbose_name='Type')
    spek_cpu            = models.CharField(max_length=100, blank=True, default='', verbose_name='CPU')
    spek_ram            = models.CharField(max_length=100, blank=True, default='', verbose_name='RAM')
    spek_gpu            = models.CharField(max_length=100, blank=True, default='', verbose_name='GPU')
    spek_storage        = models.CharField(max_length=100, blank=True, default='', verbose_name='Storage Memory')
    spek_firmware       = models.CharField(max_length=100, blank=True, default='', verbose_name='Firmware Version')
    spek_config_ver     = models.CharField(max_length=100, blank=True, default='', verbose_name='Configuration Version')
    spek_ip             = models.CharField(max_length=50,  blank=True, default='', verbose_name='Maintenance IP')
    modul_io            = models.TextField(blank=True, default='', verbose_name='Modul I/O / Card / Terminal Terpasang')

    # ── Kondisi Peralatan ────────────────────────────────────
    kondisi_server      = models.CharField(max_length=20, blank=True, default='', choices=BERSIH_CHOICES, verbose_name='Kondisi Server/Gateway')
    kondisi_panel       = models.CharField(max_length=20, blank=True, default='', choices=BERSIH_CHOICES, verbose_name='Kondisi Panel')
    temp_ruangan        = models.FloatField(null=True, blank=True, verbose_name='Temperatur Ruangan (°C)')
    temp_peralatan      = models.FloatField(null=True, blank=True, verbose_name='Temperatur Peralatan (°C)')
    exhaust_fan         = models.CharField(max_length=30, blank=True, default='', choices=FAN_CHOICES, verbose_name='Exhaust Fan')

    # ── Peripheral Pendukung ─────────────────────────────────
    peri_eth_switch     = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Ethernet Switch')
    peri_gps            = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='GPS')
    peri_eth_serial     = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Ethernet to Serial')
    peri_router         = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Router')
    jumlah_bay          = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Jumlah Bay')
    peri_keterangan     = models.TextField(blank=True, default='', verbose_name='Keterangan Peripheral')

    # ── Performa Peralatan ───────────────────────────────────
    perf_cpu            = models.CharField(max_length=20, blank=True, default='', verbose_name='CPU Terpakai')
    perf_ram            = models.CharField(max_length=20, blank=True, default='', verbose_name='RAM Terpakai')
    perf_storage        = models.CharField(max_length=20, blank=True, default='', verbose_name='Storage Terpakai')
    indikasi_alarm      = models.CharField(max_length=15, blank=True, default='', choices=ADA_CHOICES, verbose_name='Indikasi Alarm/Error')
    komm_master         = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Komunikasi ke Master Station')
    komm_ied            = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Komunikasi ke IED')
    time_sync           = models.CharField(max_length=10, blank=True, default='', choices=OK_NOK,   verbose_name='Time Synchronization')

    # ── Power Supply — Inverter ──────────────────────────────
    inv_kondisi         = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Inverter Kondisi')
    inv_teg_input       = models.FloatField(null=True, blank=True, verbose_name='Inverter Tegangan Input (V)')
    inv_arus_input      = models.FloatField(null=True, blank=True, verbose_name='Inverter Arus Input (A)')
    inv_teg_output      = models.FloatField(null=True, blank=True, verbose_name='Inverter Tegangan Output (V)')
    inv_arus_output     = models.FloatField(null=True, blank=True, verbose_name='Inverter Arus Output (A)')

    # ── Power Supply — 110 VDC / 48 VDC ─────────────────────
    ps_teg_input        = models.FloatField(null=True, blank=True, verbose_name='PS Tegangan Input (V)')
    ps_arus_input       = models.FloatField(null=True, blank=True, verbose_name='PS Arus Input (A)')
    ps_teg_output       = models.FloatField(null=True, blank=True, verbose_name='PS Tegangan Output (V)')
    ps_arus_output      = models.FloatField(null=True, blank=True, verbose_name='PS Arus Output (A)')

    class Meta:
        verbose_name = 'Maintenance SAS'


# ─────────────────────────────────────────────────────────────
# DETAIL RTU GENERIC (selain Siemens AK3)
# Field identik dengan MaintenanceSAS agar bisa reuse form & template
# ─────────────────────────────────────────────────────────────
class MaintenanceRTUGeneric(models.Model):

    BERSIH_CHOICES = (('BERSIH', 'Bersih'), ('TIDAK BERSIH', 'Tidak Bersih'),)
    OK_ALARM       = (('OK', 'OK'), ('ALARM', 'Alarm'),)
    ADA_CHOICES    = (('ADA', 'Ada'), ('TIDAK ADA', 'Tidak Ada'),)
    OK_NOK         = (('OK', 'OK'), ('NOK', 'NOK'),)
    FAN_CHOICES    = (
        ('ADA, BERFUNGSI',       'Ada, Berfungsi'),
        ('ADA, TIDAK BERFUNGSI', 'Ada, Tidak Berfungsi'),
        ('TIDAK ADA',            'Tidak Ada'),
    )

    maintenance = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='maintenancertugeneric'
    )

    # ── Spesifikasi ──────────────────────────────────────────
    spek_merk       = models.CharField(max_length=100, blank=True, default='', verbose_name='Merk')
    spek_type       = models.CharField(max_length=100, blank=True, default='', verbose_name='Type')
    spek_cpu        = models.CharField(max_length=100, blank=True, default='', verbose_name='CPU')
    spek_ram        = models.CharField(max_length=100, blank=True, default='', verbose_name='RAM')
    spek_gpu        = models.CharField(max_length=100, blank=True, default='', verbose_name='GPU')
    spek_storage    = models.CharField(max_length=100, blank=True, default='', verbose_name='Storage Memory')
    spek_firmware   = models.CharField(max_length=100, blank=True, default='', verbose_name='Firmware Version')
    spek_config_ver = models.CharField(max_length=100, blank=True, default='', verbose_name='Configuration Version')
    spek_ip         = models.CharField(max_length=50,  blank=True, default='', verbose_name='Maintenance IP')
    modul_io        = models.TextField(blank=True, default='', verbose_name='Modul I/O / Card / Terminal Terpasang')

    # ── Kondisi Peralatan ────────────────────────────────────
    kondisi_server  = models.CharField(max_length=20, blank=True, default='', choices=BERSIH_CHOICES, verbose_name='Kondisi RTU')
    kondisi_panel   = models.CharField(max_length=20, blank=True, default='', choices=BERSIH_CHOICES, verbose_name='Kondisi Panel')
    temp_ruangan    = models.FloatField(null=True, blank=True, verbose_name='Temperatur Ruangan (°C)')
    temp_peralatan  = models.FloatField(null=True, blank=True, verbose_name='Temperatur Peralatan (°C)')
    exhaust_fan     = models.CharField(max_length=30, blank=True, default='', choices=FAN_CHOICES, verbose_name='Exhaust Fan')

    # ── Peripheral Pendukung ─────────────────────────────────
    peri_eth_switch = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Ethernet Switch')
    peri_gps        = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='GPS')
    peri_eth_serial = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Ethernet to Serial')
    peri_router     = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Router')
    jumlah_bay      = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Jumlah Bay')
    peri_keterangan = models.TextField(blank=True, default='', verbose_name='Keterangan Peripheral')

    # ── Performa Peralatan ───────────────────────────────────
    perf_cpu        = models.CharField(max_length=20, blank=True, default='', verbose_name='CPU Terpakai')
    perf_ram        = models.CharField(max_length=20, blank=True, default='', verbose_name='RAM Terpakai')
    perf_storage    = models.CharField(max_length=20, blank=True, default='', verbose_name='Storage Terpakai')
    indikasi_alarm  = models.CharField(max_length=15, blank=True, default='', choices=ADA_CHOICES, verbose_name='Indikasi Alarm/Error')
    komm_master     = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Komunikasi ke Master Station')
    komm_ied        = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Komunikasi ke IED')
    time_sync       = models.CharField(max_length=10, blank=True, default='', choices=OK_NOK,   verbose_name='Time Synchronization')

    # ── Power Supply — Inverter ──────────────────────────────
    inv_kondisi     = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Inverter Kondisi')
    inv_teg_input   = models.FloatField(null=True, blank=True, verbose_name='Inverter Tegangan Input (V)')
    inv_arus_input  = models.FloatField(null=True, blank=True, verbose_name='Inverter Arus Input (A)')
    inv_teg_output  = models.FloatField(null=True, blank=True, verbose_name='Inverter Tegangan Output (V)')
    inv_arus_output = models.FloatField(null=True, blank=True, verbose_name='Inverter Arus Output (A)')

    # ── Power Supply — DC ────────────────────────────────────
    ps_teg_input    = models.FloatField(null=True, blank=True, verbose_name='PS Tegangan Input (V)')
    ps_arus_input   = models.FloatField(null=True, blank=True, verbose_name='PS Arus Input (A)')
    ps_teg_output   = models.FloatField(null=True, blank=True, verbose_name='PS Tegangan Output (V)')
    ps_arus_output  = models.FloatField(null=True, blank=True, verbose_name='PS Arus Output (A)')

    class Meta:
        verbose_name = 'Maintenance RTU Generic'


# ─────────────────────────────────────────────────────────────
# DETAIL IED BCU (Bay Control Unit — mis. ALSTOM C264)
# Formulir sederhana sesuai template "Formulir Pemeliharaan
# Peralatan BCU": spesifikasi ringkas, kondisi lingkungan,
# performa peralatan, dan power supply 110/48 VDC.
# ─────────────────────────────────────────────────────────────
class MaintenanceBCU(models.Model):

    NORMAL_CHOICES = (('Normal', 'Normal'), ('Tidak Normal', 'Tidak Normal'),)
    ADA_CHOICES    = (('Tidak Ada', 'Tidak Ada'), ('Ada', 'Ada'),)
    LCD_CHOICES    = (('Terang', 'Terang'), ('Kabur', 'Kabur'),)
    PS_CHOICES     = (('110 VDC', '110 VDC'), ('48 VDC', '48 VDC'),)

    maintenance = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='maintenancebcu'
    )

    # ── II. Spesifikasi Peralatan ────────────────────────────
    # Merk & Type tidak diduplikasi di sini — sudah ada di Informasi
    # Pemeliharaan (Device.merk / Device.type).
    spek_cpu        = models.CharField(max_length=100, blank=True, default='', verbose_name='CPU')
    spek_firmware   = models.CharField(max_length=100, blank=True, default='', verbose_name='Firmware Version')
    spek_config_ver = models.CharField(max_length=100, blank=True, default='', verbose_name='Configuration Version')
    spek_ip         = models.CharField(max_length=50,  blank=True, default='', verbose_name='Maintenance IP')

    # ── III. Kondisi Lingkungan ──────────────────────────────
    suhu_ruangan    = models.FloatField(null=True, blank=True, verbose_name='Suhu Ruangan (°C)')
    suhu_panel      = models.FloatField(null=True, blank=True, verbose_name='Suhu dalam Panel (°C)')

    # ── IV. Performa Peralatan ───────────────────────────────
    kondisi_cpu       = models.CharField(max_length=15, blank=True, default='', choices=NORMAL_CHOICES, verbose_name='Kondisi CPU')
    indikasi_alarm    = models.CharField(max_length=15, blank=True, default='', choices=ADA_CHOICES,    verbose_name='Indikasi Alarm / Error')
    komunikasi_master = models.CharField(max_length=15, blank=True, default='', choices=NORMAL_CHOICES, verbose_name='Komunikasi ke Master Station')
    tampilan_lcd      = models.CharField(max_length=10, blank=True, default='', choices=LCD_CHOICES,    verbose_name='Tampilan LCD')
    komunikasi_server = models.CharField(max_length=15, blank=True, default='', choices=NORMAL_CHOICES, verbose_name='Komunikasi ke Server')
    time_sync         = models.CharField(max_length=15, blank=True, default='', choices=NORMAL_CHOICES, verbose_name='Time Synchronization')
    keterangan        = models.TextField(blank=True, default='', verbose_name='Keterangan')

    # ── VI. Power Supply (110 VDC / 48 VDC) ──────────────────
    ps_jenis        = models.CharField(max_length=10, blank=True, default='', choices=PS_CHOICES, verbose_name='Jenis Power Supply')
    ps_teg_input    = models.FloatField(null=True, blank=True, verbose_name='Tegangan Input (V)')

    class Meta:
        verbose_name = 'Maintenance BCU'


# ─────────────────────────────────────────────────────────────
# DETAIL FREQUENCY RELAY (UFLS / UFR ISLAND / OFGS / CDSAS)
# ─────────────────────────────────────────────────────────────
class MaintenanceFrequencyRelay(models.Model):
    """Lembar "Form Pemeliharaan Frequency Relay" (OPS.18).

    Susunan & label tampilannya di `maintenance/formulir_relay.py`, bersama relay
    tegangan & arus. Tabel ini lebih tua daripada formulir bakunya, jadi sebagian
    nama kolomnya warisan: `target_v_an` … `target_frekuensi` adalah tujuh isian
    pertama tabel Target (nama trafo/penyulang), bukan target nilai ukur.
    """

    TARGET_CHOICES = [
        ('TRAFO',        'TRAFO'),
        ('LINE',         'LINE'),
        ('TRAFO / LINE', 'TRAFO / LINE'),
    ]
    VI_CHOICES = [
        ('Normal',   'Normal'),
        ('Abnormal', 'Abnormal'),
    ]

    maintenance = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='maintenancefrequencyrelay'
    )

    # ── Visual Inspection ─────────────────────────────────────
    healthy  = models.CharField(max_length=10, blank=True, choices=VI_CHOICES, verbose_name='Healthy')
    healthy_ket  = models.CharField(max_length=100, blank=True, verbose_name='Healthy — keterangan')
    frek_oor = models.CharField(max_length=10, blank=True, choices=VI_CHOICES, verbose_name='Frek Out of Range')
    frek_oor_ket = models.CharField(max_length=100, blank=True, verbose_name='Frek Out of Range — keterangan')
    alarm    = models.CharField(max_length=10, blank=True, choices=VI_CHOICES, verbose_name='Alarm')
    alarm_ket    = models.CharField(max_length=100, blank=True, verbose_name='Alarm — keterangan')

    # ── Info Relay ────────────────────────────────────────────
    # Boleh lebih dari satu, dipisah " / " (relay multi-skema).
    fungsi          = models.CharField(max_length=60, blank=True, verbose_name='Fungsi')
    target_proteksi = models.CharField(max_length=20, blank=True, choices=TARGET_CHOICES, verbose_name='Target Proteksi')
    merek           = models.CharField(max_length=100, blank=True, verbose_name='Merek')
    tipe            = models.CharField(max_length=100, blank=True, verbose_name='Type')
    no_seri         = models.CharField(max_length=100, blank=True, verbose_name='No. Seri')
    rasio_vt        = models.CharField(max_length=30, blank=True, verbose_name='Rasio VT (Primer)')
    rasio_vt_sek    = models.CharField(max_length=30, blank=True, verbose_name='Rasio VT (Sekunder)')
    vblock          = models.CharField(max_length=30, blank=True, verbose_name='*Vblock')

    # ── Measurement ───────────────────────────────────────────
    v_an      = models.CharField(max_length=15, blank=True, verbose_name='V An (kV)')
    v_bn      = models.CharField(max_length=15, blank=True, verbose_name='V Bn (kV)')
    v_cn      = models.CharField(max_length=15, blank=True, verbose_name='V Cn (kV)')
    v_ab      = models.CharField(max_length=15, blank=True, verbose_name='V AB (kV)')
    v_bc      = models.CharField(max_length=15, blank=True, verbose_name='V BC (kV)')
    v_ac      = models.CharField(max_length=15, blank=True, verbose_name='V AC (kV)')
    frekuensi = models.CharField(max_length=15, blank=True, verbose_name='Frekuensi (Hz)')

    target_v_an      = models.CharField(max_length=30, blank=True, verbose_name='Target V An')
    target_v_bn      = models.CharField(max_length=30, blank=True, verbose_name='Target V Bn')
    target_v_cn      = models.CharField(max_length=30, blank=True, verbose_name='Target V Cn')
    target_v_ab      = models.CharField(max_length=30, blank=True, verbose_name='Target V AB')
    target_v_bc      = models.CharField(max_length=30, blank=True, verbose_name='Target V BC')
    target_v_ac      = models.CharField(max_length=30, blank=True, verbose_name='Target V AC')
    target_frekuensi = models.CharField(max_length=30, blank=True, verbose_name='Target Frekuensi')
    for _n in range(8, 13):
        locals()[f'target{_n}'] = models.CharField(max_length=60, blank=True, verbose_name=f'Target {_n}')
    for _n in range(1, 13):
        locals()[f'selektor{_n}'] = models.CharField(max_length=30, blank=True,
                                                     verbose_name=f'Posisi Selektor {_n}')

    # ── Setting Relay F1–F7 ───────────────────────────────────
    f1_hz = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='F1 Frekuensi (Hz)')
    f1_s  = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name='F1 Waktu (s)')
    f1_rl      = models.CharField(max_length=10, blank=True, verbose_name='F1 RL No')
    f1_pos_vdc = models.CharField(max_length=15, blank=True, verbose_name='F1 Common(+) vDC')
    f1_pos_pin = models.CharField(max_length=15, blank=True, verbose_name='F1 Common(+) Pin')
    f1_neg_vdc = models.CharField(max_length=15, blank=True, verbose_name='F1 Common(−) vDC')
    f1_neg_pin = models.CharField(max_length=15, blank=True, verbose_name='F1 Common(−) Pin')

    f2_hz = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='F2 Frekuensi (Hz)')
    f2_s  = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name='F2 Waktu (s)')
    f2_rl = models.CharField(max_length=10, blank=True)
    f2_pos_vdc = models.CharField(max_length=15, blank=True)
    f2_pos_pin = models.CharField(max_length=15, blank=True)
    f2_neg_vdc = models.CharField(max_length=15, blank=True)
    f2_neg_pin = models.CharField(max_length=15, blank=True)

    f3_hz = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='F3 Frekuensi (Hz)')
    f3_s  = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name='F3 Waktu (s)')
    f3_rl = models.CharField(max_length=10, blank=True)
    f3_pos_vdc = models.CharField(max_length=15, blank=True)
    f3_pos_pin = models.CharField(max_length=15, blank=True)
    f3_neg_vdc = models.CharField(max_length=15, blank=True)
    f3_neg_pin = models.CharField(max_length=15, blank=True)

    f4_hz = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='F4 Frekuensi (Hz)')
    f4_s  = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name='F4 Waktu (s)')
    f4_rl = models.CharField(max_length=10, blank=True)
    f4_pos_vdc = models.CharField(max_length=15, blank=True)
    f4_pos_pin = models.CharField(max_length=15, blank=True)
    f4_neg_vdc = models.CharField(max_length=15, blank=True)
    f4_neg_pin = models.CharField(max_length=15, blank=True)

    f5_hz = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='F5 Frekuensi (Hz)')
    f5_s  = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name='F5 Waktu (s)')
    f5_rl = models.CharField(max_length=10, blank=True)
    f5_pos_vdc = models.CharField(max_length=15, blank=True)
    f5_pos_pin = models.CharField(max_length=15, blank=True)
    f5_neg_vdc = models.CharField(max_length=15, blank=True)
    f5_neg_pin = models.CharField(max_length=15, blank=True)

    f6_hz = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='F6 Frekuensi (Hz)')
    f6_s  = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name='F6 Waktu (s)')
    f6_rl = models.CharField(max_length=10, blank=True)
    f6_pos_vdc = models.CharField(max_length=15, blank=True)
    f6_pos_pin = models.CharField(max_length=15, blank=True)
    f6_neg_vdc = models.CharField(max_length=15, blank=True)
    f6_neg_pin = models.CharField(max_length=15, blank=True)

    f7_hz = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='F7 Frekuensi (Hz)')
    f7_s  = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name='F7 Waktu (s)')
    f7_rl = models.CharField(max_length=10, blank=True)
    f7_pos_vdc = models.CharField(max_length=15, blank=True)
    f7_pos_pin = models.CharField(max_length=15, blank=True)
    f7_neg_vdc = models.CharField(max_length=15, blank=True)
    f7_neg_pin = models.CharField(max_length=15, blank=True)

    for _n in range(1, 8):
        locals()[f'f{_n}_tahap'] = models.CharField(max_length=15, blank=True,
                                                    verbose_name=f'F{_n} Common(-) Tahap')
    del _n

    # ── Setting AUX RL (7 baris) ──────────────────────────────
    aux1_rl  = models.CharField(max_length=20, blank=True)
    aux1_tf  = models.CharField(max_length=50, blank=True)
    aux1_led = models.CharField(max_length=50, blank=True)
    aux2_rl  = models.CharField(max_length=20, blank=True)
    aux2_tf  = models.CharField(max_length=50, blank=True)
    aux2_led = models.CharField(max_length=50, blank=True)
    aux3_rl  = models.CharField(max_length=20, blank=True)
    aux3_tf  = models.CharField(max_length=50, blank=True)
    aux3_led = models.CharField(max_length=50, blank=True)
    aux4_rl  = models.CharField(max_length=20, blank=True)
    aux4_tf  = models.CharField(max_length=50, blank=True)
    aux4_led = models.CharField(max_length=50, blank=True)
    aux5_rl  = models.CharField(max_length=20, blank=True)
    aux5_tf  = models.CharField(max_length=50, blank=True)
    aux5_led = models.CharField(max_length=50, blank=True)
    aux6_rl  = models.CharField(max_length=20, blank=True)
    aux6_tf  = models.CharField(max_length=50, blank=True)
    aux6_led = models.CharField(max_length=50, blank=True)
    aux7_rl  = models.CharField(max_length=20, blank=True)
    aux7_tf  = models.CharField(max_length=50, blank=True)
    aux7_led = models.CharField(max_length=50, blank=True)

    # ── Catatan ───────────────────────────────────────────────
    supply_dc = models.CharField(max_length=100, blank=True, verbose_name='*Supply DC')
    selektor  = models.CharField(max_length=100, blank=True, verbose_name='*Selektor')
    catatan   = models.TextField(blank=True, verbose_name='Catatan / Saran Perbaikan')

    class Meta:
        verbose_name = 'Maintenance Frequency Relay (UFLS/UFR/OFGS/CDSAS)'


# ─────────────────────────────────────────────────────────────
# DETAIL RELAY TEGANGAN & RELAY ARUS (FR.04 & FR.03-OPS.18)
# ─────────────────────────────────────────────────────────────
class _LembarRelay(models.Model):
    """Bagian formulir OPS.18 yang sama di relay tegangan dan relay arus.

    Baris berulang (`target1..12`, `p1..7_*`, …) dibuat dengan perulangan supaya
    100-an kolomnya terbaca; kolomnya tetap kolom biasa. Susunan & labelnya di
    `maintenance/formulir_relay.py`.
    """

    VISUAL = [('Normal', 'Normal'), ('Abnormal', 'Abnormal')]

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE,
                                       related_name='%(class)s')

    # ── Visual Inspection ─────────────────────────────────────
    healthy     = models.CharField(max_length=10, blank=True, choices=VISUAL, verbose_name='Healthy')
    healthy_ket = models.CharField(max_length=100, blank=True, verbose_name='Healthy — keterangan')
    alarm       = models.CharField(max_length=10, blank=True, choices=VISUAL, verbose_name='Alarm')
    alarm_ket   = models.CharField(max_length=100, blank=True, verbose_name='Alarm — keterangan')

    # ── Info Relay ────────────────────────────────────────────
    merek           = models.CharField(max_length=100, blank=True, verbose_name='Merek')
    tipe            = models.CharField(max_length=100, blank=True, verbose_name='Type')
    no_seri         = models.CharField(max_length=100, blank=True, verbose_name='No. Seri')
    rasio_vt        = models.CharField(max_length=30, blank=True, verbose_name='Rasio VT (Primer)')
    rasio_vt_sek    = models.CharField(max_length=30, blank=True, verbose_name='Rasio VT (Sekunder)')
    # Boleh lebih dari satu, dipisah " / " (relay multi-skema).
    target_proteksi = models.CharField(max_length=30, blank=True, verbose_name='Target')
    fungsi          = models.CharField(max_length=60, blank=True, verbose_name='Fungsi')
    for _n in range(1, 13):
        locals()[f'target{_n}'] = models.CharField(max_length=60, blank=True, verbose_name=f'Target {_n}')
        locals()[f'selektor{_n}'] = models.CharField(max_length=30, blank=True,
                                                     verbose_name=f'Posisi Selektor {_n}')

    # ── Setting Relay, Common Positif, Common Negative ────────
    for _n in range(1, 8):
        for _kolom, _label in (('set{}_nilai', 'Setting {}'), ('set{}_waktu', 'Setting {} — waktu (s)'),
                               ('p{}_rl', 'Common Positif {} — RL/DO'), ('p{}_vdc', 'Common Positif {} — VDC'),
                               ('p{}_pin', 'Common Positif {} — Pin'),
                               ('n{}_tahap', 'Common Negative {} — Tahap'), ('n{}_vdc', 'Common Negative {} — VDC'),
                               ('n{}_pin', 'Common Negative {} — Pin')):
            locals()[_kolom.format(_n)] = models.CharField(max_length=20, blank=True,
                                                           verbose_name=_label.format(_n))

    # ── Setting AUX RL/BO ─────────────────────────────────────
    for _n in range(1, 7):
        for _kolom in ('rl', 'tf', 'led'):
            locals()[f'aux{_n}_{_kolom}'] = models.CharField(
                max_length=50, blank=True, verbose_name=f'AUX {_n} — {_kolom.upper()}')
    del _n, _kolom, _label

    catatan = models.TextField(blank=True, verbose_name='Catatan / Saran Perbaikan')

    class Meta:
        abstract = True


class MaintenanceRelayTegangan(_LembarRelay):
    """FR.04-OPS.18 "Form Pemeliharaan Voltage Relay" (UVLS / OVLS / OVTS)."""

    frek_oor     = models.CharField(max_length=10, blank=True, choices=_LembarRelay.VISUAL,
                                    verbose_name='Frek Out of Range')
    frek_oor_ket = models.CharField(max_length=100, blank=True, verbose_name='Frek Out of Range — keterangan')

    v_an      = models.CharField(max_length=15, blank=True, verbose_name='V An (kV)')
    v_bn      = models.CharField(max_length=15, blank=True, verbose_name='V Bn (kV)')
    v_cn      = models.CharField(max_length=15, blank=True, verbose_name='V Cn (kV)')
    v_ab      = models.CharField(max_length=15, blank=True, verbose_name='V AB (kV)')
    v_bc      = models.CharField(max_length=15, blank=True, verbose_name='V BC (kV)')
    v_ac      = models.CharField(max_length=15, blank=True, verbose_name='V AC (kV)')
    frekuensi = models.CharField(max_length=15, blank=True, verbose_name='Frekuensi (Hz)')

    aux7_rl  = models.CharField(max_length=50, blank=True, verbose_name='AUX 7 — RL')
    aux7_tf  = models.CharField(max_length=50, blank=True, verbose_name='AUX 7 — TF')
    aux7_led = models.CharField(max_length=50, blank=True, verbose_name='AUX 7 — LED')

    supply_dc = models.CharField(max_length=100, blank=True, verbose_name='*Supply DC')
    selektor  = models.CharField(max_length=100, blank=True, verbose_name='*Selector')

    class Meta:
        verbose_name = 'Maintenance Voltage Relay (UVLS/OVLS/OVTS)'


class MaintenanceRelayArus(_LembarRelay):
    """FR.03-OPS.18 "Form Pemeliharaan Current Relay" (OLS / OGS / UPLS)."""

    JENIS_DEVICE = [('MT', 'MT'), ('RELE', 'RELE')]
    KESIAPAN     = [('READY', 'READY'), ('NOT', 'NOT')]
    TEST_COMM    = [('OK', 'OK'), ('NOT', 'NOT')]

    goose     = models.CharField(max_length=10, blank=True, choices=_LembarRelay.VISUAL, verbose_name='Goose')
    goose_ket = models.CharField(max_length=100, blank=True, verbose_name='Goose — keterangan')

    rasio_ct     = models.CharField(max_length=30, blank=True, verbose_name='Rasio CT (Primer)')
    rasio_ct_sek = models.CharField(max_length=30, blank=True, verbose_name='Rasio CT (Sekunder)')

    i_a       = models.CharField(max_length=15, blank=True, verbose_name='I A (A)')
    i_b       = models.CharField(max_length=15, blank=True, verbose_name='I B (A)')
    i_c       = models.CharField(max_length=15, blank=True, verbose_name='I C (A)')
    v_a       = models.CharField(max_length=15, blank=True, verbose_name='V A (kV)')
    v_b       = models.CharField(max_length=15, blank=True, verbose_name='V B (kV)')
    v_c       = models.CharField(max_length=15, blank=True, verbose_name='V C (kV)')
    frekuensi = models.CharField(max_length=15, blank=True, verbose_name='Frekuensi (Hz)')

    # Tiga baris Setting Relay yang di kertas tanpa label.
    set5_label = models.CharField(max_length=30, blank=True, verbose_name='Setting 5 — nama')
    set6_label = models.CharField(max_length=30, blank=True, verbose_name='Setting 6 — nama')
    set7_label = models.CharField(max_length=30, blank=True, verbose_name='Setting 7 — nama')

    for _n in range(1, 7):
        locals()[f'dev{_n}_jenis'] = models.CharField(max_length=5, blank=True, choices=JENIS_DEVICE,
                                                      verbose_name=f'Device {_n} — jenis')
        locals()[f'dev{_n}_gi'] = models.CharField(max_length=100, blank=True, verbose_name=f'Device {_n} — GI')
        locals()[f'dev{_n}_ready'] = models.CharField(max_length=5, blank=True, choices=KESIAPAN,
                                                      verbose_name=f'Device {_n} — kesiapan')
        locals()[f'dev{_n}_comm'] = models.CharField(max_length=5, blank=True, choices=TEST_COMM,
                                                     verbose_name=f'Device {_n} — test comm')
    del _n

    class Meta:
        verbose_name = 'Maintenance Current Relay (OLS/OGS/UPLS)'


# ─────────────────────────────────────────────────────────────
# DETAIL RoIP (Radio over IP)
# ─────────────────────────────────────────────────────────────
class MaintenanceRoIP(models.Model):

    STATUS_CHECK = (('OK', 'OK'), ('NOK', 'NOK'),)

    maintenance = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='maintenanceroip'
    )

    # ── Kondisi Peralatan ────────────────────────────────────
    kondisi_fisik   = models.CharField(max_length=3, blank=True, choices=STATUS_CHECK, verbose_name='Kondisi Fisik Perangkat')
    ntp_server      = models.CharField(max_length=3, blank=True, choices=STATUS_CHECK, verbose_name='NTP Server')
    power_supply    = models.CharField(max_length=3, blank=True, choices=STATUS_CHECK, verbose_name='Power Supply')
    memory_usage    = models.FloatField(null=True, blank=True, verbose_name='Memory Usage (%)')

    # ── Konfig Peralatan ─────────────────────────────────────
    tx_volume_offset          = models.FloatField(null=True, blank=True, verbose_name='TX Volume Offset to Transceiver (dB)')
    rx_volume_offset          = models.FloatField(null=True, blank=True, verbose_name='RX Volume Offset from Transceiver (dB)')
    bridge_conn_source        = models.CharField(max_length=100, blank=True, verbose_name='Bridge Connection Source')
    bridge_conn_destination   = models.CharField(max_length=100, blank=True, verbose_name='Bridge Connection Destination')
    dest_port_number          = models.CharField(max_length=20, blank=True, verbose_name='Destination Port Number')
    source_port_number        = models.CharField(max_length=20, blank=True, verbose_name='Source Port Number')

    # ── PTT Control Setting ───────────────────────────────────
    ptt_attack_time   = models.FloatField(null=True, blank=True, verbose_name='PTT Attack Time (ms)')
    ptt_release_time  = models.FloatField(null=True, blank=True, verbose_name='PTT Release Time (ms)')
    ptt_voice_delay   = models.FloatField(null=True, blank=True, verbose_name='PTT Voice Delay (ms)')
    ptt_vox_threshold = models.FloatField(null=True, blank=True, verbose_name='PTT VOX Threshold (%)')

    # ── Receive Detection Setting ─────────────────────────────
    rx_attack_time   = models.FloatField(null=True, blank=True, verbose_name='RX Attack Time (ms)')
    rx_release_time  = models.FloatField(null=True, blank=True, verbose_name='RX Release Time (ms)')
    rx_voice_delay   = models.FloatField(null=True, blank=True, verbose_name='RX Voice Delay (ms)')
    rx_vox_threshold = models.FloatField(null=True, blank=True, verbose_name='RX VOX Threshold (%)')

    # ── Pengujian ─────────────────────────────────────────────
    test_radio_master = models.CharField(max_length=3, blank=True, choices=STATUS_CHECK, verbose_name='Test Fungsi Radio ke RoIP Master')
    test_ping_master  = models.FloatField(null=True, blank=True, verbose_name='Test Ping ke RoIP Master (ms)')

    catatan = models.TextField(blank=True, default='')

    class Meta:
        verbose_name = 'Maintenance RoIP'


# ─────────────────────────────────────────────────────────────────────
# DETAIL UPS (Uninterruptible Power Supply)
# ─────────────────────────────────────────────────────────────────────
class MaintenanceUPS(models.Model):

    STATUS_CHECK = (('OK', 'OK'), ('NOK', 'NOK'),)

    maintenance = models.OneToOneField(Maintenance, on_delete=models.CASCADE)

    # ── Informasi UPS ────────────────────────────────────────────────
    ups_merk        = models.CharField(max_length=100, blank=True, verbose_name='Merk UPS')
    ups_model       = models.CharField(max_length=100, blank=True, verbose_name='Model UPS')
    ups_kapasitas   = models.CharField(max_length=50,  blank=True, verbose_name='Kapasitas (VA/kVA)')
    ups_kondisi     = models.CharField(max_length=3,   blank=True, choices=STATUS_CHECK, verbose_name='Kondisi UPS')

    # ── Pengukuran Input (AC) ────────────────────────────────────────
    v_input_r       = models.FloatField(null=True, blank=True, verbose_name='V Input R-N (V)')
    v_input_s       = models.FloatField(null=True, blank=True, verbose_name='V Input S-N (V)')
    v_input_t       = models.FloatField(null=True, blank=True, verbose_name='V Input T-N (V)')
    f_input         = models.FloatField(null=True, blank=True, verbose_name='Frekuensi Input (Hz)')

    # ── Pengukuran Output (AC) ───────────────────────────────────────
    v_output_r      = models.FloatField(null=True, blank=True, verbose_name='V Output R-N (V)')
    v_output_s      = models.FloatField(null=True, blank=True, verbose_name='V Output S-N (V)')
    v_output_t      = models.FloatField(null=True, blank=True, verbose_name='V Output T-N (V)')
    f_output        = models.FloatField(null=True, blank=True, verbose_name='Frekuensi Output (Hz)')
    a_load          = models.FloatField(null=True, blank=True, verbose_name='Arus Beban (A)')
    percent_load    = models.FloatField(null=True, blank=True, verbose_name='Beban (%)')

    # ── Battery ──────────────────────────────────────────────────────
    bat_merk            = models.CharField(max_length=100, blank=True, verbose_name='Merk Battery')
    bat_tipe            = models.CharField(max_length=100, blank=True, verbose_name='Tipe Battery')
    bat_kapasitas       = models.CharField(max_length=50,  blank=True, verbose_name='Kapasitas Battery')
    bat_jumlah_cell     = models.IntegerField(null=True, blank=True, verbose_name='Jumlah Cell')
    bat_kondisi         = models.CharField(max_length=3, blank=True, choices=STATUS_CHECK, verbose_name='Kondisi Battery')
    bat_kondisi_kabel   = models.CharField(max_length=3, blank=True, choices=STATUS_CHECK, verbose_name='Kondisi Kabel Battery')
    bat_v_total         = models.FloatField(null=True, blank=True, verbose_name='V Total Battery (V)')
    # JSON: [{"cell":1,"v_float":1.234,"vd_0":1.220,"vd_1":1.210,"vd_2":1.200,"vd_3":1.195}, ...]
    bat_cells           = models.JSONField(default=list, blank=True, verbose_name='Data Cell Battery')

    # ── Catatan ──────────────────────────────────────────────────────
    catatan = models.TextField(blank=True, default='')

    class Meta:
        verbose_name = 'Maintenance UPS'


class MaintenanceMasterTrip(models.Model):

    VI  = [('normal', 'Normal'), ('abnormal', 'Abnormal')]
    RDY = [('READY', 'READY'), ('NOT', 'NOT')]
    CMM = [('OK', 'OK'), ('NOT', 'NOT')]

    maintenance = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='maintenancemastertrip',
    )

    # ── Visual Inspection ───────────────────────────────────────
    healthy  = models.CharField(max_length=20, choices=VI, default='normal', blank=True)
    trip_led = models.CharField(max_length=20, choices=VI, default='normal', blank=True, verbose_name='Trip LED')
    alarm    = models.CharField(max_length=20, choices=VI, default='normal', blank=True)

    # ── Info Relay ──────────────────────────────────────────────
    merek    = models.CharField(max_length=100, blank=True)
    no_seri  = models.CharField(max_length=100, blank=True, verbose_name='No. Seri')
    target   = models.CharField(max_length=150, blank=True, verbose_name='Target (Trafo/Penyulang)')
    fungsi   = models.CharField(max_length=100, blank=True, verbose_name='Fungsi')
    rasio_ct = models.CharField(max_length=50,  blank=True, verbose_name='Rasio CT')

    # ── Measurement ─────────────────────────────────────────────
    i_a = models.CharField(max_length=20, blank=True, verbose_name='I A (A)')
    i_b = models.CharField(max_length=20, blank=True, verbose_name='I B (A)')
    i_c = models.CharField(max_length=20, blank=True, verbose_name='I C (A)')
    v_a = models.CharField(max_length=20, blank=True, verbose_name='V A (kV)')
    v_b = models.CharField(max_length=20, blank=True, verbose_name='V B (kV)')
    v_c = models.CharField(max_length=20, blank=True, verbose_name='V C (kV)')
    frekuensi = models.CharField(max_length=20, blank=True, verbose_name='Frekuensi (Hz)')

    # ── Setting Relay ────────────────────────────────────────────
    setting_i     = models.CharField(max_length=20, blank=True, verbose_name='I> (A)')
    waktu_i       = models.CharField(max_length=20, blank=True, verbose_name='Waktu I> (s)')
    setting_ii    = models.CharField(max_length=20, blank=True, verbose_name='I>> (A)')
    waktu_ii      = models.CharField(max_length=20, blank=True, verbose_name='Waktu I>> (s)')
    under_power   = models.CharField(max_length=20, blank=True, verbose_name='Under Power (kV)')
    waktu_under   = models.CharField(max_length=20, blank=True, verbose_name='Waktu Under (s)')
    over_power    = models.CharField(max_length=20, blank=True, verbose_name='Over Power (kV)')
    waktu_over    = models.CharField(max_length=20, blank=True, verbose_name='Waktu Over (s)')

    # ── Common Positif RL – Belakang RELE (6 baris) ─────────────
    p1_rl = models.CharField(max_length=20, blank=True); p1_vdc = models.CharField(max_length=20, blank=True); p1_pin = models.CharField(max_length=20, blank=True); p1_tahap_vdc = models.CharField(max_length=20, blank=True); p1_tahap_pin = models.CharField(max_length=20, blank=True)
    p2_rl = models.CharField(max_length=20, blank=True); p2_vdc = models.CharField(max_length=20, blank=True); p2_pin = models.CharField(max_length=20, blank=True); p2_tahap_vdc = models.CharField(max_length=20, blank=True); p2_tahap_pin = models.CharField(max_length=20, blank=True)
    p3_rl = models.CharField(max_length=20, blank=True); p3_vdc = models.CharField(max_length=20, blank=True); p3_pin = models.CharField(max_length=20, blank=True); p3_tahap_vdc = models.CharField(max_length=20, blank=True); p3_tahap_pin = models.CharField(max_length=20, blank=True)
    p4_rl = models.CharField(max_length=20, blank=True); p4_vdc = models.CharField(max_length=20, blank=True); p4_pin = models.CharField(max_length=20, blank=True); p4_tahap_vdc = models.CharField(max_length=20, blank=True); p4_tahap_pin = models.CharField(max_length=20, blank=True)
    p5_rl = models.CharField(max_length=20, blank=True); p5_vdc = models.CharField(max_length=20, blank=True); p5_pin = models.CharField(max_length=20, blank=True); p5_tahap_vdc = models.CharField(max_length=20, blank=True); p5_tahap_pin = models.CharField(max_length=20, blank=True)
    p6_rl = models.CharField(max_length=20, blank=True); p6_vdc = models.CharField(max_length=20, blank=True); p6_pin = models.CharField(max_length=20, blank=True); p6_tahap_vdc = models.CharField(max_length=20, blank=True); p6_tahap_pin = models.CharField(max_length=20, blank=True)

    # ── Common Negatif RL – Selektor Switch (6 baris) ───────────
    n1_rl = models.CharField(max_length=20, blank=True); n1_vdc = models.CharField(max_length=20, blank=True); n1_pin = models.CharField(max_length=20, blank=True); n1_tahap_vdc = models.CharField(max_length=20, blank=True); n1_tahap_pin = models.CharField(max_length=20, blank=True)
    n2_rl = models.CharField(max_length=20, blank=True); n2_vdc = models.CharField(max_length=20, blank=True); n2_pin = models.CharField(max_length=20, blank=True); n2_tahap_vdc = models.CharField(max_length=20, blank=True); n2_tahap_pin = models.CharField(max_length=20, blank=True)
    n3_rl = models.CharField(max_length=20, blank=True); n3_vdc = models.CharField(max_length=20, blank=True); n3_pin = models.CharField(max_length=20, blank=True); n3_tahap_vdc = models.CharField(max_length=20, blank=True); n3_tahap_pin = models.CharField(max_length=20, blank=True)
    n4_rl = models.CharField(max_length=20, blank=True); n4_vdc = models.CharField(max_length=20, blank=True); n4_pin = models.CharField(max_length=20, blank=True); n4_tahap_vdc = models.CharField(max_length=20, blank=True); n4_tahap_pin = models.CharField(max_length=20, blank=True)
    n5_rl = models.CharField(max_length=20, blank=True); n5_vdc = models.CharField(max_length=20, blank=True); n5_pin = models.CharField(max_length=20, blank=True); n5_tahap_vdc = models.CharField(max_length=20, blank=True); n5_tahap_pin = models.CharField(max_length=20, blank=True)
    n6_rl = models.CharField(max_length=20, blank=True); n6_vdc = models.CharField(max_length=20, blank=True); n6_pin = models.CharField(max_length=20, blank=True); n6_tahap_vdc = models.CharField(max_length=20, blank=True); n6_tahap_pin = models.CharField(max_length=20, blank=True)

    # ── Setting AUX RL/BO (6 baris) ─────────────────────────────
    aux1_rl = models.CharField(max_length=30, blank=True); aux1_tf = models.CharField(max_length=30, blank=True); aux1_led = models.CharField(max_length=30, blank=True)
    aux2_rl = models.CharField(max_length=30, blank=True); aux2_tf = models.CharField(max_length=30, blank=True); aux2_led = models.CharField(max_length=30, blank=True)
    aux3_rl = models.CharField(max_length=30, blank=True); aux3_tf = models.CharField(max_length=30, blank=True); aux3_led = models.CharField(max_length=30, blank=True)
    aux4_rl = models.CharField(max_length=30, blank=True); aux4_tf = models.CharField(max_length=30, blank=True); aux4_led = models.CharField(max_length=30, blank=True)
    aux5_rl = models.CharField(max_length=30, blank=True); aux5_tf = models.CharField(max_length=30, blank=True); aux5_led = models.CharField(max_length=30, blank=True)
    aux6_rl = models.CharField(max_length=30, blank=True); aux6_tf = models.CharField(max_length=30, blank=True); aux6_led = models.CharField(max_length=30, blank=True)

    # ── Status Kesiapan & Test COMM – Target (6 device) ─────────
    dev1_nama  = models.CharField(max_length=100, blank=True); dev1_gi = models.CharField(max_length=100, blank=True); dev1_ready = models.CharField(max_length=5, choices=RDY, default='READY', blank=True); dev1_comm = models.CharField(max_length=3, choices=CMM, default='OK', blank=True)
    dev2_nama  = models.CharField(max_length=100, blank=True); dev2_gi = models.CharField(max_length=100, blank=True); dev2_ready = models.CharField(max_length=5, choices=RDY, default='READY', blank=True); dev2_comm = models.CharField(max_length=3, choices=CMM, default='OK', blank=True)
    dev3_nama  = models.CharField(max_length=100, blank=True); dev3_gi = models.CharField(max_length=100, blank=True); dev3_ready = models.CharField(max_length=5, choices=RDY, default='READY', blank=True); dev3_comm = models.CharField(max_length=3, choices=CMM, default='OK', blank=True)
    dev4_nama  = models.CharField(max_length=100, blank=True); dev4_gi = models.CharField(max_length=100, blank=True); dev4_ready = models.CharField(max_length=5, choices=RDY, default='READY', blank=True); dev4_comm = models.CharField(max_length=3, choices=CMM, default='OK', blank=True)
    dev5_nama  = models.CharField(max_length=100, blank=True); dev5_gi = models.CharField(max_length=100, blank=True); dev5_ready = models.CharField(max_length=5, choices=RDY, default='READY', blank=True); dev5_comm = models.CharField(max_length=3, choices=CMM, default='OK', blank=True)
    dev6_nama  = models.CharField(max_length=100, blank=True); dev6_gi = models.CharField(max_length=100, blank=True); dev6_ready = models.CharField(max_length=5, choices=RDY, default='READY', blank=True); dev6_comm = models.CharField(max_length=3, choices=CMM, default='OK', blank=True)

    # ── Catatan ──────────────────────────────────────────────────
    supply_dc = models.CharField(max_length=50, blank=True, verbose_name='*Supply DC')
    selektor  = models.CharField(max_length=50, blank=True, verbose_name='*Selektor')
    catatan   = models.TextField(blank=True, verbose_name='Catatan / Saran Perbaikan')

    class Meta:
        verbose_name = 'Maintenance Master Trip'


# ─────────────────────────────────────────────────────────────
# MAINTENANCE DFR (Digital Fault Recorder / PMU)
# ─────────────────────────────────────────────────────────────

class MaintenanceDFR(models.Model):
    """Isian FR.01-OPS.19 "Formulir Pemeliharaan DFR dan PMU".

    Susunan & label tampilannya di `maintenance/formulir_dfr.py`. Kolom berakhiran
    `_ket` adalah isian titik-titik di kotak kedua formulir ("[ ] ……").
    Kolom yang tidak ada di formulir baku (`dfr_aktif`, `ping_server_2`,
    `ping_dfr_2`) tidak lagi diisi, tapi JANGAN dihapus: berisi data lama.
    """

    YA_TDK  = [('Ya', 'Iya'), ('Tidak', 'Tidak')]
    NRM_ABN = [('Normal', 'Normal'), ('Abnormal', 'Abnormal')]
    TDWN    = [('Terdownload', 'Terdownload'), ('Tidak', 'Tidak')]
    VISUAL  = [('Sangat Baik', 'Sangat Baik'), ('Baik', 'Baik'), ('Kurang Baik', 'Kurang Baik'), ('Jelek', 'Jelek')]
    GPS_CH  = [('Terhubung', 'Terkoneksi'), ('No Koneksi', 'No Koneksi')]
    ALARM   = [('Baik', 'Baik'), ('Ada Alarm', 'Ada Alarm')]

    maintenance = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='maintenancedfr',
    )

    # Satuan semua tegangan bay1_*_v_*/bay2_*_v_* baris ini. Formulir baku memakai V,
    # sedangkan form sebelum FR.01-OPS.19 berlabel kV — angka lamanya tetap kV dan
    # tidak dikonversi (migrasi 0062 menandainya 'kV').
    satuan_tegangan = models.CharField(max_length=2, default='V', editable=False,
                                       choices=[('V', 'V'), ('kV', 'kV')],
                                       verbose_name='Satuan Tegangan')

    # ── Header DFR-specific ──────────────────────────────────────
    bay_feeder_1 = models.CharField(max_length=100, blank=True, verbose_name='BAY/FEEDER 1')
    bay_feeder_2 = models.CharField(max_length=100, blank=True, verbose_name='BAY/FEEDER 2')
    rasio_ct_1   = models.CharField(max_length=50,  blank=True, verbose_name='Rasio CT 1')
    rasio_ct_2   = models.CharField(max_length=50,  blank=True, verbose_name='Rasio CT 2')
    rasio_pt_1   = models.CharField(max_length=50,  blank=True, verbose_name='Rasio PT 1')
    rasio_pt_2   = models.CharField(max_length=50,  blank=True, verbose_name='Rasio PT 2')
    suhu_ruangan = models.CharField(max_length=20,  blank=True, verbose_name='Suhu Ruangan (°C)')
    kelembaban   = models.CharField(max_length=20,  blank=True, verbose_name='Kelembaban (%)')

    # ── I. Pengecekan Panel DFR ──────────────────────────────────
    kartu_kontrol = models.CharField(max_length=30, blank=True, default='Terisi',
                                     choices=[('Terisi','Terisi'),('Tidak','Tidak')],
                                     verbose_name='Mengisi Kartu Kontrol')
    kartu_kontrol_ket = models.CharField(max_length=100, blank=True, verbose_name='Mengisi Kartu Kontrol — keterangan')
    outdoor_panel = models.CharField(max_length=30, blank=True, default='Bersih',
                                     choices=[('Bersih','Bersih'),('Kotor','Kotor')],
                                     verbose_name='Membersihkan Outdoor Panel')
    outdoor_panel_ket = models.CharField(max_length=100, blank=True, verbose_name='Membersihkan Outdoor Panel — keterangan')
    indoor_panel  = models.CharField(max_length=30, blank=True, default='Bersih',
                                     choices=[('Bersih','Bersih'),('Kotor','Kotor')],
                                     verbose_name='Membersihkan Indoor Panel')
    indoor_panel_ket = models.CharField(max_length=100, blank=True, verbose_name='Membersihkan Indoor Panel — keterangan')
    type_dfr      = models.CharField(max_length=50,  blank=True, verbose_name='Type DFR')
    sn_dfr        = models.CharField(max_length=100, blank=True, verbose_name='SN DFR')
    merk_dfr      = models.CharField(max_length=100, blank=True, verbose_name='Merk DFR')
    tergrounding  = models.CharField(max_length=5, blank=True, default='Ya', choices=YA_TDK,
                                     verbose_name='Tergrounding')

    # ── II. GPS dan Display DFR ──────────────────────────────────
    kondisi_gps = models.CharField(max_length=15, blank=True, default='Terhubung', choices=GPS_CH,
                                   verbose_name='Kondisi Koneksi GPS')
    kondisi_lcd = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN,
                                   verbose_name='Kondisi LCD dan Keypad')
    waktu_dfr   = models.CharField(max_length=30, blank=True, default='Sesuai',
                                   choices=[('Sesuai','Sesuai'),('Tidak Sesuai','Tidak Sesuai')],
                                   verbose_name='Pengecekan Waktu DFR')
    waktu_dfr_ket = models.CharField(max_length=100, blank=True, verbose_name='Pengecekan Waktu DFR — keterangan')

    # ── III. Disturbance Fault Recorder ─────────────────────────
    # Tidak ada di FR.01-OPS.19 — hanya dibaca dari data lama (bawaan kosong
    # supaya baris baru tidak mengaku "DFR Aktif" tanpa ada yang mengisinya).
    dfr_aktif      = models.CharField(max_length=5,  blank=True, default='', choices=YA_TDK,
                                      verbose_name='DFR Aktif (form lama)')
    pembersihan_parts = models.CharField(max_length=5, blank=True, default='Ya', choices=YA_TDK,
                                         verbose_name='Pembersihan Parts')
    fisik_alarm    = models.CharField(max_length=15, blank=True, default='Baik', choices=ALARM,
                                      verbose_name='Pemeriksaan Fisik & Alarm')
    fisik_alarm_ket = models.CharField(max_length=100, blank=True, verbose_name='Pemeriksaan Fisik & Alarm — keterangan')
    fungsi_rekaman = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN,
                                      verbose_name='Pemeriksaan Fungsi Rekaman')
    fungsi_rekaman_ket = models.CharField(max_length=100, blank=True, verbose_name='Pemeriksaan Fungsi Rekaman — keterangan')

    # ── IV. Jenis Media Komunikasi ───────────────────────────────
    visual_5r     = models.CharField(max_length=15, blank=True, default='Baik', choices=VISUAL,
                                     verbose_name='Visual & 5R')
    front_port_ip = models.CharField(max_length=50, blank=True, verbose_name='Front Port IP')
    rear_port_ip  = models.CharField(max_length=50, blank=True, verbose_name='Rear Port IP')
    # Fiber Optic
    fo_tx = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN, verbose_name='FO Tx')
    fo_rx = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN, verbose_name='FO Rx')
    fo_tx_nilai = models.CharField(max_length=50, blank=True, verbose_name='FO Tx — nilai')
    fo_rx_nilai = models.CharField(max_length=50, blank=True, verbose_name='FO Rx — nilai')
    # Converter FO to Ethernet
    conv_tx = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN, verbose_name='Converter Tx')
    conv_rx = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN, verbose_name='Converter Rx')
    conv_tx_nilai = models.CharField(max_length=50, blank=True, verbose_name='Converter Tx — nilai')
    conv_rx_nilai = models.CharField(max_length=50, blank=True, verbose_name='Converter Rx — nilai')
    # LAN Cable Ethernet
    lan_tx = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN, verbose_name='LAN Tx')
    lan_rx = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN, verbose_name='LAN Rx')
    lan_tx_nilai = models.CharField(max_length=50, blank=True, verbose_name='LAN Tx — nilai')
    lan_rx_nilai = models.CharField(max_length=50, blank=True, verbose_name='LAN Rx — nilai')
    # Ping Test
    ping_server_1      = models.CharField(max_length=10, blank=True, verbose_name='Ping Server (ms)')
    ping_server_loss   = models.CharField(max_length=10, blank=True, verbose_name='Ping Server (% loss)')
    # ping_*_2 = pengukuran ms kedua dari form lama, BUKAN % loss.
    ping_server_2      = models.CharField(max_length=10, blank=True, verbose_name='Ping Server #2 (ms, form lama)')
    ping_server_status = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN,
                                          verbose_name='Ping Server Status')
    ping_dfr_1         = models.CharField(max_length=10, blank=True, verbose_name='Ping DFR (ms)')
    ping_dfr_loss      = models.CharField(max_length=10, blank=True, verbose_name='Ping DFR (% loss)')
    ping_dfr_2         = models.CharField(max_length=10, blank=True, verbose_name='Ping DFR #2 (ms, form lama)')
    ping_dfr_status    = models.CharField(max_length=10, blank=True, default='Normal', choices=NRM_ABN,
                                          verbose_name='Ping DFR Status')

    # ── V. Software / Backup / Power ────────────────────────────
    software_config  = models.CharField(max_length=15, blank=True, default='Terdownload', choices=TDWN,
                                        verbose_name='Software/Config Terdownload')
    software_config_ket = models.CharField(max_length=100, blank=True, verbose_name='Software/Config — keterangan')
    rekaman_gangguan = models.CharField(max_length=15, blank=True, default='Terdownload', choices=TDWN,
                                        verbose_name='Rekaman Gangguan Terdownload')
    rekaman_gangguan_ket = models.CharField(max_length=100, blank=True, verbose_name='Rekaman Gangguan — keterangan')
    v_input_power    = models.CharField(max_length=20, blank=True, verbose_name='Tegangan Input Power (VDC)')
    v_backup         = models.CharField(max_length=20, blank=True, verbose_name='Tegangan Backup (VDC)')
    kapasitas_memory = models.CharField(max_length=30, blank=True, verbose_name='Kapasitas Memory DFR')
    catatan_khusus   = models.TextField(blank=True, verbose_name='Catatan Khusus DFR')
    pmu_id           = models.CharField(max_length=100, blank=True, verbose_name='PMU ID')
    pmu_status       = models.CharField(max_length=10, blank=True, default='', verbose_name='Data PMU',
                                        choices=[('Include', 'Include PMU'), ('NA', 'NA PMU')])
    pmu_via          = models.CharField(max_length=25, blank=True, default='', verbose_name='Data PMU via',
                                        choices=[('WAMS', 'WAMS'),
                                                 ('PMU Connection Tester', 'PMU Connection Tester')])

    # ── Pengukuran BAY 1 ─────────────────────────────────────────
    # Analog Input DFR
    bay1_dfr_v_r = models.CharField(max_length=20, blank=True); bay1_dfr_v_s = models.CharField(max_length=20, blank=True); bay1_dfr_v_t = models.CharField(max_length=20, blank=True); bay1_dfr_v_n = models.CharField(max_length=20, blank=True)
    bay1_dfr_i_r = models.CharField(max_length=20, blank=True); bay1_dfr_i_s = models.CharField(max_length=20, blank=True); bay1_dfr_i_t = models.CharField(max_length=20, blank=True); bay1_dfr_i_n = models.CharField(max_length=20, blank=True)
    bay1_dfr_hz  = models.CharField(max_length=20, blank=True)
    # IED Meter Pembanding
    bay1_ied_v_r = models.CharField(max_length=20, blank=True); bay1_ied_v_s = models.CharField(max_length=20, blank=True); bay1_ied_v_t = models.CharField(max_length=20, blank=True); bay1_ied_v_n = models.CharField(max_length=20, blank=True)
    bay1_ied_i_r = models.CharField(max_length=20, blank=True); bay1_ied_i_s = models.CharField(max_length=20, blank=True); bay1_ied_i_t = models.CharField(max_length=20, blank=True); bay1_ied_i_n = models.CharField(max_length=20, blank=True)
    bay1_ied_hz  = models.CharField(max_length=20, blank=True)

    # ── Pengukuran BAY 2 ─────────────────────────────────────────
    # Analog Input DFR
    bay2_dfr_v_r = models.CharField(max_length=20, blank=True); bay2_dfr_v_s = models.CharField(max_length=20, blank=True); bay2_dfr_v_t = models.CharField(max_length=20, blank=True); bay2_dfr_v_n = models.CharField(max_length=20, blank=True)
    bay2_dfr_i_r = models.CharField(max_length=20, blank=True); bay2_dfr_i_s = models.CharField(max_length=20, blank=True); bay2_dfr_i_t = models.CharField(max_length=20, blank=True); bay2_dfr_i_n = models.CharField(max_length=20, blank=True)
    bay2_dfr_hz  = models.CharField(max_length=20, blank=True)
    # IED Meter Pembanding
    bay2_ied_v_r = models.CharField(max_length=20, blank=True); bay2_ied_v_s = models.CharField(max_length=20, blank=True); bay2_ied_v_t = models.CharField(max_length=20, blank=True); bay2_ied_v_n = models.CharField(max_length=20, blank=True)
    bay2_ied_i_r = models.CharField(max_length=20, blank=True); bay2_ied_i_s = models.CharField(max_length=20, blank=True); bay2_ied_i_t = models.CharField(max_length=20, blank=True); bay2_ied_i_n = models.CharField(max_length=20, blank=True)
    bay2_ied_hz  = models.CharField(max_length=20, blank=True)

    class Meta:
        verbose_name = 'Maintenance DFR'


# ─────────────────────────────────────────────────────────────
# BERITA ACARA RECORD (histori BA yang sudah dibuat)
# ─────────────────────────────────────────────────────────────

def ba_eviden_upload(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.jpg'
    tgl = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    return f'ba_eviden/{instance.ba.jenis}_{instance.urutan}_{tgl}{ext}'


def ba_file_upload(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.pdf'
    nomor_slug = re.sub(r'[^\w]+', '_', instance.nomor_ba or 'BA').strip('_')[:40]
    tgl = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    return f'ba_upload/{nomor_slug}_{tgl}{ext}'


class BeritaAcaraRecord(models.Model):
    JENIS_CHOICES = [
        ('pemasangan',   'Pemasangan'),
        ('pembongkaran', 'Pembongkaran'),
        ('penggantian',  'Penggantian'),
        ('gangguan',     'Gangguan'),
        ('penormalan',   'Penormalan'),
        ('lainnya',      'Lainnya'),
    ]
    TTD_STATUS_CHOICES = [
        ('draft',             'Draft'),
        ('menunggu_engineer', 'Menunggu TTD Engineer'),
        ('signed_engineer',   'Sudah TTD Engineer'),
        ('signed_am',         'Selesai'),
    ]
    jenis      = models.CharField(max_length=20, choices=JENIS_CHOICES)
    jenis_lain = models.CharField(
        max_length=200, blank=True,
        verbose_name='Kategori Lain',
        help_text="Label kategori custom saat jenis='lainnya'.",
    )
    nomor_ba   = models.CharField(max_length=200, blank=True)
    tanggal    = models.DateField()
    pelaksana  = models.CharField(max_length=200)
    nip        = models.CharField(max_length=100, blank=True)
    jabatan    = models.CharField(max_length=200, blank=True)
    catatan    = models.TextField(blank=True)
    rows_data  = models.JSONField(default=list)
    columns_data = models.JSONField(
        default=list, blank=True,
        help_text='Header kolom custom untuk BA generik (lainnya/penormalan). '
                  'Kosong untuk jenis dengan template tetap.',
    )
    file_upload = models.FileField(
        upload_to=ba_file_upload, blank=True, null=True,
        validators=ba_file_validators,
        verbose_name='File BA (Upload)',
        help_text='Dokumen BA yang sudah jadi (hasil upload langsung, tanpa generate PDF)',
    )
    sumber_maintenance = models.ForeignKey(
        'maintenance.Maintenance', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='berita_acara',
        verbose_name='Terbit dari Pemeliharaan',
        help_text='Terisi bila BA ini terbit otomatis dari form pemeliharaan '
                  'corrective. Dipakai supaya satu perbaikan tidak menerbitkan '
                  'BA berkali-kali saat formnya disimpan ulang.',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ba_records'
    )
    # ── Tanda Tangan ──────────────────────────────────────────
    ttd_status      = models.CharField(max_length=30, choices=TTD_STATUS_CHOICES, default='draft')
    ttd_req_to      = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='ba_ttd_requests'
    )
    ttd_engineer    = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='ba_signed_engineer'
    )
    ttd_engineer_at = models.DateTimeField(null=True, blank=True)
    ttd_am          = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='ba_signed_am'
    )
    ttd_am_at       = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Berita Acara Record'

    @property
    def kategori_display(self):
        """Label kategori — pakai jenis_lain bila jenis='lainnya' dan terisi."""
        if self.jenis == 'lainnya' and self.jenis_lain.strip():
            return self.jenis_lain.strip()
        return self.get_jenis_display()

    @property
    def punya_ttd(self):
        """Sudah ada tanda tangan digital di BA ini.

        Dibaca dari penanda tangannya, bukan dari ttd_status: BA hasil unggah
        berstatus 'signed_am' (dokumen jadi) tanpa satu pun TTD digital.
        """
        return bool(self.ttd_engineer_id or self.ttd_am_id)

    @property
    def is_generic(self):
        """True untuk BA bebas-kolom (lainnya/penormalan) yang pakai columns_data."""
        return self.jenis in ('lainnya', 'penormalan')

    def __str__(self):
        return f'{self.kategori_display} — {self.nomor_ba or "(tanpa nomor)"}'


# Jenis perangkat (nama DeviceType, uppercase) yang memakai form, model, halaman
# detail, dan PDF Master Station. SATU-SATUNYA daftar: DEVICE_FORM_MAP, halaman
# detail, ekspor PDF, dan peta template/builder di pdf_weasy membacanya dari
# sini. Dulu daftarnya disalin di tujuh tempat, dan jenis yang terlewat di satu
# tempat tidak memunculkan error apa pun — form-nya jatuh ke form generik, atau
# PDF-nya keluar tanpa hasil pemeliharaan.
JENIS_MASTER_STATION = (
    'MASTER STATION',
    'WORKSTATION SCADA',
    'SERVER TELKOM',
    'SERVER PROSIS',
    'WORKSTATION PC',
    'VM SCADA',
)


class MaintenanceMasterStation(models.Model):

    BERSIH_CHOICES = (('BERSIH', 'Bersih'), ('TIDAK BERSIH', 'Tidak Bersih'),)
    OK_NOK         = (('OK', 'OK'), ('NOK', 'NOK'),)
    OK_ALARM       = (('OK', 'OK'), ('ALARM', 'Alarm'),)
    ADA_CHOICES    = (('ADA', 'Ada'), ('TIDAK ADA', 'Tidak Ada'),)
    KONDISI_CHOICES = (
        ('PC/SB/TR/ON', 'PC / SB / TR / ON'),
        ('NC/OFF',      'NC / OFF'),
    )
    FAN_PS_CHOICES = (
        ('ADA, BERFUNGSI',       'Ada, Berfungsi'),
        ('ADA, TIDAK BERFUNGSI', 'Ada, Tidak Berfungsi'),
        ('TIDAK ADA',            'Tidak Ada'),
    )

    maintenance = models.OneToOneField(
        Maintenance, on_delete=models.CASCADE,
        related_name='maintenancemasterstation'
    )

    # ── Spesifikasi ──────────────────────────────────────────────────────
    spek_merk         = models.CharField(max_length=100, blank=True, default='', verbose_name='Merk')
    spek_type         = models.CharField(max_length=100, blank=True, default='', verbose_name='Type')
    spek_os           = models.CharField(max_length=100, blank=True, default='', verbose_name='Operating System')
    spek_firmware     = models.CharField(max_length=100, blank=True, default='', verbose_name='Firmware Version')
    spek_config_ver   = models.CharField(max_length=100, blank=True, default='', verbose_name='Configuration Version')
    spek_ip           = models.CharField(max_length=50,  blank=True, default='', verbose_name='IP Address')

    # ── Kondisi Peralatan ─────────────────────────────────────────────────
    kondisi_server    = models.CharField(max_length=20, blank=True, default='', choices=BERSIH_CHOICES, verbose_name='Server / Workstation')
    kondisi_panel     = models.CharField(max_length=20, blank=True, default='', choices=BERSIH_CHOICES, verbose_name='Panel')
    temp_ruangan      = models.FloatField(null=True, blank=True, verbose_name='Temperatur Ruangan (°C)')
    temp_peralatan    = models.FloatField(null=True, blank=True, verbose_name='Temperatur Peralatan (°C)')
    kondisi_sebelum   = models.CharField(max_length=20, blank=True, default='', choices=KONDISI_CHOICES, verbose_name='Kondisi Sebelum')
    kondisi_sesudah   = models.CharField(max_length=20, blank=True, default='', choices=KONDISI_CHOICES, verbose_name='Kondisi Sesudah')
    power_supply      = models.CharField(max_length=30, blank=True, default='', choices=FAN_PS_CHOICES, verbose_name='Power Supply')
    power_supply_jml  = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Jumlah Power Supply')
    fan_processor     = models.CharField(max_length=30, blank=True, default='', choices=FAN_PS_CHOICES, verbose_name='Fan Processor')
    fan_processor_jml = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Jumlah Fan Processor')

    # ── Performa Peralatan ────────────────────────────────────────────────
    cpu_merk          = models.CharField(max_length=100, blank=True, default='', verbose_name='CPU Merk/Jumlah')
    ram_merk          = models.CharField(max_length=100, blank=True, default='', verbose_name='RAM Merk/Jumlah')
    ram_kapasitas     = models.CharField(max_length=100, blank=True, default='', verbose_name='RAM Kapasitas/Terpakai')
    storage_merk      = models.CharField(max_length=100, blank=True, default='', verbose_name='Storage Merk/Jumlah')
    storage_kapasitas = models.CharField(max_length=100, blank=True, default='', verbose_name='Storage Kapasitas/Terpakai')
    vga_merk          = models.CharField(max_length=100, blank=True, default='', verbose_name='VGA Card Merk')
    vga_kondisi       = models.CharField(max_length=10,  blank=True, default='', choices=OK_NOK,  verbose_name='VGA Card Kondisi')
    indikasi_alarm    = models.CharField(max_length=15,  blank=True, default='', choices=ADA_CHOICES, verbose_name='Indikasi Alarm/Error')
    time_sync         = models.CharField(max_length=10,  blank=True, default='', choices=OK_NOK,  verbose_name='Time Synchronization')

    # ── Komunikasi ────────────────────────────────────────────────────────
    copper_jumlah     = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Copper — Jumlah')
    copper_kondisi    = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='Copper — Kondisi')
    fo_jumlah         = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='FO — Jumlah')
    fo_kondisi        = models.CharField(max_length=10, blank=True, default='', choices=OK_ALARM, verbose_name='FO — Kondisi')
    komm_1            = models.CharField(max_length=200, blank=True, default='', verbose_name='Komunikasi 1')
    komm_2            = models.CharField(max_length=200, blank=True, default='', verbose_name='Komunikasi 2')

    class Meta:
        verbose_name = 'Maintenance Master Station'


class BeritaAcaraEviden(models.Model):
    ba      = models.ForeignKey(BeritaAcaraRecord, on_delete=models.CASCADE, related_name='evidens')
    gambar  = models.ImageField(upload_to=ba_eviden_upload)
    catatan = models.CharField(max_length=500, blank=True)
    urutan  = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['urutan']


# ─────────────────────────────────────────────────────────────
# FORM OFFLINE — form pemeliharaan yang diisi di kertas/Word, diunggah
# ─────────────────────────────────────────────────────────────
def form_offline_upload(instance, filename):
    ext   = os.path.splitext(filename)[1].lower()
    nama  = slugify_simple(instance.device.nama if instance.device_id else 'PERANGKAT')
    waktu = timezone.localtime(timezone.now())
    return f'form_offline/{waktu:%Y-%m}/{nama}_{waktu:%Y%m%d_%H%M%S}{ext}'


class FormOffline(models.Model):
    """Form pemeliharaan offline (PDF/Word) yang diunggah teknisi untuk satu
    perangkat, lalu divalidasi ("mengetahui") oleh Asisten Manager.

    Selama MENUNGGU validasi, form ini sengaja tidak dihitung di mana pun —
    bukan di Laporan Pemeliharaan, riwayat perangkat, jadwal, maupun health
    index. Satu-satunya pengecualian Lead Measure (`lead_measure/umum.py`),
    yang mengukur pekerjaan yang sudah terlaksana dan menandainya "belum TTD". Begitu divalidasi, satu baris `Maintenance` (Preventive, Done,
    signed_by = AM yang memvalidasi) dibuat dan ditautkan lewat
    `maintenance`. Semua perhitungan yang sudah ada otomatis memasukkannya
    tanpa satu pun query lain yang perlu tahu soal form offline.

    Validasi AM TIDAK membubuhkan tanda tangan ke dokumen yang diunggah —
    hanya dicatat siapa dan kapan.
    """
    STATUS_MENUNGGU   = 'menunggu'
    STATUS_DIVALIDASI = 'divalidasi'
    STATUS_DITOLAK    = 'ditolak'
    STATUS_CHOICES = (
        (STATUS_MENUNGGU,   'Menunggu Validasi'),
        (STATUS_DIVALIDASI, 'Divalidasi'),
        (STATUS_DITOLAK,    'Ditolak'),
    )

    device          = models.ForeignKey(Device, on_delete=models.CASCADE,
                                        related_name='form_offline', verbose_name='Perangkat')
    tanggal         = models.DateTimeField(verbose_name='Tanggal Pemeliharaan')
    pelaksana_names = models.JSONField(default=list, verbose_name='Pelaksana')
    berkas          = models.FileField(upload_to=form_offline_upload,
                                       validators=form_offline_validators,
                                       verbose_name='Berkas Form (PDF/Word)')
    nama_berkas     = models.CharField(max_length=255, blank=True,
                                       verbose_name='Nama berkas asli')
    status          = models.CharField(max_length=12, choices=STATUS_CHOICES,
                                       default=STATUS_MENUNGGU, db_index=True)
    divalidasi_oleh = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='form_offline_divalidasi',
                                        verbose_name='Divalidasi / ditolak oleh')
    divalidasi_pada = models.DateTimeField(null=True, blank=True,
                                           verbose_name='Waktu validasi / penolakan')
    alasan_tolak    = models.TextField(blank=True, default='', verbose_name='Alasan ditolak')
    maintenance     = models.OneToOneField('Maintenance', on_delete=models.SET_NULL,
                                           null=True, blank=True, related_name='form_offline',
                                           verbose_name='Pemeliharaan hasil validasi')
    created_by      = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='form_offline_diunggah',
                                        verbose_name='Diunggah oleh')
    created_at      = models.DateTimeField(auto_now_add=True, verbose_name='Diunggah pada')
    updated_at      = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Form Offline'
        verbose_name_plural = 'Form Offline'

    def __str__(self):
        return f'Form offline {self.device} — {timezone.localtime(self.tanggal):%d %b %Y}'

    @property
    def berkas_pdf(self):
        return (self.berkas.name or '').lower().endswith('.pdf')
