from django.contrib import admin, messages

from .models import KwhMeter, PembacaanKwh


class PembacaanInline(admin.TabularInline):
    model = PembacaanKwh
    extra = 0
    fields = ('waktu_baca', *PembacaanKwh.FIELD_STAND, 'dibaca_oleh', 'catatan')
    raw_id_fields = ('dibaca_oleh',)
    ordering = ('-waktu_baca',)
    show_change_link = True


@admin.register(KwhMeter)
class KwhMeterAdmin(admin.ModelAdmin):
    list_display = ('nama', 'lokasi', 'fungsi', 'merk', 'serial_number', 'status_operasi',
                    'tera_berikutnya', 'is_deleted')
    list_filter = ('is_deleted', 'status_operasi', 'fungsi', 'lokasi__branch', 'merk')
    search_fields = ('nama', 'nomor_meter', 'serial_number', 'merk', 'tipe', 'lokasi__nama')
    autocomplete_fields = ('lokasi',)
    raw_id_fields = ('created_by', 'deleted_by')
    readonly_fields = ('created_at', 'updated_at')
    inlines = [PembacaanInline]
    actions = ['pulihkan']

    @admin.action(description='Pulihkan kWh Meter yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} kWh Meter dipulihkan.', messages.SUCCESS)


@admin.register(PembacaanKwh)
class PembacaanKwhAdmin(admin.ModelAdmin):
    list_display = ('meter', 'waktu_baca', *PembacaanKwh.FIELD_STAND, 'dibaca_oleh')
    list_filter = ('meter__lokasi',)
    search_fields = ('meter__nama', 'meter__serial_number', 'meter__lokasi__nama')
    date_hierarchy = 'waktu_baca'
    raw_id_fields = ('meter', 'dibaca_oleh')
