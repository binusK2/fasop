from django.contrib import admin
from .models import SettingRele, GambarDevice, TabelData


@admin.register(SettingRele)
class SettingReleAdmin(admin.ModelAdmin):
    list_display  = ('nomor', 'device', 'judul', 'tanggal', 'versi', 'status', 'checker', 'created_by')
    list_filter   = ('status',)
    search_fields = ('nomor', 'judul', 'device__nama')
    readonly_fields = ('nomor', 'created_at', 'updated_at')


@admin.register(GambarDevice)
class GambarDeviceAdmin(admin.ModelAdmin):
    list_display  = ('nomor', 'device', 'judul', 'tipe', 'tanggal', 'versi', 'checker', 'created_by')
    list_filter   = ('tipe',)
    search_fields = ('nomor', 'judul', 'device__nama')
    readonly_fields = ('nomor', 'created_at', 'updated_at')


@admin.register(TabelData)
class TabelDataAdmin(admin.ModelAdmin):
    """Isi tabel disunting dari halaman Dokumentasi → Tabel Data (editor
    grid + riwayat versi), bukan dari sini. Admin dipakai untuk memulihkan
    tabel yang dihapus (soft delete)."""
    list_display  = ('nomor', 'judul', 'versi', 'updated_by', 'updated_at', 'is_deleted', 'deleted_by')
    list_filter   = ('is_deleted',)
    search_fields = ('nomor', 'judul', 'deskripsi')
    readonly_fields = ('nomor', 'versi', 'created_by', 'created_at', 'updated_by', 'updated_at',
                       'deleted_by')
    fields = ('nomor', 'judul', 'deskripsi', 'versi', 'is_deleted', 'deleted_by',
              'created_by', 'created_at', 'updated_by', 'updated_at')
    actions = ['pulihkan']

    @admin.action(description='Pulihkan tabel yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} tabel dipulihkan.')
