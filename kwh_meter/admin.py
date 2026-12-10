from django.contrib import admin, messages
from django.db.models import Count, Q
from django.utils.html import format_html

from .models import FotoKwhMeter, KwhMeter, PembacaanKwh, PemilikAset


@admin.register(PemilikAset)
class PemilikAsetAdmin(admin.ModelAdmin):
    """Pilihan "Pemilik Aset" di form kWh Meter — diisi di sini, bukan di kode."""
    list_display = ('nama', 'keterangan', 'urutan', 'aktif', 'jumlah_meter')
    list_editable = ('urutan', 'aktif')
    list_filter = ('aktif',)
    search_fields = ('nama', 'keterangan')

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _jumlah=Count('kwh_meter_set', filter=Q(kwh_meter_set__is_deleted=False)))

    @admin.display(description='Jumlah kWh Meter', ordering='_jumlah')
    def jumlah_meter(self, obj):
        return obj._jumlah


def _gambar_kecil(foto, tinggi=60):
    if not foto or not foto.foto:
        return '—'
    return format_html('<a href="{}" target="_blank" rel="noopener">'
                       '<img src="{}" style="height:{}px;border-radius:4px;"></a>',
                       foto.foto.url, foto.url_kecil, tinggi)


class FotoInline(admin.TabularInline):
    model = FotoKwhMeter
    extra = 0
    fields = ('pratinjau', 'foto', 'keterangan', 'diunggah_oleh', 'diunggah_pada', 'is_deleted')
    readonly_fields = ('pratinjau', 'diunggah_pada')
    raw_id_fields = ('diunggah_oleh',)
    show_change_link = True

    @admin.display(description='Pratinjau')
    def pratinjau(self, obj):
        return _gambar_kecil(obj)


class PembacaanInline(admin.TabularInline):
    model = PembacaanKwh
    extra = 0
    fields = ('waktu_baca', *PembacaanKwh.FIELD_STAND, 'dibaca_oleh', 'catatan')
    raw_id_fields = ('dibaca_oleh',)
    ordering = ('-waktu_baca',)
    show_change_link = True


@admin.register(KwhMeter)
class KwhMeterAdmin(admin.ModelAdmin):
    list_display = ('nama', 'lokasi', 'pemilik', 'fungsi', 'merk', 'serial_number',
                    'status_operasi', 'tera_berikutnya', 'is_deleted')
    list_filter = ('is_deleted', 'status_operasi', 'fungsi', 'pemilik', 'lokasi__branch', 'merk')
    search_fields = ('nama', 'nomor_meter', 'serial_number', 'merk', 'tipe', 'lokasi__nama')
    autocomplete_fields = ('lokasi',)
    raw_id_fields = ('created_by', 'deleted_by')
    readonly_fields = ('created_at', 'updated_at')
    inlines = [FotoInline, PembacaanInline]
    actions = ['pulihkan']

    @admin.action(description='Pulihkan kWh Meter yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} kWh Meter dipulihkan.', messages.SUCCESS)


@admin.register(FotoKwhMeter)
class FotoKwhMeterAdmin(admin.ModelAdmin):
    """
    Hapus dari halaman detail hanya soft delete; di sini foto yang terhapus
    bisa dipulihkan. Menghapus barisnya dari sini = permanen, berkasnya ikut
    dibuang (kwh_meter/signals.py).
    """
    list_display = ('pratinjau', 'meter', 'keterangan', 'diunggah_oleh', 'diunggah_pada',
                    'is_deleted')
    list_filter = ('is_deleted', 'meter__lokasi')
    search_fields = ('keterangan', 'meter__nama', 'meter__lokasi__nama')
    date_hierarchy = 'diunggah_pada'
    raw_id_fields = ('meter', 'diunggah_oleh', 'deleted_by')
    readonly_fields = ('pratinjau', 'diunggah_pada')
    list_select_related = ('meter', 'meter__lokasi', 'diunggah_oleh')
    actions = ['pulihkan']

    @admin.display(description='Foto')
    def pratinjau(self, obj):
        return _gambar_kecil(obj)

    @admin.action(description='Pulihkan foto yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None,
                                                    deleted_at=None)
        self.message_user(request, f'{n} foto dipulihkan.', messages.SUCCESS)


@admin.register(PembacaanKwh)
class PembacaanKwhAdmin(admin.ModelAdmin):
    list_display = ('meter', 'waktu_baca', *PembacaanKwh.FIELD_STAND, 'dibaca_oleh')
    list_filter = ('meter__lokasi',)
    search_fields = ('meter__nama', 'meter__serial_number', 'meter__lokasi__nama')
    date_hierarchy = 'waktu_baca'
    raw_id_fields = ('meter', 'dibaca_oleh')
