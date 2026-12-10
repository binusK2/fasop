"""
kWh Meter — sistem aset yang sengaja TERPISAH dari Peralatan (devices.Device).

Device milik Teknisi menyimpan lokasi sebagai teks dan spesifikasinya di JSON
per jenis; kWh Meter punya bentuk data sendiri (rasio CT/PT, faktor kali,
masa tera, stand pembacaan) dan diisi role Meter yang tidak melihat inventaris
Peralatan sama sekali. Yang dipakai bersama hanya master lokasi
(devices.SiteLocation), lewat ForeignKey — bukan teks — supaya lokasi kWh
Meter tidak mungkin salah ketik atau tertinggal saat nama GI diganti.
"""
import os
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


def _bersih(teks, bawaan):
    import re
    teks = str(teks or bawaan).strip().upper()
    teks = re.sub(r'[^\w\s-]', '', teks)
    return re.sub(r'\s+', '_', teks)[:40] or bawaan


def foto_meter_upload(instance, filename):
    # Tidak dipakai lagi oleh model (KwhMeter.foto dipindah ke FotoKwhMeter),
    # tapi migrasi 0001 merujuknya — jangan dihapus.
    ext = os.path.splitext(filename)[1].lower() or '.jpg'
    tgl = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    return f'kwh_meter/aset/{_bersih(instance.nama, "KWH")}_{tgl}{ext}'


