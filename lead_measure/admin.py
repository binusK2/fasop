from django.contrib import admin

from .models import MonitoringBaterai, ScanKit, TargetLeadMeasure


@admin.register(MonitoringBaterai)
class MonitoringBateraiAdmin(admin.ModelAdmin):
    list_display = ('lokasi', 'status', 'tanggal_pasang', 'perangkat', 'updated_by', 'updated_at')
    list_filter = ('status',)
    search_fields = ('lokasi__nama', 'perangkat', 'keterangan')
    raw_id_fields = ('lokasi',)
    readonly_fields = ('created_by', 'created_at', 'updated_by', 'updated_at')


@admin.register(TargetLeadMeasure)
class TargetLeadMeasureAdmin(admin.ModelAdmin):
    list_display = ('kode', 'tahun', 'target', 'keterangan', 'updated_by', 'updated_at')
    list_filter = ('tahun', 'kode')
    readonly_fields = ('updated_by', 'updated_at')


@admin.register(ScanKit)
class ScanKitAdmin(admin.ModelAdmin):
    list_display = ('tanggal', 'lokasi', 'jumlah', 'pelaksana', 'ttd_am_nama', 'ttd_am_at', 'is_deleted')
    list_filter = ('is_deleted', ('ttd_am_at', admin.EmptyFieldListFilter), 'tanggal')
    search_fields = ('lokasi__nama', 'pelaksana', 'ketidaksesuaian', 'tindak_lanjut')
    raw_id_fields = ('lokasi',)
    date_hierarchy = 'tanggal'
    readonly_fields = ('ttd_am', 'ttd_am_nama', 'ttd_am_at', 'deleted_by', 'created_by', 'created_at',
                       'updated_by', 'updated_at')
    actions = ('pulihkan',)

    @admin.action(description='Pulihkan isian yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} isian SCAN KIT dipulihkan.')
