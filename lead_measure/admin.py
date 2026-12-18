from django.contrib import admin

from .models import MonitoringBaterai


@admin.register(MonitoringBaterai)
class MonitoringBateraiAdmin(admin.ModelAdmin):
    list_display = ('lokasi', 'status', 'tanggal_pasang', 'perangkat', 'updated_by', 'updated_at')
    list_filter = ('status',)
    search_fields = ('lokasi__nama', 'perangkat', 'keterangan')
    raw_id_fields = ('lokasi',)
    readonly_fields = ('created_by', 'created_at', 'updated_by', 'updated_at')