def foto_aset_upload(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.jpg'
    tgl = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    nama = instance.meter.nama if instance.meter_id else 'KWH'
    return f'kwh_meter/foto/{_bersih(nama, "KWH")}_{tgl}{ext}'


def foto_aset_thumb_upload(instance, filename):
    tgl = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    nama = instance.meter.nama if instance.meter_id else 'KWH'
    return f'kwh_meter/foto/kecil/{_bersih(nama, "KWH")}_{tgl}.jpg'


def foto_baca_upload(instance, filename):
    ext = os.path.splitext(filename)[1].lower() or '.jpg'
    tgl = timezone.localtime(timezone.now()).strftime('%Y%m%d_%H%M%S')
    nama = instance.meter.nama if instance.meter_id else 'KWH'
    return f'kwh_meter/baca/{_bersih(nama, "KWH")}_{tgl}{ext}'



class PemilikAset(models.Model):
    """
    Pilihan "aset ini dimiliki oleh siapa" untuk kWh Meter.

    Daftarnya diisi Administrator di site admin (kWh Meter → Pemilik Aset),
    bukan di kode — menambah pemilik baru tidak butuh migrasi maupun deploy.
    Pemilik yang tidak dipakai lagi cukup dinonaktifkan: ia hilang dari form,
    tapi meter yang sudah menunjuknya tetap menampilkan namanya.
    """
    nama = models.CharField(max_length=150, unique=True, verbose_name='Nama Pemilik')
    keterangan = models.CharField(max_length=255, blank=True, verbose_name='Keterangan')
    urutan = models.PositiveIntegerField(default=0, verbose_name='Urutan Tampil',
                                         help_text='Angka kecil tampil lebih dulu di pilihan form.')
    aktif = models.BooleanField(default=True, verbose_name='Aktif',
                                help_text='Hilangkan centang supaya tidak muncul lagi di form.')

    class Meta:
        verbose_name = 'Pemilik Aset'
        verbose_name_plural = 'Pemilik Aset'
        ordering = ['urutan', 'nama']

    def __str__(self):
        return self.nama


class KwhMeter(models.Model):
    FUNGSI_CHOICES = (
        ('transaksi',  'Transaksi / Ekspor-Impor'),
        ('penghantar', 'Penghantar (Line)'),
        ('trafo',      'Trafo Tenaga'),
        ('ibt',        'IBT'),
        ('penyulang',  'Penyulang (Feeder)'),
        ('pembangkit', 'Pembangkit'),
        ('ps',         'Pemakaian Sendiri (PS)'),
        ('lainnya',    'Lainnya'),
    )
    JENIS_CHOICES = (
        ('elektronik',     'Elektronik / Digital'),
        ('elektromekanik', 'Elektromekanik (Analog)'),
    )
    FASA_CHOICES = (
        ('3', '3 Fasa'),
        ('1', '1 Fasa'),
    )
    KELAS_CHOICES = (
        ('0.2S', '0.2S'),
        ('0.5S', '0.5S'),
        ('0.2',  '0.2'),
        ('0.5',  '0.5'),
        ('1',    '1'),
        ('2',    '2'),
    )
    KOMUNIKASI_CHOICES = (
        ('manual', 'Baca Manual'),
        ('amr',    'AMR (Modem / GSM)'),
        ('lan',    'LAN / TCP-IP'),
        ('rs485',  'RS-485 / Modbus'),
    )
    STATUS_CHOICES = (
        ('operasi',       'Operasi'),
        ('gangguan',      'Gangguan'),
        ('tidak_operasi', 'Tidak Operasi'),
    )

    # Warna per fungsi — satu tempat, dipakai chart dashboard dan badge daftar.
    WARNA_FUNGSI = {
        'transaksi':  '#2563eb',
        'penghantar': '#0891b2',
        'trafo':      '#7c3aed',
        'ibt':        '#db2777',
        'penyulang':  '#ea580c',
        'pembangkit': '#16a34a',
        'ps':         '#ca8a04',
        'lainnya':    '#64748b',
    }

    # Tera yang jatuh tempo dalam rentang ini ditandai "segera" di dashboard.
    TERA_SEGERA_HARI = 60

    lokasi = models.ForeignKey(
        'devices.SiteLocation', on_delete=models.PROTECT,
        related_name='kwh_meter_set', verbose_name='Lokasi / GI',
        help_text='Master lokasi yang sama dengan Peralatan.',
    )
    nama = models.CharField(
        max_length=150, verbose_name='Nama / Bay',
        help_text='Contoh: kWh Meter Penghantar Tello - Sungguminasa 1',
    )
    pemilik = models.ForeignKey(
        PemilikAset, on_delete=models.PROTECT, null=True, blank=True,
        related_name='kwh_meter_set', verbose_name='Pemilik Aset',
        help_text='Aset ini dimiliki oleh siapa. Pilihannya diatur Administrator di site admin.',
    )
    fungsi = models.CharField(max_length=20, choices=FUNGSI_CHOICES, default='transaksi',
                              db_index=True, verbose_name='Fungsi')
    nomor_meter = models.CharField(max_length=60, blank=True, verbose_name='Nomor / ID Meter',
                                   help_text='ID pelanggan / nomor register meter, bila ada.')
    merk = models.CharField(max_length=100, verbose_name='Merk')
    tipe = models.CharField(max_length=100, blank=True, verbose_name='Tipe')
    serial_number = models.CharField(max_length=100, blank=True, verbose_name='Serial Number')
    jenis_meter = models.CharField(max_length=20, choices=JENIS_CHOICES, default='elektronik',
                                   verbose_name='Jenis Meter')
    fasa = models.CharField(max_length=1, choices=FASA_CHOICES, default='3', verbose_name='Fasa')
    kelas_akurasi = models.CharField(max_length=5, choices=KELAS_CHOICES, blank=True,
                                     verbose_name='Kelas Akurasi')
    tegangan_nominal = models.CharField(max_length=50, blank=True, verbose_name='Tegangan Nominal',
                                        help_text='Contoh: 3 x 57,7/100 V')
    arus_nominal = models.CharField(max_length=50, blank=True, verbose_name='Arus Nominal',
                                    help_text='Contoh: 1(2) A atau 5(6) A')
    rasio_ct = models.CharField(max_length=50, blank=True, verbose_name='Rasio CT',
                                help_text='Contoh: 2000/1 A')
    rasio_pt = models.CharField(max_length=50, blank=True, verbose_name='Rasio PT',
                                help_text='Contoh: 150000/100 V')
    faktor_kali = models.DecimalField(
        max_digits=14, decimal_places=4, default=1, verbose_name='Faktor Kali',
        help_text='Pengali stand meter ke besaran primer (rasio CT × rasio PT). '
                  'Isi 1 bila meter sudah membaca sisi primer.',
    )
    konstanta = models.CharField(max_length=50, blank=True, verbose_name='Konstanta Meter',
                                 help_text='Contoh: 10000 imp/kWh')
    komunikasi = models.CharField(max_length=10, choices=KOMUNIKASI_CHOICES, default='manual',
                                  verbose_name='Media Pembacaan')
    tahun_pasang = models.PositiveIntegerField(null=True, blank=True, verbose_name='Tahun Pasang')
    tanggal_tera = models.DateField(null=True, blank=True, verbose_name='Tanggal Tera Terakhir')
    tera_berikutnya = models.DateField(null=True, blank=True, verbose_name='Tera Berikutnya')
    nomor_segel = models.CharField(max_length=100, blank=True, verbose_name='Nomor Segel')
    status_operasi = models.CharField(max_length=20, choices=STATUS_CHOICES, default='operasi',
                                      db_index=True, verbose_name='Status Operasi')
    keterangan = models.TextField(blank=True, verbose_name='Keterangan')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='kwh_meter_dibuat', verbose_name='Ditambahkan oleh')
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='kwh_meter_dihapus')
    is_deleted = models.BooleanField(default=False, db_index=True)

    class Meta:
        verbose_name = 'kWh Meter'
        verbose_name_plural = 'kWh Meter'
        ordering = ['lokasi__nama', 'nama']
        indexes = [
            models.Index(fields=['is_deleted', 'lokasi'], name='kwh_del_lokasi_idx'),
        ]

    def __str__(self):
        return f'{self.nama} — {self.lokasi}'

    # ── Tera ───────────────────────────────────────────────────────
    @property
    def status_tera(self):
        """'lewat' / 'segera' / 'ok', atau '' kalau jadwal tera belum diisi."""
        if not self.tera_berikutnya:
            return ''
        hari_ini = timezone.localdate()
        if self.tera_berikutnya < hari_ini:
            return 'lewat'
        if self.tera_berikutnya <= hari_ini + timedelta(days=self.TERA_SEGERA_HARI):
            return 'segera'
        return 'ok'

    @property
    def warna_fungsi(self):
        return self.WARNA_FUNGSI.get(self.fungsi, '#64748b')

    @property
    def status_warna(self):
        return {'operasi': 'success', 'gangguan': 'danger'}.get(self.status_operasi, 'secondary')


class FotoKwhMeter(models.Model):
    """
    Foto peralatan kWh Meter (bisa banyak per meter: tampak depan, nameplate,
    segel, wiring, ...).

    Hapus dari halaman detail = SOFT DELETE, sama seperti devices.DeviceEviden:
    berkasnya dibiarkan di disk supaya foto yang terhapus tidak sengaja bisa
    dipulihkan dari site admin. Berkas (dan thumbnail-nya) baru dibuang saat
    barisnya dihapus permanen — lihat kwh_meter/signals.py. Tidak ada manager
    penyaring: query baru wajib menambah is_deleted=False sendiri.
    """
    # Saran isian keterangan di form (datalist) — teks tetap bebas.
    SARAN_KETERANGAN = (
        'Tampak depan', 'Nameplate / pelat nama', 'Layar meter', 'Segel',
        'Terminal / wiring', 'Panel / lemari meter', 'CT / PT',
    )

    meter = models.ForeignKey(KwhMeter, on_delete=models.CASCADE, related_name='foto_set',
                              verbose_name='kWh Meter')
    foto = models.ImageField(upload_to=foto_aset_upload, verbose_name='Foto')
    thumbnail = models.ImageField(upload_to=foto_aset_thumb_upload, null=True, blank=True,
                                  editable=False)
    keterangan = models.CharField(max_length=200, blank=True, verbose_name='Keterangan')
    diunggah_oleh = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+', verbose_name='Diunggah oleh')
    diunggah_pada = models.DateTimeField(auto_now_add=True, verbose_name='Diunggah pada')
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Foto kWh Meter'
        verbose_name_plural = 'Foto kWh Meter'
        ordering = ['diunggah_pada', 'pk']

    def __str__(self):
        return f'Foto {self.keterangan or self.pk} — {self.meter.nama}'

    @property
    def url_kecil(self):
        """Thumbnail bila ada (galeri), kalau tidak foto aslinya."""
        return (self.thumbnail or self.foto).url


class PembacaanKwh(models.Model):
    """
    Satu kali pembacaan stand register kWh Meter.

    Yang disimpan hanya STAND (angka di layar meter). Pemakaian di antara dua
    pembacaan dihitung saat ditampilkan (kwh_meter.pembacaan.dengan_selisih),
    tidak disimpan — mengoreksi satu stand yang salah ketik otomatis
    memperbaiki dua selisih di sekitarnya.
    """
    meter = models.ForeignKey(KwhMeter, on_delete=models.CASCADE, related_name='pembacaan_set',
                              verbose_name='kWh Meter')
    waktu_baca = models.DateTimeField(default=timezone.now, verbose_name='Waktu Baca')
    kwh_ekspor = models.DecimalField(max_digits=16, decimal_places=3, null=True, blank=True,
                                     verbose_name='kWh Ekspor (Kirim)')
    kwh_impor = models.DecimalField(max_digits=16, decimal_places=3, null=True, blank=True,
                                    verbose_name='kWh Impor (Terima)')
    kvarh_ekspor = models.DecimalField(max_digits=16, decimal_places=3, null=True, blank=True,
                                       verbose_name='kVARh Ekspor')
    kvarh_impor = models.DecimalField(max_digits=16, decimal_places=3, null=True, blank=True,
                                      verbose_name='kVARh Impor')
    foto = models.ImageField(upload_to=foto_baca_upload, null=True, blank=True,
                             verbose_name='Foto Layar Meter')
    catatan = models.TextField(blank=True, verbose_name='Catatan')
    dibaca_oleh = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='pembacaan_kwh', verbose_name='Dibaca oleh')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Urutan field stand — dipakai form, tabel, dan perhitungan selisih.
    FIELD_STAND = ('kwh_ekspor', 'kwh_impor', 'kvarh_ekspor', 'kvarh_impor')

    class Meta:
        verbose_name = 'Pembacaan kWh Meter'
        verbose_name_plural = 'Pembacaan kWh Meter'
        ordering = ['-waktu_baca', '-pk']
        indexes = [
            models.Index(fields=['meter', '-waktu_baca'], name='kwh_baca_meter_waktu_idx'),
        ]

    def __str__(self):
        waktu = timezone.localtime(self.waktu_baca).strftime('%d-%m-%Y %H:%M')
        return f'{self.meter.nama} @ {waktu}'
